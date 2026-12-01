from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Numeric, text
from app.core.database import Base


class AssetOwnership(Base):
    __tablename__ = "asset_ownership"
    __table_args__ = {"schema": "public"}

    asset_id = Column(BigInteger, ForeignKey("public.assets.id", ondelete="CASCADE"), primary_key=True)
    client_id = Column(BigInteger, ForeignKey("public.clients.id", ondelete="CASCADE"), primary_key=True)
    ownership_share = Column(Numeric, nullable=False, server_default=text("1"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AccountOwnership(Base):
    __tablename__ = "account_ownership"
    __table_args__ = {"schema": "public"}

    account_id = Column(BigInteger, ForeignKey("public.accounts.id", ondelete="CASCADE"), primary_key=True)
    client_id = Column(BigInteger, ForeignKey("public.clients.id", ondelete="CASCADE"), primary_key=True)
    ownership_share = Column(Numeric, nullable=False, server_default=text("1"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class LiabilityOwnership(Base):
    __tablename__ = "liability_ownership"
    __table_args__ = {"schema": "public"}

    liability_id = Column(BigInteger, ForeignKey("public.liabilities.id", ondelete="CASCADE"), primary_key=True)
    client_id = Column(BigInteger, ForeignKey("public.clients.id", ondelete="CASCADE"), primary_key=True)
    ownership_share = Column(Numeric, nullable=False, server_default=text("1"))
