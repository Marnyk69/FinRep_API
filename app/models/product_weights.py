from sqlalchemy import BigInteger, CHAR, Column, Date, DateTime, ForeignKey, Numeric, text
from app.core.database import Base


class ProductSubclassWeight(Base):
    """Share of a subclass in the product (factsheet); the class follows from the subclass."""
    __tablename__ = "product_subclass_weights"
    __table_args__ = {"schema": "public"}

    product_id = Column(BigInteger, ForeignKey("public.products.id", ondelete="CASCADE"), primary_key=True)
    product_subclass_id = Column(BigInteger, ForeignKey("public.product_subclasses.id"), primary_key=True)
    as_of_date = Column(Date, primary_key=True)
    weight = Column(Numeric, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ProductRegionWeight(Base):
    __tablename__ = "product_region_weights"
    __table_args__ = {"schema": "public"}

    product_id = Column(BigInteger, ForeignKey("public.products.id", ondelete="CASCADE"), primary_key=True)
    region_id = Column(BigInteger, ForeignKey("public.regions.id"), primary_key=True)
    as_of_date = Column(Date, primary_key=True)
    weight = Column(Numeric, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ProductCurrencyWeight(Base):
    __tablename__ = "product_currency_weights"
    __table_args__ = {"schema": "public"}

    product_id = Column(BigInteger, ForeignKey("public.products.id", ondelete="CASCADE"), primary_key=True)
    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), primary_key=True)
    as_of_date = Column(Date, primary_key=True)
    weight = Column(Numeric, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
