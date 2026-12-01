from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Identity, Integer, Text, text
from app.core.database import Base


class Bucket(Base):
    __tablename__ = "buckets"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=True)
    name = Column(Text, nullable=False)
    sort_order = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
