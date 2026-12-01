from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.access import Page, apply_update, get_client as find_client, paginate
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.client import Client
from app.schemas.client import ClientCreate, ClientResponse, ClientUpdate

router = APIRouter(prefix="/clients", tags=["Clients"], dependencies=[Depends(get_current_user)])


@router.post("", response_model=ClientResponse)
def create_client(data: ClientCreate, db: Session = Depends(get_db)):
    obj = Client(**data.model_dump(), advisor_id=db.info["advisor_id"])
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("", response_model=list[ClientResponse])
def get_clients(include_archived: bool = False, page: Page = Depends(), db: Session = Depends(get_db)):
    # Archived clients (is_active = false) are listed only on request.
    query = db.query(Client).filter(Client.advisor_id == db.info["advisor_id"])
    if not include_archived:
        query = query.filter(Client.is_active.is_(True))
    return paginate(query, page, Client.last_name, Client.first_name, Client.id)


@router.get("/{client_id}", response_model=ClientResponse)
def get_client(client_id: int, db: Session = Depends(get_db)):
    return find_client(db, client_id)


@router.patch("/{client_id}", response_model=ClientResponse)
def update_client(client_id: int, data: ClientUpdate, db: Session = Depends(get_db)):
    obj = find_client(db, client_id)
    apply_update(obj, data)
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/{client_id}")
def delete_client(client_id: int, db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT public.delete_client(CAST(:client_id AS BIGINT))"), {"client_id": client_id})
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "P0002":
            raise HTTPException(404, "Client not found") from exc
        raise
    db.commit()
    return {"message": "Client deleted"}

