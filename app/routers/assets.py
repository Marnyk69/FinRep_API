from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.access import Page, paginate, replace_ownerships, set_ownership, apply_update, get_owned_record, get_client
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.asset import Asset
from app.models.ownership import AssetOwnership
from app.schemas.asset import (
    AssetCreate, AssetResponse, AssetUpdate,
)

from app.schemas.ownership import OwnerShare, OwnershipRequest, AssetOwnershipResponse

router = APIRouter(tags=["Assets"], dependencies=[Depends(get_current_user)])


@router.post("/clients/{client_id}/assets", response_model=AssetResponse)
def create_asset(client_id: int, data: AssetCreate, db: Session = Depends(get_db)):
    get_client(db, client_id, lock=True)
    obj = Asset(**data.model_dump(), advisor_id=db.info["advisor_id"])
    db.add(obj)
    db.flush()
    db.add(AssetOwnership(asset_id=obj.id, client_id=client_id, ownership_share=1))
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/clients/{client_id}/assets", response_model=list[AssetResponse])
def get_client_assets(client_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    get_client(db, client_id)
    query = db.query(Asset).join(AssetOwnership).filter(
        AssetOwnership.client_id == client_id,
        Asset.advisor_id == db.info["advisor_id"],
    )
    return paginate(query, page, Asset.id)


@router.get("/assets/{asset_id}", response_model=AssetResponse)
def read_asset(asset_id: int, db: Session = Depends(get_db)):
    return get_owned_record(db, Asset, asset_id)


@router.patch("/assets/{asset_id}", response_model=AssetResponse)
def update_asset(asset_id: int, data: AssetUpdate, db: Session = Depends(get_db)):
    obj = get_owned_record(db, Asset, asset_id)
    apply_update(obj, data)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/assets/{asset_id}")
def delete_asset(asset_id: int, db: Session = Depends(get_db)):
    obj = get_owned_record(db, Asset, asset_id, lock=True)
    db.delete(obj)
    db.commit()
    return {"message": "Asset deleted"}


@router.get("/assets/{asset_id}/owners", response_model=list[AssetOwnershipResponse])
def get_owners(asset_id: int, db: Session = Depends(get_db)):
    get_owned_record(db, Asset, asset_id)
    return db.query(AssetOwnership).filter(AssetOwnership.asset_id == asset_id).order_by(AssetOwnership.client_id).all()


@router.put("/assets/{asset_id}/owners", response_model=list[AssetOwnershipResponse])
def replace_owners(
    asset_id: int,
    data: Annotated[list[OwnerShare], Body(min_length=1, max_length=100)],
    db: Session = Depends(get_db),
):
    # Whole list at once: transfers and re-splits without an intermediate state.
    rows = replace_ownerships(
        db, AssetOwnership, AssetOwnership.asset_id, asset_id, data,
        lambda: get_owned_record(db, Asset, asset_id, lock=True),
    )
    db.commit()
    return rows


@router.put("/assets/{asset_id}/owners/{client_id}", response_model=AssetOwnershipResponse)
def set_owner(
    asset_id: int, client_id: int, data: OwnershipRequest, db: Session = Depends(get_db)
):
    get_client(db, client_id, lock=True)
    get_owned_record(db, Asset, asset_id, lock=True)
    obj = set_ownership(db, AssetOwnership, AssetOwnership.asset_id, asset_id, client_id, data.ownership_share)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/assets/{asset_id}/owners/{client_id}")
def delete_owner(asset_id: int, client_id: int, db: Session = Depends(get_db)):
    get_client(db, client_id, lock=True)
    get_owned_record(db, Asset, asset_id, lock=True)
    obj = db.query(AssetOwnership).filter(
        AssetOwnership.asset_id == asset_id, AssetOwnership.client_id == client_id
    ).first()
    if obj is None:
        raise HTTPException(404, "Ownership not found")
    if db.query(AssetOwnership).filter(AssetOwnership.asset_id == asset_id).count() <= 1:
        raise HTTPException(409, "Cannot remove the last owner; add another owner or delete the asset")
    db.delete(obj)
    db.commit()
    return {"message": "Ownership deleted"}

