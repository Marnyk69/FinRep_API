from sqlalchemy import BigInteger, Boolean, CHAR, Column, Date, DateTime, ForeignKey, Identity, Numeric, SmallInteger, Text, func, text
from app.core.database import Base


class AccountProduct(Base):
    __tablename__ = "account_products"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    account_id = Column(BigInteger, ForeignKey("public.accounts.id", ondelete="CASCADE"), nullable=False)
    product_id = Column(BigInteger, ForeignKey("public.products.id"), nullable=False)
    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), nullable=False)
    bucket_id = Column(BigInteger, ForeignKey("public.buckets.id"), nullable=True)
    is_in_portfolio = Column(Boolean, nullable=False, server_default=text("true"))
    is_managed = Column(Boolean, nullable=False, server_default=text("true"))
    is_in_decumulation = Column(Boolean, nullable=False, server_default=text("false"))
    is_secured = Column(Boolean, nullable=False, server_default=text("false"))
    valuation_method = Column(Text, nullable=True)
    start_date = Column(Date, nullable=True)
    takeover_date = Column(Date, nullable=True)
    takeover_value = Column(Numeric, nullable=True)
    end_date = Column(Date, nullable=True)
    one_time_investment = Column(Numeric, nullable=True)
    regular_investment = Column(Numeric, nullable=True)
    payments_per_year = Column(SmallInteger, nullable=True)
    entry_fee = Column(Numeric, nullable=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"), onupdate=func.now())
