import os
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.engine import Engine
from dotenv import load_dotenv

load_dotenv()

# Default connection string for local TiDB
# You can override this by creating a .env file with DATABASE_URI="your_connection_string"
DATABASE_URI = os.getenv("DATABASE_URI", "mysql+mysqlconnector://root:@127.0.0.1:4000/test")

engine = create_engine(DATABASE_URI, echo=False)

# TiFlash Result Materialization requires removing STRICT_TRANS_TABLES and STRICT_ALL_TABLES from sql_mode
@event.listens_for(Engine, "connect")
def set_sql_mode(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("SET SESSION sql_mode=(SELECT REPLACE(REPLACE(@@sql_mode, 'STRICT_TRANS_TABLES', ''), 'STRICT_ALL_TABLES', ''))")
    cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    """
    Function to get a database session.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
