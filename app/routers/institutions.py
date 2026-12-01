from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.access import Page, paginate, apply_update, catalog_owner, catalog_query, get_catalog_record
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.institution import Institution
from app.schemas.institution import InstitutionCreate, InstitutionResponse, InstitutionUpdate

router = APIRouter(prefix="/institutions", tags=["Institutions"], dependencies=[Depends(get_current_user)])


@router.get("", response_model=list[InstitutionResponse])
def get_institutions(page: Page = Depends(), db: Session = Depends(get_db)):
    return paginate(catalog_query(db, Institution), page, Institution.id)


@router.post("", response_model=InstitutionResponse)
def create_institution(data: InstitutionCreate, shared: bool = False, db: Session = Depends(get_db)):
    obj = Institution(**data.model_dump(), advisor_id=catalog_owner(db, shared))
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.patch("/{institution_id}", response_model=InstitutionResponse)
def update_institution(institution_id: int, data: InstitutionUpdate, db: Session = Depends(get_db)):
    obj = get_catalog_record(db, Institution, institution_id, write=True)
    apply_update(obj, data)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/{institution_id}")
def delete_institution(institution_id: int, db: Session = Depends(get_db)):
    db.delete(get_catalog_record(db, Institution, institution_id, write=True))
    db.commit()
    return {"message": "Institution deleted"}



@router.get("/{institution_id}", response_model=InstitutionResponse)
def read_institution(institution_id: int, db: Session = Depends(get_db)):
    return get_catalog_record(db, Institution, institution_id)
