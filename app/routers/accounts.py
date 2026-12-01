from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.access import Page, paginate, replace_ownerships, set_ownership, apply_update, get_account, get_catalog_record, get_client
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.account import Account
from app.models.institution import Institution
from app.models.ownership import AccountOwnership
from app.schemas.account import (
    AccountCreate, AccountResponse, AccountUpdate,
)

from app.schemas.ownership import OwnerShare, OwnershipRequest, AccountOwnershipResponse

router = APIRouter(tags=["Accounts"], dependencies=[Depends(get_current_user)])


@router.post("/clients/{client_id}/accounts", response_model=AccountResponse)
def create_account(client_id: int, data: AccountCreate, db: Session = Depends(get_db)):
    get_client(db, client_id, lock=True)
    if data.institution_id is not None:
        get_catalog_record(db, Institution, data.institution_id)
    obj = Account(**data.model_dump(), advisor_id=db.info["advisor_id"])
    db.add(obj)
    db.flush()
    db.add(AccountOwnership(account_id=obj.id, client_id=client_id, ownership_share=1))
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/clients/{client_id}/accounts", response_model=list[AccountResponse])
def get_client_accounts(client_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    get_client(db, client_id)
    query = db.query(Account).join(AccountOwnership).filter(
        AccountOwnership.client_id == client_id,
        Account.advisor_id == db.info["advisor_id"],
    )
    return paginate(query, page, Account.id)


@router.get("/accounts/{account_id}", response_model=AccountResponse)
def read_account(account_id: int, db: Session = Depends(get_db)):
    return get_account(db, account_id)


@router.patch("/accounts/{account_id}", response_model=AccountResponse)
def update_account(account_id: int, data: AccountUpdate, db: Session = Depends(get_db)):
    obj = get_account(db, account_id)
    if data.institution_id is not None:
        get_catalog_record(db, Institution, data.institution_id)
    apply_update(obj, data)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/accounts/{account_id}")
def delete_account(account_id: int, db: Session = Depends(get_db)):
    obj = get_account(db, account_id, lock=True)
    db.delete(obj)
    db.commit()
    return {"message": "Account deleted"}


@router.get("/accounts/{account_id}/owners", response_model=list[AccountOwnershipResponse])
def get_owners(account_id: int, db: Session = Depends(get_db)):
    get_account(db, account_id)
    return db.query(AccountOwnership).filter(AccountOwnership.account_id == account_id).order_by(AccountOwnership.client_id).all()


@router.put("/accounts/{account_id}/owners", response_model=list[AccountOwnershipResponse])
def replace_owners(
    account_id: int,
    data: Annotated[list[OwnerShare], Body(min_length=1, max_length=100)],
    db: Session = Depends(get_db),
):
    # Whole list at once: transfers and re-splits without an intermediate state.
    rows = replace_ownerships(
        db, AccountOwnership, AccountOwnership.account_id, account_id, data,
        lambda: get_account(db, account_id, lock=True),
    )
    db.commit()
    return rows


@router.put("/accounts/{account_id}/owners/{client_id}", response_model=AccountOwnershipResponse)
def set_owner(
    account_id: int, client_id: int, data: OwnershipRequest, db: Session = Depends(get_db)
):
    get_client(db, client_id, lock=True)
    get_account(db, account_id, lock=True)
    obj = set_ownership(db, AccountOwnership, AccountOwnership.account_id, account_id, client_id, data.ownership_share)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/accounts/{account_id}/owners/{client_id}")
def delete_owner(account_id: int, client_id: int, db: Session = Depends(get_db)):
    get_client(db, client_id, lock=True)
    get_account(db, account_id, lock=True)
    obj = db.query(AccountOwnership).filter(
        AccountOwnership.account_id == account_id, AccountOwnership.client_id == client_id
    ).first()
    if obj is None:
        raise HTTPException(404, "Ownership not found")
    if db.query(AccountOwnership).filter(AccountOwnership.account_id == account_id).count() <= 1:
        raise HTTPException(409, "Cannot remove the last owner; add another owner or delete the account")
    db.delete(obj)
    db.commit()
    return {"message": "Ownership deleted"}

