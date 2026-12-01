from sqlalchemy import BigInteger, Boolean, CHAR, Column, Date, DateTime, ForeignKey, Identity, Numeric, String, Text, text
from app.core.database import Base


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=False)
    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), nullable=False)
    title = Column(String(100), nullable=False)
    purchase_value = Column(Numeric, nullable=False)
    purchase_date = Column(Date, nullable=True)
    asset_subclass_id = Column(BigInteger, ForeignKey("public.asset_subclasses.id"), nullable=False)
    is_managed = Column(Boolean, nullable=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
