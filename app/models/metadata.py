from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Identity, Integer, String, Text, text
from app.core.database import Base


class AccountType(Base):
    __tablename__ = "account_types"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    name = Column(Text, nullable=False)
    is_tax_advantaged = Column(Boolean, nullable=False, server_default=text("false"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ProductClass(Base):
    __tablename__ = "product_classes"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    code = Column(String(50), nullable=False)
    name = Column(Text, nullable=False)
    sort_order = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ProductSubclass(Base):
    """Subclass of a product class; index_series = series it is simulated with (None = not simulated)."""
    __tablename__ = "product_subclasses"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    product_class_id = Column(BigInteger, ForeignKey("public.product_classes.id"), nullable=False)
    code = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    index_series = Column(Text, ForeignKey("public.index_series.code"), nullable=True)
    sort_order = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class Region(Base):
    __tablename__ = "regions"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    code = Column(String(50), nullable=False)
    name = Column(Text, nullable=False)
    sort_order = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AssetClass(Base):
    __tablename__ = "asset_classes"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    code = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    sort_order = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AssetSubclass(Base):
    __tablename__ = "asset_subclasses"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    asset_class_id = Column(BigInteger, ForeignKey("public.asset_classes.id"), nullable=False)
    code = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    is_investment = Column(Boolean, nullable=False, server_default=text("true"))
    sort_order = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class LiabilityType(Base):
    __tablename__ = "liability_types"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    code = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    sort_order = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class FlowType(Base):
    __tablename__ = "flow_types"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    code = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    direction = Column(Text, nullable=False)    # deposit | withdrawal | final_withdrawal | income | none
    sort_order = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
