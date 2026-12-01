from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.access import Page, paginate, apply_update, catalog_owner, catalog_query, get_catalog_record
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.institution import Institution
from app.models.product import Product
from app.schemas.product import ProductCreate, ProductResponse, ProductUpdate

router = APIRouter(prefix="/products", tags=["Products"], dependencies=[Depends(get_current_user)])


def validate_producer(db, product):
    if product.producer_id is not None:
        producer = get_catalog_record(db, Institution, product.producer_id)
        if product.advisor_id is None and producer.advisor_id is not None:
            raise HTTPException(422, "A shared product requires a shared institution")


@router.post("", response_model=ProductResponse)
def create_product(data: ProductCreate, shared: bool = False, db: Session = Depends(get_db)):
    obj = Product(**data.model_dump(), advisor_id=catalog_owner(db, shared))
    validate_producer(db, obj)
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("", response_model=list[ProductResponse])
def get_products(page: Page = Depends(), db: Session = Depends(get_db)):
    return paginate(catalog_query(db, Product), page, Product.id)


@router.get("/{product_id}", response_model=ProductResponse)
def get_product(product_id: int, db: Session = Depends(get_db)):
    return get_catalog_record(db, Product, product_id)


@router.patch("/{product_id}", response_model=ProductResponse)
def update_product(product_id: int, data: ProductUpdate, db: Session = Depends(get_db)):
    obj = get_catalog_record(db, Product, product_id, write=True)
    apply_update(obj, data)
    validate_producer(db, obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/{product_id}")
def delete_product(product_id: int, db: Session = Depends(get_db)):
    db.delete(get_catalog_record(db, Product, product_id, write=True))
    db.commit()
    return {"message": "Product deleted"}

