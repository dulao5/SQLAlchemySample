from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    String,
    Date,
    DateTime,
    BigInteger,
    func,
    PrimaryKeyConstraint,
)
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class Item(Base):
    __tablename__ = "items"
    item_id = Column(Integer, primary_key=True)
    item_code = Column(String(64), unique=True, nullable=False)
    name = Column(String(255), nullable=False)

class StockMove(Base):
    __tablename__ = "stock_moves"
    stock_moves_id = Column(BigInteger, autoincrement=True)
    item_id = Column(Integer, nullable=False)
    stock_increment = Column(Integer, nullable=False, default=0)
    date = Column(Date, nullable=False)
    updated_at = Column(DateTime, nullable=False, default=func.now())

    __table_args__ = (
        PrimaryKeyConstraint('date', 'item_id', 'stock_moves_id'),
        {},
    )

class StockMoveHistory(Base):
    __tablename__ = "stock_moves_history"
    stock_moves_history_id = Column(BigInteger, autoincrement=True)
    item_id = Column(Integer, nullable=False)
    sum_stock_increment = Column(Integer, nullable=False, default=0)
    date = Column(Date, nullable=False)
    updated_at = Column(DateTime, nullable=False, default=func.now(), onupdate=func.now())

    __table_args__ = (
        PrimaryKeyConstraint('item_id', 'date'),
        {},
    )

