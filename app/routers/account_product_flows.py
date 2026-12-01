from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.access import Page, apply_update, get_account_product, paginate
from app.schemas.common import MAX_BULK
from app.models.account_product_flow import AccountProductFlow
from app.models.metadata import FlowType
from app.schemas.account_product_flow import (
    AccountProductFlowCreate,
    AccountProductFlowUpdate,
    AccountProductFlowResponse,
    BulkDeleteRequest
)
from app.core.dependencies import get_current_user


router = APIRouter(
    prefix="/account-products",
    tags=["Account Product Flows"],
    dependencies=[Depends(get_current_user)]
)

def check_amounts(db, flows):
    """`flows`: objects with flow_type_id and value (the state to be stored).

    A flow whose type enters the calculation (flow_types.direction other than
    'none', see sql/calc.sql) must be positive: the type gives the direction
    and the calculation takes the absolute amount, so a negative or zero
    amount would be counted differently from what was entered. The database
    has the same rule (trigger flow_value_positive in sql/upgrade.sql).
    """
    if not flows:
        return
    directions = dict(
        db.query(FlowType.id, FlowType.direction)
        .filter(FlowType.id.in_({flow.flow_type_id for flow in flows}))
        .all()
    )
    for flow in flows:
        if directions.get(flow.flow_type_id, "none") != "none" and flow.value <= 0:
            raise HTTPException(
                422,
                "value must be positive for flow types used in the calculation "
                "(deposit, withdrawal, final_withdrawal, income); the flow type gives the direction",
            )


@router.post(
    "/{account_product_id}/flows",
    response_model=list[AccountProductFlowResponse]
)
def create_flows(
    account_product_id: int,
    data: Annotated[list[AccountProductFlowCreate], Body(max_length=MAX_BULK)],
    db: Session = Depends(get_db)
):
    get_account_product(db, account_product_id)
    check_amounts(db, data)

    objs = [
        AccountProductFlow(
            **item.model_dump(),
            account_product_id=account_product_id
        )
        for item in data
    ]

    db.add_all(objs)

    # Constraint violations are translated centrally (app/main.py): 409 or 422.
    # The INSERT returns the generated ids and timestamps; the answer is built
    # before the commit, so no row is read again one by one.
    db.flush()
    result = [AccountProductFlowResponse.model_validate(obj) for obj in objs]
    db.commit()
    return result



@router.get(
    "/{account_product_id}/flows",
    response_model=list[AccountProductFlowResponse]
)
def get_flows(account_product_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    get_account_product(db, account_product_id)

    query = db.query(AccountProductFlow).filter(AccountProductFlow.account_product_id == account_product_id)
    return paginate(query, page, AccountProductFlow.flow_date, AccountProductFlow.id)



@router.get(
    "/{account_product_id}/flows/{flow_id}",
    response_model=AccountProductFlowResponse
)
def get_flow(
    account_product_id: int,
    flow_id: int,
    db: Session = Depends(get_db)
):
    get_account_product(db, account_product_id)

    obj = (
        db.query(AccountProductFlow)
        .filter(
            AccountProductFlow.id == flow_id,
            AccountProductFlow.account_product_id == account_product_id
        )
        .first()
    )

    if not obj:
        raise HTTPException(status_code=404, detail="Flow not found")

    return obj



@router.patch(
    "/{account_product_id}/flows",
    response_model=list[AccountProductFlowResponse]
)
def update_flows(
    account_product_id: int,
    data: Annotated[list[AccountProductFlowUpdate], Body(max_length=MAX_BULK)],
    db: Session = Depends(get_db)
):
    get_account_product(db, account_product_id)

    if not data:
        raise HTTPException(400, "No data provided")

    # One query for all rows instead of one per row.
    found = {
        obj.id: obj
        for obj in db.query(AccountProductFlow).filter(
            AccountProductFlow.account_product_id == account_product_id,
            AccountProductFlow.id.in_({item.id for item in data}),
        ).all()
    }

    updated_objects = []

    for item in data:
        obj = found.get(item.id)

        if not obj:
            raise HTTPException(
                404,
                f"Flow {item.id} not found"
            )

        apply_update(obj, item, exclude={"id"})

        updated_objects.append(obj)

    check_amounts(db, updated_objects)

    db.flush()
    result = [AccountProductFlowResponse.model_validate(obj) for obj in updated_objects]
    db.commit()
    return result



@router.delete(
    "/{account_product_id}/flows"
)
def delete_flows(
    account_product_id: int,
    data: BulkDeleteRequest,
    db: Session = Depends(get_db)
):
    get_account_product(db, account_product_id)

    if not data.ids:
        raise HTTPException(400, "No IDs provided")

    deleted_count = (
        db.query(AccountProductFlow)
        .filter(
            AccountProductFlow.account_product_id == account_product_id,
            AccountProductFlow.id.in_(data.ids)
        )
        .delete(synchronize_session=False)
    )

    db.commit()

    return {
        "deleted": deleted_count
    }
