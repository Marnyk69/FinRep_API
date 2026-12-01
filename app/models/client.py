from sqlalchemy import BigInteger, Boolean, Column, Date, DateTime, ForeignKey, Identity, Text, func, text
from app.core.database import Base


class Client(Base):
    __tablename__ = "clients"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=False)
    first_name = Column(Text, nullable=False)
    last_name = Column(Text, nullable=False)
    birth_date = Column(Date, nullable=True)
    email = Column(Text, nullable=True)
    phone = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, server_default=text("true"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"), onupdate=func.now())
