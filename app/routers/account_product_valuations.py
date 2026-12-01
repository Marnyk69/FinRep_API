from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.access import Page, apply_update, get_account_product, paginate
from app.schemas.common import MAX_BULK
from app.models.account_product_valuation import AccountProductValuation
from app.schemas.account_product_valuation import (
    AccountProductValuationCreate,
    AccountProductValuationUpdate,
    AccountProductValuationResponse,
    BulkDeleteRequest
)
from app.core.dependencies import get_current_user

router = APIRouter(
    prefix="/account-products",
    tags=["Account Product Valuations"],
    dependencies=[Depends(get_current_user)]
)


@router.post(
    "/{account_product_id}/valuations",
    response_model=list[AccountProductValuationResponse]
)
def bulk_create_valuations(
    account_product_id: int,
    data: Annotated[list[AccountProductValuationCreate], Body(max_length=MAX_BULK)],
    db: Session = Depends(get_db)
):
    get_account_product(db, account_product_id)

    if not data:
        raise HTTPException(400, "No data provided")

    objs = [
        AccountProductValuation(
            **item.model_dump(),
            account_product_id=account_product_id
        )
        for item in data
    ]
    db.add_all(objs)

    # Constraint violations are translated centrally (app/main.py): 409 or 422.
    # The answer is built from the INSERT result before the commit, so no row
    # is read again one by one.
    db.flush()
    result = [AccountProductValuationResponse.model_validate(obj) for obj in objs]
    db.commit()
    return result



@router.get(
    "/{account_product_id}/valuations",
    response_model=list[AccountProductValuationResponse]
)
def get_valuations(account_product_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    get_account_product(db, account_product_id)

    query = db.query(AccountProductValuation).filter(
        AccountProductValuation.account_product_id == account_product_id
    )
    return paginate(query, page, AccountProductValuation.valuation_date, AccountProductValuation.id)



@router.get(
    "/{account_product_id}/valuations/{valuation_id}",
    response_model=AccountProductValuationResponse
)
def get_valuation(
    account_product_id: int,
    valuation_id: int,
    db: Session = Depends(get_db)
):
    get_account_product(db, account_product_id)

    obj = (
        db.query(AccountProductValuation)
        .filter(
            AccountProductValuation.id == valuation_id,
            AccountProductValuation.account_product_id == account_product_id
        )
        .first()
    )

    if not obj:
        raise HTTPException(status_code=404, detail="Valuation not found")

    return obj



@router.patch(
    "/{account_product_id}/valuations/{valuation_id}",
    response_model=AccountProductValuationResponse
)
def update_valuation(
    account_product_id: int,
    valuation_id: int,
    data: AccountProductValuationUpdate,
    db: Session = Depends(get_db)
):
    get_account_product(db, account_product_id)

    obj = (
        db.query(AccountProductValuation)
        .filter(
            AccountProductValuation.id == valuation_id,
            AccountProductValuation.account_product_id == account_product_id
        )
        .first()
    )

    if not obj:
        raise HTTPException(status_code=404, detail="Valuation not found")

    apply_update(obj, data)

    db.commit()
    db.refresh(obj)

    return obj



@router.delete(
    "/{account_product_id}/valuations"
)
def bulk_delete_valuations(
    account_product_id: int,
    data: BulkDeleteRequest,
    db: Session = Depends(get_db)
):
    get_account_product(db, account_product_id)

    if not data.ids:
        raise HTTPException(400, "No IDs provided")

    deleted_count = (
        db.query(AccountProductValuation)
        .filter(
            AccountProductValuation.account_product_id == account_product_id,
            AccountProductValuation.id.in_(data.ids)
        )
        .delete(synchronize_session=False)
    )

    db.commit()

    return {
        "deleted": deleted_count
    }
