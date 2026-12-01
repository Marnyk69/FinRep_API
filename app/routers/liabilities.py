from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.access import Page, paginate, replace_ownerships, set_ownership, apply_update, get_owned_record, get_catalog_record, get_client
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.liability import Liability
from app.models.asset import Asset
from app.models.institution import Institution
from app.models.ownership import LiabilityOwnership
from app.schemas.liability import (
    LiabilityCreate, LiabilityResponse, LiabilityUpdate,
)

from app.schemas.ownership import OwnerShare, OwnershipRequest, LiabilityOwnershipResponse

router = APIRouter(tags=["Liabilities"], dependencies=[Depends(get_current_user)])


def check_dates(obj):
    # Checked on the resulting record, so that a PATCH of one date is compared
    # with the other date already stored.
    for field in ("maturity_date", "fixation_end_date"):
        value = getattr(obj, field)
        if obj.start_date is not None and value is not None and value < obj.start_date:
            raise HTTPException(422, f"{field} must not be before start_date")


@router.post("/clients/{client_id}/liabilities", response_model=LiabilityResponse)
def create_liability(client_id: int, data: LiabilityCreate, db: Session = Depends(get_db)):
    get_client(db, client_id, lock=True)
    if data.institution_id is not None:
        get_catalog_record(db, Institution, data.institution_id)
    if data.collateral_asset_id is not None:
        get_owned_record(db, Asset, data.collateral_asset_id)
    obj = Liability(**data.model_dump(), advisor_id=db.info["advisor_id"])
    check_dates(obj)
    db.add(obj)
    db.flush()
    db.add(LiabilityOwnership(liability_id=obj.id, client_id=client_id, ownership_share=1))
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/clients/{client_id}/liabilities", response_model=list[LiabilityResponse])
def get_client_liabilities(client_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    get_client(db, client_id)
    query = db.query(Liability).join(LiabilityOwnership).filter(
        LiabilityOwnership.client_id == client_id,
        Liability.advisor_id == db.info["advisor_id"],
    )
    return paginate(query, page, Liability.id)


@router.get("/liabilities/{liability_id}", response_model=LiabilityResponse)
def read_liability(liability_id: int, db: Session = Depends(get_db)):
    return get_owned_record(db, Liability, liability_id)


@router.patch("/liabilities/{liability_id}", response_model=LiabilityResponse)
def update_liability(liability_id: int, data: LiabilityUpdate, db: Session = Depends(get_db)):
    obj = get_owned_record(db, Liability, liability_id)
    if data.institution_id is not None:
        get_catalog_record(db, Institution, data.institution_id)
    if data.collateral_asset_id is not None:
        get_owned_record(db, Asset, data.collateral_asset_id)
    apply_update(obj, data)
    check_dates(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/liabilities/{liability_id}")
def delete_liability(liability_id: int, db: Session = Depends(get_db)):
    obj = get_owned_record(db, Liability, liability_id, lock=True)
    db.delete(obj)
    db.commit()
    return {"message": "Liability deleted"}


@router.get("/liabilities/{liability_id}/owners", response_model=list[LiabilityOwnershipResponse])
def get_owners(liability_id: int, db: Session = Depends(get_db)):
    get_owned_record(db, Liability, liability_id)
    return db.query(LiabilityOwnership).filter(LiabilityOwnership.liability_id == liability_id).order_by(LiabilityOwnership.client_id).all()


@router.put("/liabilities/{liability_id}/owners", response_model=list[LiabilityOwnershipResponse])
def replace_owners(
    liability_id: int,
    data: Annotated[list[OwnerShare], Body(min_length=1, max_length=100)],
    db: Session = Depends(get_db),
):
    # Whole list at once: transfers and re-splits without an intermediate state.
    rows = replace_ownerships(
        db, LiabilityOwnership, LiabilityOwnership.liability_id, liability_id, data,
        lambda: get_owned_record(db, Liability, liability_id, lock=True),
    )
    db.commit()
    return rows


@router.put("/liabilities/{liability_id}/owners/{client_id}", response_model=LiabilityOwnershipResponse)
def set_owner(
    liability_id: int, client_id: int, data: OwnershipRequest, db: Session = Depends(get_db)
):
    get_client(db, client_id, lock=True)
    get_owned_record(db, Liability, liability_id, lock=True)
    obj = set_ownership(db, LiabilityOwnership, LiabilityOwnership.liability_id, liability_id, client_id, data.ownership_share)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/liabilities/{liability_id}/owners/{client_id}")
def delete_owner(liability_id: int, client_id: int, db: Session = Depends(get_db)):
    get_client(db, client_id, lock=True)
    get_owned_record(db, Liability, liability_id, lock=True)
    obj = db.query(LiabilityOwnership).filter(
        LiabilityOwnership.liability_id == liability_id, LiabilityOwnership.client_id == client_id
    ).first()
    if obj is None:
        raise HTTPException(404, "Ownership not found")
    if db.query(LiabilityOwnership).filter(LiabilityOwnership.liability_id == liability_id).count() <= 1:
        raise HTTPException(409, "Cannot remove the last owner; add another owner or delete the liability")
    db.delete(obj)
    db.commit()
    return {"message": "Ownership deleted"}

