from datetime import date
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.access import Page, apply_update, paginate, require_admin
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.currency import Currency, ExchangeRate
from app.schemas.common import CurrencyCode, PastDate
from app.schemas.currency import CurrencyCreate, CurrencyResponse, CurrencyUpdate, ExchangeRateRequest, ExchangeRateResponse

router = APIRouter(prefix="/currencies", tags=["Currencies"], dependencies=[Depends(get_current_user)])


def get_currency(db, code):
    obj = db.query(Currency).filter(Currency.code == code).first()
    if obj is None:
        raise HTTPException(404, "Currency not found")
    return obj


@router.get("", response_model=list[CurrencyResponse])
def get_currencies(db: Session = Depends(get_db)):
    return db.query(Currency).order_by(Currency.code).all()


@router.post("", response_model=CurrencyResponse)
def create_currency(data: CurrencyCreate, db: Session = Depends(get_db)):
    require_admin(db)
    obj = Currency(**data.model_dump())
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/{code}", response_model=CurrencyResponse)
def read_currency(code: CurrencyCode, db: Session = Depends(get_db)):
    return get_currency(db, code)


@router.patch("/{code}", response_model=CurrencyResponse)
def update_currency(code: CurrencyCode, data: CurrencyUpdate, db: Session = Depends(get_db)):
    require_admin(db)
    obj = get_currency(db, code)
    apply_update(obj, data)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/{code}")
def delete_currency(code: CurrencyCode, db: Session = Depends(get_db)):
    require_admin(db)
    db.delete(get_currency(db, code))
    db.commit()
    return {"message": "Currency deleted"}


@router.get("/{code}/exchange-rates", response_model=list[ExchangeRateResponse], tags=["Exchange Rates"])
def get_rates(
    code: CurrencyCode,
    date_from: date | None = None,
    date_to: date | None = None,
    page: Page = Depends(),
    db: Session = Depends(get_db),
):
    get_currency(db, code)
    query = db.query(ExchangeRate).filter(ExchangeRate.currency_code == code)
    if date_from is not None:
        query = query.filter(ExchangeRate.rate_date >= date_from)
    if date_to is not None:
        query = query.filter(ExchangeRate.rate_date <= date_to)
    return paginate(query, page, ExchangeRate.rate_date)


@router.put("/{code}/exchange-rates/{rate_date}", response_model=ExchangeRateResponse, tags=["Exchange Rates"])
def set_rate(code: CurrencyCode, rate_date: PastDate, data: ExchangeRateRequest, db: Session = Depends(get_db)):
    """rate = CZK for 1 unit of the currency, as on the ČNB rate list."""
    require_admin(db)
    if code == "CZK":
        raise HTTPException(422, "CZK is the base currency and has no exchange rate")
    get_currency(db, code)
    obj = db.query(ExchangeRate).filter(ExchangeRate.currency_code == code, ExchangeRate.rate_date == rate_date).first()
    if obj is None:
        obj = ExchangeRate(currency_code=code, rate_date=rate_date)
        db.add(obj)
    obj.rate = data.rate
    obj.source = data.source
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/{code}/exchange-rates/{rate_date}", tags=["Exchange Rates"])
def delete_rate(code: CurrencyCode, rate_date: date, db: Session = Depends(get_db)):
    require_admin(db)
    get_currency(db, code)
    obj = db.query(ExchangeRate).filter(ExchangeRate.currency_code == code, ExchangeRate.rate_date == rate_date).first()
    if obj is None:
        raise HTTPException(404, "Exchange rate not found")
    db.delete(obj)
    db.commit()
    return {"message": "Exchange rate deleted"}
