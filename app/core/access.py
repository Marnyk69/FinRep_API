from decimal import Decimal

from fastapi import HTTPException, Query
from sqlalchemy import func, or_

from app.models.account import Account
from app.models.account_product import AccountProduct
from app.models.client import Client


def get_client(db, client_id, lock=False):
    query = db.query(Client).filter(
        Client.id == client_id, Client.advisor_id == db.info["advisor_id"]
    )
    if lock:
        query = query.with_for_update()
    obj = query.first()
    if obj is None:
        raise HTTPException(404, "Client not found")
    return obj


def get_account(db, account_id, lock=False):
    query = db.query(Account).filter(
        Account.id == account_id, Account.advisor_id == db.info["advisor_id"]
    )
    if lock:
        query = query.with_for_update(of=Account)
    obj = query.first()
    if obj is None:
        raise HTTPException(404, "Account not found")
    return obj


def get_owned_record(db, model, record_id, lock=False):
    query = db.query(model).filter(
        model.id == record_id, model.advisor_id == db.info["advisor_id"]
    )
    if lock:
        query = query.with_for_update()
    obj = query.first()
    if obj is None:
        raise HTTPException(404, "Record not found")
    return obj


def get_account_product(db, account_product_id):
    obj = db.query(AccountProduct).join(Account).filter(
        AccountProduct.id == account_product_id, Account.advisor_id == db.info["advisor_id"]
    ).first()
    if obj is None:
        raise HTTPException(404, "Account product not found")
    return obj


def require_admin(db):
    if not db.info["is_admin"]:
        raise HTTPException(403, "Only an admin may modify shared records")


def catalog_query(db, model):
    return db.query(model).filter(
        or_(model.advisor_id.is_(None), model.advisor_id == db.info["advisor_id"])
    )


def get_catalog_record(db, model, record_id, write=False):
    obj = catalog_query(db, model).filter(model.id == record_id).first()
    if obj is None:
        raise HTTPException(404, "Catalog record not found")
    if write and obj.advisor_id is None and not db.info["is_admin"]:
        raise HTTPException(403, "Only an admin may modify shared records")
    return obj


def catalog_owner(db, shared):
    if shared and not db.info["is_admin"]:
        raise HTTPException(403, "Only an admin may create shared records")
    return None if shared else db.info["advisor_id"]


def apply_update(obj, data, exclude=None):
    for key, value in data.model_dump(exclude_unset=True, exclude=exclude).items():
        if value is None and not obj.__table__.columns[key].nullable:
            raise HTTPException(422, f"{key} cannot be null")
        setattr(obj, key, value)



class Page:
    """limit/offset for list endpoints; results always have a stable order."""

    def __init__(
        self,
        limit: int = Query(default=1000, ge=1, le=10000),
        offset: int = Query(default=0, ge=0),
    ):
        self.limit = limit
        self.offset = offset


def paginate(query, page, *order_by):
    return query.order_by(*order_by).limit(page.limit).offset(page.offset).all()


def set_ownership(db, model, parent_column, parent_id, client_id, share):
    """Create or update an ownership link. The caller has locked the parent row,
    so concurrent requests cannot push the total over 100 %."""
    others = db.query(func.coalesce(func.sum(model.ownership_share), 0)).filter(
        parent_column == parent_id, model.client_id != client_id
    ).scalar()
    if Decimal(others) + Decimal(share) > 1:
        raise HTTPException(409, "Ownership shares would exceed 100 %; lower another owner's share first")
    obj = db.query(model).filter(parent_column == parent_id, model.client_id == client_id).first()
    if obj is None:
        obj = model(client_id=client_id, **{parent_column.key: parent_id})
        db.add(obj)
    obj.ownership_share = share
    return obj


def replace_ownerships(db, model, parent_column, parent_id, owners, lock_parent):
    """Set the complete list of owners in one transaction (transfer, split).

    Lock order is the same as everywhere else: clients first, then the parent.
    """
    shares = {}
    for owner in owners:
        if owner.client_id in shares:
            raise HTTPException(422, "Each client may be listed only once")
        shares[owner.client_id] = owner.ownership_share
    if sum(shares.values(), Decimal(0)) > 1:
        raise HTTPException(422, "Ownership shares exceed 100 %")
    for client_id in sorted(shares):
        get_client(db, client_id, lock=True)
    lock_parent()
    existing = {
        row.client_id: row
        for row in db.query(model).filter(parent_column == parent_id).all()
    }
    for client_id, row in existing.items():
        if client_id not in shares:
            db.delete(row)
    for client_id, share in shares.items():
        row = existing.get(client_id)
        if row is None:
            row = model(client_id=client_id, **{parent_column.key: parent_id})
            db.add(row)
        row.ownership_share = share
    db.flush()
    return db.query(model).filter(parent_column == parent_id).order_by(model.client_id).all()
