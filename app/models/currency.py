from sqlalchemy import CHAR, Column, Date, DateTime, ForeignKey, Numeric, SmallInteger, String, Text, text
from app.core.database import Base


class Currency(Base):
    __tablename__ = "currencies"
    __table_args__ = {"schema": "public"}

    code = Column(CHAR(3), primary_key=True)
    name = Column(Text, nullable=False)
    minor_unit = Column(SmallInteger, nullable=False, server_default=text("2"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ExchangeRate(Base):
    __tablename__ = "exchange_rates"
    __table_args__ = {"schema": "public"}

    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), primary_key=True)
    rate_date = Column(Date, primary_key=True)
    rate = Column(Numeric, nullable=False)
    source = Column(String(50), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
