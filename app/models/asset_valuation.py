from sqlalchemy import BigInteger, CHAR, CheckConstraint, Column, Date, DateTime, ForeignKey, Identity, Numeric, Text, UniqueConstraint, text
from app.core.database import Base


class AssetValuation(Base):
    __tablename__ = "asset_valuations"
    __table_args__ = (
        CheckConstraint("value >= 0"),
        UniqueConstraint("asset_id", "valuation_date"),
        {"schema": "public"},
    )

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    asset_id = Column(BigInteger, ForeignKey("public.assets.id", ondelete="CASCADE"), nullable=False)
    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), nullable=False)
    valuation_date = Column(Date, nullable=False)
    value = Column(Numeric, nullable=False)
    source = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
