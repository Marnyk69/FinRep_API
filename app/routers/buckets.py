from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.access import Page, paginate, apply_update, catalog_owner, catalog_query, get_catalog_record
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.bucket import Bucket
from app.schemas.bucket import BucketCreate, BucketResponse, BucketUpdate

router = APIRouter(prefix="/buckets", tags=["Buckets"], dependencies=[Depends(get_current_user)])


@router.get("", response_model=list[BucketResponse])
def get_buckets(page: Page = Depends(), db: Session = Depends(get_db)):
    return paginate(catalog_query(db, Bucket), page, Bucket.id)


@router.post("", response_model=BucketResponse)
def create_bucket(data: BucketCreate, shared: bool = False, db: Session = Depends(get_db)):
    obj = Bucket(**data.model_dump(), advisor_id=catalog_owner(db, shared))
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.patch("/{bucket_id}", response_model=BucketResponse)
def update_bucket(bucket_id: int, data: BucketUpdate, db: Session = Depends(get_db)):
    obj = get_catalog_record(db, Bucket, bucket_id, write=True)
    apply_update(obj, data)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/{bucket_id}")
def delete_bucket(bucket_id: int, db: Session = Depends(get_db)):
    db.delete(get_catalog_record(db, Bucket, bucket_id, write=True))
    db.commit()
    return {"message": "Bucket deleted"}

