from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.access import Page, paginate, apply_update, get_account, get_account_product, get_catalog_record, get_client
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.account import Account
from app.models.bucket import Bucket
from app.models.account_product import AccountProduct
from app.models.ownership import AccountOwnership
from app.models.product import Product
from app.schemas.account_product import AccountProductCreate, AccountProductResponse, AccountProductUpdate

router = APIRouter(tags=["Account Products"], dependencies=[Depends(get_current_user)])


def client_account_products_query(db, client_id):
    get_client(db, client_id)
    return db.query(AccountProduct).join(Account).join(AccountOwnership).filter(
        AccountOwnership.client_id == client_id, Account.advisor_id == db.info["advisor_id"]
    )


def validate_references(db, obj):
    get_catalog_record(db, Product, obj.product_id)
    if obj.bucket_id is not None:
        get_catalog_record(db, Bucket, obj.bucket_id)


@router.get("/clients/{client_id}/account-products", response_model=list[AccountProductResponse])
def get_client_account_products(client_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    return paginate(client_account_products_query(db, client_id), page, AccountProduct.id)


@router.get("/accounts/{account_id}/account-products", response_model=list[AccountProductResponse])
def get_account_products(account_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    get_account(db, account_id)
    query = db.query(AccountProduct).filter(AccountProduct.account_id == account_id)
    return paginate(query, page, AccountProduct.id)


@router.post("/accounts/{account_id}/account-products", response_model=AccountProductResponse)
def create_account_product(account_id: int, data: AccountProductCreate, db: Session = Depends(get_db)):
    get_account(db, account_id)
    obj = AccountProduct(**data.model_dump(), account_id=account_id)
    validate_references(db, obj)
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/account-products/{account_product_id}", response_model=AccountProductResponse)
def get_one(account_product_id: int, db: Session = Depends(get_db)):
    return get_account_product(db, account_product_id)


@router.patch("/account-products/{account_product_id}", response_model=AccountProductResponse)
def update_account_product(
    account_product_id: int, data: AccountProductUpdate, db: Session = Depends(get_db)
):
    obj = get_account_product(db, account_product_id)
    apply_update(obj, data)
    validate_references(db, obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/account-products/{account_product_id}")
def delete_account_product(account_product_id: int, db: Session = Depends(get_db)):
    # Ownership belongs to the account. This deletes the holding for every co-owner.
    db.delete(get_account_product(db, account_product_id))
    db.commit()
    return {"detail": "Deleted"}

