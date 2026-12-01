from sqlalchemy import BigInteger, CHAR, Column, DateTime, ForeignKey, Identity, Text, text
from app.core.database import Base


class Institution(Base):
    __tablename__ = "institutions"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=True)
    name = Column(Text, nullable=False)
    institution_type = Column(Text, nullable=True)
    country_code = Column(CHAR(2), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
