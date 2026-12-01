from sqlalchemy import BigInteger, Boolean, CHAR, Column, Date, DateTime, ForeignKey, Identity, Numeric, SmallInteger, Text, func, text
from app.core.database import Base


class Product(Base):
    __tablename__ = "products"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=True)
    title = Column(Text, nullable=False)
    isin = Column(CHAR(12), nullable=True)
    ticker = Column(Text, nullable=True)
    product_class_id = Column(BigInteger, ForeignKey("public.product_classes.id"), nullable=False)
    producer_id = Column(BigInteger, ForeignKey("public.institutions.id"), nullable=True)
    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), nullable=False)
    is_currency_hedged = Column(Boolean, nullable=False, server_default=text("false"))
    strategy = Column(Text, nullable=True)
    valid_from = Column(Date, nullable=True)
    valid_to = Column(Date, nullable=True)
    risk_level = Column(SmallInteger, nullable=True)
    min_horizon_years = Column(Numeric, nullable=True)
    lock_up_years = Column(Numeric, nullable=True)
    liquidity_days = Column(SmallInteger, nullable=True)
    min_investment = Column(Numeric, nullable=True)
    distribution_frequency = Column(SmallInteger, nullable=True)
    valuation_method = Column(Text, nullable=True)
    entry_fee = Column(Numeric, nullable=True)
    management_fee = Column(Numeric, nullable=True)
    performance_fee = Column(Numeric, nullable=True)
    performance_hurdle = Column(Numeric, nullable=True)
    ter = Column(Numeric, nullable=True)
    ms_category = Column(Text, nullable=True)
    ms_star_rating = Column(SmallInteger, nullable=True)
    ms_medalist_rating = Column(Text, nullable=True)
    ms_esg_globes = Column(SmallInteger, nullable=True)
    aum = Column(Numeric, nullable=True)
    aum_date = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"), onupdate=func.now())
