from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.access import Page, apply_update, get_owned_record, paginate
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.asset import Asset
from app.models.asset_valuation import AssetValuation
from app.schemas.asset_valuation import AssetValuationCreate, AssetValuationResponse, AssetValuationUpdate
from app.schemas.common import MAX_BULK, BulkDeleteRequest

router = APIRouter(prefix="/assets/{asset_id}/valuations", tags=["Asset Valuations"],
                   dependencies=[Depends(get_current_user)])


def get_valuation(db, asset_id, valuation_id):
    get_owned_record(db, Asset, asset_id)
    obj = db.query(AssetValuation).filter(
        AssetValuation.asset_id == asset_id, AssetValuation.id == valuation_id
    ).first()
    if obj is None:
        raise HTTPException(404, "Valuation not found")
    return obj


@router.post("", response_model=list[AssetValuationResponse])
def bulk_create_valuations(
    asset_id: int,
    data: Annotated[list[AssetValuationCreate], Body(max_length=MAX_BULK)],
    db: Session = Depends(get_db),
):
    get_owned_record(db, Asset, asset_id)
    if not data:
        raise HTTPException(400, "No data provided")
    objs = [AssetValuation(**item.model_dump(), asset_id=asset_id) for item in data]
    db.add_all(objs)
    # The answer is built from the INSERT result before the commit, so no row
    # is read again one by one.
    db.flush()
    result = [AssetValuationResponse.model_validate(obj) for obj in objs]
    db.commit()
    return result


@router.get("", response_model=list[AssetValuationResponse])
def get_valuations(asset_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    get_owned_record(db, Asset, asset_id)
    query = db.query(AssetValuation).filter(AssetValuation.asset_id == asset_id)
    return paginate(query, page, AssetValuation.valuation_date, AssetValuation.id)


@router.get("/{valuation_id}", response_model=AssetValuationResponse)
def read_valuation(asset_id: int, valuation_id: int, db: Session = Depends(get_db)):
    return get_valuation(db, asset_id, valuation_id)


@router.patch("/{valuation_id}", response_model=AssetValuationResponse)
def update_valuation(asset_id: int, valuation_id: int, data: AssetValuationUpdate, db: Session = Depends(get_db)):
    obj = get_valuation(db, asset_id, valuation_id)
    apply_update(obj, data)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("")
def bulk_delete_valuations(asset_id: int, data: BulkDeleteRequest, db: Session = Depends(get_db)):
    get_owned_record(db, Asset, asset_id)
    deleted_count = db.query(AssetValuation).filter(
        AssetValuation.asset_id == asset_id, AssetValuation.id.in_(data.ids)
    ).delete(synchronize_session=False)
    db.commit()
    return {"deleted": deleted_count}
