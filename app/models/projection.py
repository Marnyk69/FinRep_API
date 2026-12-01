from sqlalchemy import CHAR, BigInteger, Column, Date, DateTime, ForeignKey, Numeric, Text, text
from app.core.database import Base


class IndexSeries(Base):
    """Index series a subclass can be simulated with (maintained by sql/projection.sql)."""
    __tablename__ = "index_series"
    __table_args__ = {"schema": "public"}

    code = Column(Text, primary_key=True)
    name = Column(Text, nullable=False)
    currency_code = Column(CHAR(3), nullable=False)
    source = Column(Text, nullable=False)
    licence = Column(Text, nullable=False)


class IndexReturn(Base):
    """Monthly return of an index series (written by the worker only)."""
    __tablename__ = "index_returns"
    __table_args__ = {"schema": "public"}

    series = Column(Text, ForeignKey("public.index_series.code"), primary_key=True)
    month = Column(Date, primary_key=True)
    return_ = Column("return", Numeric, nullable=False)
    loaded_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ClientSimAllocation(Base):
    """Split of subclasses the advisor proposes for a client."""
    __tablename__ = "client_sim_allocations"
    __table_args__ = {"schema": "public"}

    client_id = Column(BigInteger, ForeignKey("public.clients.id", ondelete="CASCADE"), primary_key=True)
    product_subclass_id = Column(BigInteger, ForeignKey("public.product_subclasses.id"), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=False)
    weight = Column(Numeric, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
