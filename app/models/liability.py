from sqlalchemy import BigInteger, CHAR, Column, Date, DateTime, ForeignKey, Identity, Numeric, Text, text
from app.core.database import Base


class Liability(Base):
    __tablename__ = "liabilities"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=False)
    title = Column(Text, nullable=False)
    liability_type_id = Column(BigInteger, ForeignKey("public.liability_types.id"), nullable=False)
    institution_id = Column(BigInteger, ForeignKey("public.institutions.id"), nullable=True)
    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), nullable=False)
    principal_amount = Column(Numeric, nullable=False)
    interest_rate = Column(Numeric, nullable=True)
    monthly_payment = Column(Numeric, nullable=True)
    start_date = Column(Date, nullable=True)
    maturity_date = Column(Date, nullable=True)
    fixation_end_date = Column(Date, nullable=True)
    collateral_asset_id = Column(BigInteger, ForeignKey("public.assets.id", ondelete="SET NULL"), nullable=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class LiabilityBalance(Base):
    __tablename__ = "liability_balances"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    liability_id = Column(BigInteger, ForeignKey("public.liabilities.id", ondelete="CASCADE"), nullable=False)
    balance_date = Column(Date, nullable=False)
    balance = Column(Numeric, nullable=False)
    source = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
