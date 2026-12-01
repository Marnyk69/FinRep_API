from datetime import date
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.access import get_catalog_record
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.product import Product
from app.models.product_weights import ProductSubclassWeight, ProductRegionWeight, ProductCurrencyWeight
from app.schemas.common import CurrencyCode, PastDate
from app.schemas.product_weights import (
    ProductWeightRequest, ProductSubclassWeightResponse, ProductRegionWeightResponse, ProductCurrencyWeightResponse,
)

router = APIRouter(prefix="/products/{product_id}", tags=["Product Weights"], dependencies=[Depends(get_current_user)])


@router.get("/subclass-weights", response_model=list[ProductSubclassWeightResponse])
def get_subclass_weights(product_id: int, db: Session = Depends(get_db)):
    get_catalog_record(db, Product, product_id)
    return db.query(ProductSubclassWeight).filter(ProductSubclassWeight.product_id == product_id).order_by(
        ProductSubclassWeight.as_of_date, ProductSubclassWeight.product_subclass_id
    ).all()


@router.put("/subclass-weights/{product_subclass_id}/{as_of_date}", response_model=ProductSubclassWeightResponse)
def set_subclass_weight(product_id: int, product_subclass_id: int, as_of_date: PastDate,
                      data: ProductWeightRequest, db: Session = Depends(get_db)):
    get_catalog_record(db, Product, product_id, write=True)
    obj = db.query(ProductSubclassWeight).filter(
        ProductSubclassWeight.product_id == product_id, ProductSubclassWeight.product_subclass_id == product_subclass_id, ProductSubclassWeight.as_of_date == as_of_date
    ).first()
    if obj is None:
        obj = ProductSubclassWeight(product_id=product_id, product_subclass_id=product_subclass_id, as_of_date=as_of_date)
        db.add(obj)
    obj.weight = data.weight
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/subclass-weights/{product_subclass_id}/{as_of_date}")
def delete_subclass_weight(product_id: int, product_subclass_id: int, as_of_date: date, db: Session = Depends(get_db)):
    get_catalog_record(db, Product, product_id, write=True)
    obj = db.query(ProductSubclassWeight).filter(
        ProductSubclassWeight.product_id == product_id, ProductSubclassWeight.product_subclass_id == product_subclass_id, ProductSubclassWeight.as_of_date == as_of_date
    ).first()
    if obj is None:
        raise HTTPException(404, "Product weight not found")
    db.delete(obj)
    db.commit()
    return {"message": "Product weight deleted"}


@router.get("/region-weights", response_model=list[ProductRegionWeightResponse])
def get_region_weights(product_id: int, db: Session = Depends(get_db)):
    get_catalog_record(db, Product, product_id)
    return db.query(ProductRegionWeight).filter(ProductRegionWeight.product_id == product_id).order_by(
        ProductRegionWeight.as_of_date, ProductRegionWeight.region_id
    ).all()


@router.put("/region-weights/{region_id}/{as_of_date}", response_model=ProductRegionWeightResponse)
def set_region_weight(product_id: int, region_id: int, as_of_date: PastDate,
                      data: ProductWeightRequest, db: Session = Depends(get_db)):
    get_catalog_record(db, Product, product_id, write=True)
    obj = db.query(ProductRegionWeight).filter(
        ProductRegionWeight.product_id == product_id, ProductRegionWeight.region_id == region_id, ProductRegionWeight.as_of_date == as_of_date
    ).first()
    if obj is None:
        obj = ProductRegionWeight(product_id=product_id, region_id=region_id, as_of_date=as_of_date)
        db.add(obj)
    obj.weight = data.weight
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/region-weights/{region_id}/{as_of_date}")
def delete_region_weight(product_id: int, region_id: int, as_of_date: date, db: Session = Depends(get_db)):
    get_catalog_record(db, Product, product_id, write=True)
    obj = db.query(ProductRegionWeight).filter(
        ProductRegionWeight.product_id == product_id, ProductRegionWeight.region_id == region_id, ProductRegionWeight.as_of_date == as_of_date
    ).first()
    if obj is None:
        raise HTTPException(404, "Product weight not found")
    db.delete(obj)
    db.commit()
    return {"message": "Product weight deleted"}


@router.get("/currency-weights", response_model=list[ProductCurrencyWeightResponse])
def get_currency_weights(product_id: int, db: Session = Depends(get_db)):
    get_catalog_record(db, Product, product_id)
    return db.query(ProductCurrencyWeight).filter(ProductCurrencyWeight.product_id == product_id).order_by(
        ProductCurrencyWeight.as_of_date, ProductCurrencyWeight.currency_code
    ).all()


@router.put("/currency-weights/{currency_code}/{as_of_date}", response_model=ProductCurrencyWeightResponse)
def set_currency_weight(product_id: int, currency_code: CurrencyCode, as_of_date: PastDate,
                      data: ProductWeightRequest, db: Session = Depends(get_db)):
    get_catalog_record(db, Product, product_id, write=True)
    obj = db.query(ProductCurrencyWeight).filter(
        ProductCurrencyWeight.product_id == product_id, ProductCurrencyWeight.currency_code == currency_code, ProductCurrencyWeight.as_of_date == as_of_date
    ).first()
    if obj is None:
        obj = ProductCurrencyWeight(product_id=product_id, currency_code=currency_code, as_of_date=as_of_date)
        db.add(obj)
    obj.weight = data.weight
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/currency-weights/{currency_code}/{as_of_date}")
def delete_currency_weight(product_id: int, currency_code: CurrencyCode, as_of_date: date, db: Session = Depends(get_db)):
    get_catalog_record(db, Product, product_id, write=True)
    obj = db.query(ProductCurrencyWeight).filter(
        ProductCurrencyWeight.product_id == product_id, ProductCurrencyWeight.currency_code == currency_code, ProductCurrencyWeight.as_of_date == as_of_date
    ).first()
    if obj is None:
        raise HTTPException(404, "Product weight not found")
    db.delete(obj)
    db.commit()
    return {"message": "Product weight deleted"}
