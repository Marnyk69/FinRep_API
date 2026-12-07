"""Outlook of the client's portfolio: the index series the outlook uses, the
split of subclasses proposed by the advisor (sim-allocation) and the simulated
bands calculated by the worker.

The API never calculates and never writes the outputs. It asks the worker to
recalculate one client whenever the result would otherwise be out of date:
after a change of the proposed split, and on reading when the outlook is
missing or older than its inputs."""
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import worker
from app.core.access import get_client
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.metadata import ProductClass, ProductSubclass
from app.models.projection import ClientSimAllocation, IndexReturn, IndexSeries
from app.schemas.projection import IndexSeriesResponse, ProjectionResponse, SimWeight, SimWeightResponse
from app.services import reporting

router = APIRouter(dependencies=[Depends(get_current_user)])


def recalculate(db, client_id):
    """Ask the worker for a new outlook. Returns None, or the reason why it
    could not be calculated; a failure never breaks the request that caused it."""
    db.rollback()                 # do not hold a transaction open while the worker calculates
    try:
        worker.request_projection(client_id)
    except HTTPException as exc:
        return str(exc.detail)
    return None


# ------------------------------------------------------------- index series
@router.get("/index-series", response_model=list[IndexSeriesResponse], tags=["Sim Allocation"])
def list_index_series(db: Session = Depends(get_db)):
    """Series a subclass can be simulated with: source, licence and stored history."""
    return db.query(
        IndexSeries.code, IndexSeries.name, IndexSeries.currency_code, IndexSeries.source, IndexSeries.licence,
        func.min(IndexReturn.month).label("first_month"), func.max(IndexReturn.month).label("last_month"),
        func.count(IndexReturn.month).label("months"),
    ).outerjoin(IndexReturn, IndexReturn.series == IndexSeries.code).group_by(IndexSeries.code).order_by(
        IndexSeries.code).all()


# ------------------------------------------------ split proposed by the advisor
def sim_rows(db, client_id):
    return db.query(
        ClientSimAllocation.client_id, ClientSimAllocation.product_subclass_id,
        ProductSubclass.code.label("product_subclass_code"), ProductSubclass.name.label("product_subclass_name"),
        ProductClass.name.label("product_class_name"), ClientSimAllocation.weight, ClientSimAllocation.updated_at,
    ).join(ProductSubclass, ProductSubclass.id == ClientSimAllocation.product_subclass_id).join(
        ProductClass, ProductClass.id == ProductSubclass.product_class_id
    ).filter(
        ClientSimAllocation.client_id == client_id,
        ClientSimAllocation.advisor_id == db.info["advisor_id"],
    ).order_by(ProductClass.sort_order.nulls_last(), ProductSubclass.sort_order.nulls_last(),
               ProductSubclass.id).all()


@router.get("/clients/{client_id}/sim-allocation", response_model=list[SimWeightResponse],
            tags=["Sim Allocation"])
def get_sim_allocation(client_id: int, db: Session = Depends(get_db)):
    get_client(db, client_id)
    return sim_rows(db, client_id)


@router.put("/clients/{client_id}/sim-allocation", response_model=list[SimWeightResponse],
            tags=["Sim Allocation"])
def set_sim_allocation(
    client_id: int,
    data: Annotated[list[SimWeight], Body(min_length=1, max_length=100)],
    db: Session = Depends(get_db),
):
    """Replace the whole proposed split (the weights must add up to exactly 1)
    and have the outlook of the client recalculated. Only subclasses with an
    index series can be proposed: the others cannot be simulated."""
    get_client(db, client_id, lock=True)          # serializes concurrent saves of one client
    weights = {}
    for item in data:
        if item.product_subclass_id in weights:
            raise HTTPException(422, "Each product subclass may be listed only once")
        weights[item.product_subclass_id] = item.weight
    if sum(weights.values(), Decimal(0)) != 1:
        raise HTTPException(422, "The weights must add up to 1")
    series = dict(db.query(ProductSubclass.id, ProductSubclass.index_series).filter(
        ProductSubclass.id.in_(weights)).all())
    if set(series) != set(weights):
        raise HTTPException(404, "Product subclass not found")
    if None in series.values():
        raise HTTPException(422, "A product subclass without an index series cannot be simulated")
    db.query(ClientSimAllocation).filter(
        ClientSimAllocation.client_id == client_id,
        ClientSimAllocation.advisor_id == db.info["advisor_id"],
    ).delete(synchronize_session=False)
    db.add_all([
        ClientSimAllocation(
            client_id=client_id, product_subclass_id=subclass_id, advisor_id=db.info["advisor_id"],
            weight=weight, updated_at=func.clock_timestamp(),
        ) for subclass_id, weight in weights.items()
    ])
    db.commit()
    recalculate(db, client_id)    # the split is saved either way; see `stale` of the outlook
    return sim_rows(db, client_id)


@router.delete("/clients/{client_id}/sim-allocation", tags=["Sim Allocation"])
def delete_sim_allocation(client_id: int, db: Session = Depends(get_db)):
    get_client(db, client_id, lock=True)
    deleted = db.query(ClientSimAllocation).filter(
        ClientSimAllocation.client_id == client_id,
        ClientSimAllocation.advisor_id == db.info["advisor_id"],
    ).delete(synchronize_session=False)
    if not deleted:
        raise HTTPException(404, "Sim allocation not found")
    db.commit()
    recalculate(db, client_id)
    return {"message": "Sim allocation deleted"}


# -------------------------------------------------------------------- outlook
@router.get("/clients/{client_id}/reports/projection", response_model=ProjectionResponse, tags=["Reports"])
def read_projection(client_id: int, db: Session = Depends(get_db)):
    """The stored outlook. When it is missing or older than the portfolio
    outputs or the proposed split, the worker is asked to recalculate first;
    if that fails, the stored result is returned with `stale` and `detail`."""
    client = get_client(db, client_id)
    result = reporting.get_projection(client_id, db)
    if client.is_active and (result["info"] is None or result["stale"]):
        reason = recalculate(db, client_id)
        result = reporting.get_projection(client_id, db)
        result["detail"] = reason or result["detail"]
    return result
