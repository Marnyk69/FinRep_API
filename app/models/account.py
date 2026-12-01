from sqlalchemy import BigInteger, CHAR, Column, Date, DateTime, ForeignKey, Identity, String, Text, text
from app.core.database import Base


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=False)
    name = Column(String(100), nullable=True)
    account_number = Column(Text, nullable=False)
    institution_id = Column(BigInteger, ForeignKey("public.institutions.id"), nullable=True)
    account_type_id = Column(BigInteger, ForeignKey("public.account_types.id"), nullable=True)
    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), nullable=False)
    opened_at = Column(Date, nullable=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
