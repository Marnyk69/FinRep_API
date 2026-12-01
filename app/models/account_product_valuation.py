from sqlalchemy import BigInteger, CHAR, Column, Date, DateTime, ForeignKey, Identity, Numeric, String, text
from app.core.database import Base


class AccountProductValuation(Base):
    __tablename__ = "account_product_valuations"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    account_product_id = Column(BigInteger, ForeignKey("public.account_products.id", ondelete="CASCADE"), nullable=False)
    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), nullable=False)
    valuation_date = Column(Date, nullable=False)
    value = Column(Numeric, nullable=False)
    source = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
