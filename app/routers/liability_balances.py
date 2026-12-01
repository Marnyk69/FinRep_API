from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.access import Page, apply_update, get_owned_record, paginate
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.liability import Liability, LiabilityBalance
from app.schemas.liability import LiabilityBalanceCreate, LiabilityBalanceResponse, LiabilityBalanceUpdate

router = APIRouter(prefix="/liabilities/{liability_id}/balances", tags=["Liability Balances"],
                   dependencies=[Depends(get_current_user)])


def get_balance(db, liability_id, balance_id):
    get_owned_record(db, Liability, liability_id)
    obj = db.query(LiabilityBalance).filter(
        LiabilityBalance.liability_id == liability_id, LiabilityBalance.id == balance_id
    ).first()
    if obj is None:
        raise HTTPException(404, "Balance not found")
    return obj


@router.get("", response_model=list[LiabilityBalanceResponse])
def get_balances(liability_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    get_owned_record(db, Liability, liability_id)
    query = db.query(LiabilityBalance).filter(LiabilityBalance.liability_id == liability_id)
    return paginate(query, page, LiabilityBalance.balance_date, LiabilityBalance.id)


@router.post("", response_model=LiabilityBalanceResponse)
def create_balance(liability_id: int, data: LiabilityBalanceCreate, db: Session = Depends(get_db)):
    get_owned_record(db, Liability, liability_id)
    obj = LiabilityBalance(**data.model_dump(), liability_id=liability_id)
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/{balance_id}", response_model=LiabilityBalanceResponse)
def read_balance(liability_id: int, balance_id: int, db: Session = Depends(get_db)):
    return get_balance(db, liability_id, balance_id)


@router.patch("/{balance_id}", response_model=LiabilityBalanceResponse)
def update_balance(liability_id: int, balance_id: int, data: LiabilityBalanceUpdate, db: Session = Depends(get_db)):
    obj = get_balance(db, liability_id, balance_id)
    apply_update(obj, data)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/{balance_id}")
def delete_balance(liability_id: int, balance_id: int, db: Session = Depends(get_db)):
    db.delete(get_balance(db, liability_id, balance_id))
    db.commit()
    return {"message": "Balance deleted"}
