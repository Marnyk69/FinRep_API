from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.access import Page, apply_update, paginate, require_admin
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.metadata import (
    AccountType, ProductClass, ProductSubclass, Region, AssetClass, AssetSubclass, LiabilityType, FlowType,
)
from app.schemas import metadata as schemas

router = APIRouter(dependencies=[Depends(get_current_user)])


def register_dictionary(path, model, create_schema, update_schema, response_schema):
    """Shared dictionaries have identical CRUD and require an admin for every write."""
    resource = APIRouter(prefix=path, tags=[model.__name__])

    def find(db, record_id):
        obj = db.query(model).filter(model.id == record_id).first()
        if obj is None:
            raise HTTPException(404, "Dictionary record not found")
        return obj

    @resource.get("", response_model=list[response_schema])
    def list_records(page: Page = Depends(), db: Session = Depends(get_db)):
        return paginate(db.query(model), page, model.id)

    @resource.get("/{record_id}", response_model=response_schema)
    def read_record(record_id: int, db: Session = Depends(get_db)):
        return find(db, record_id)

    @resource.post("", response_model=response_schema)
    def create_record(data: create_schema, db: Session = Depends(get_db)):
        require_admin(db)
        obj = model(**data.model_dump())
        db.add(obj)
        db.commit()
        db.refresh(obj)
        return obj

    @resource.patch("/{record_id}", response_model=response_schema)
    def update_record(record_id: int, data: update_schema, db: Session = Depends(get_db)):
        require_admin(db)
        obj = find(db, record_id)
        apply_update(obj, data)
        db.commit()
        db.refresh(obj)
        return obj

    @resource.delete("/{record_id}")
    def delete_record(record_id: int, db: Session = Depends(get_db)):
        require_admin(db)
        db.delete(find(db, record_id))
        db.commit()
        return {"message": "Dictionary record deleted"}

    router.include_router(resource)


for path, model, schema_name in (
    ("/account-types", AccountType, "AccountType"),
    ("/product-classes", ProductClass, "ProductClass"),
    ("/product-subclasses", ProductSubclass, "ProductSubclass"),
    ("/regions", Region, "Region"),
    ("/asset-classes", AssetClass, "Dictionary"),
    ("/asset-subclasses", AssetSubclass, "AssetSubclass"),
    ("/liability-types", LiabilityType, "Dictionary"),
    ("/flow-types", FlowType, "FlowType"),
):
    register_dictionary(path, model, getattr(schemas, schema_name + "Create"),
                        getattr(schemas, schema_name + "Update"), getattr(schemas, schema_name + "Response"))
