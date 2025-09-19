import typer
from sqlalchemy import text, func
from sqlalchemy.orm import Session
from datetime import date, timedelta

from database import engine, get_db
from models import Base, Item, StockMove, StockMoveHistory

app = typer.Typer()

@app.command()
def setup_db():
    """
    Creates tables, sets up TiFlash replicas, and inserts initial data.
    """
    print("Creating tables...")
    Base.metadata.create_all(bind=engine)
    print("Tables created.")

    db: Session = next(get_db())
    try:
        # Add TiFlash replicas
        print("Adding TiFlash replicas for stock_moves and stock_moves_history...")
        db.execute(text("ALTER TABLE stock_moves SET TIFLASH REPLICA 1;"))
        db.execute(text("ALTER TABLE stock_moves_history SET TIFLASH REPLICA 1;"))
        print("TiFlash replica setup initiated. It may take a few minutes to become available.")

        # Insert initial data
        print("Inserting initial data...")
        if not db.query(Item).filter(Item.item_id == 101).first():
            item = Item(item_id=101, item_code='SAKE-101', name='純米大吟醸 720ml')
            db.add(item)
            
            # Add initial stock for today
            initial_stock = StockMove(item_id=101, stock_increment=100, date=date.today())
            db.add(initial_stock)
            
            db.commit()
            print(f"Initial item and stock (100 units) for item_id 101 added for date: {date.today()}.")
        else:
            print("Initial data for item_id 101 already exists.")

    finally:
        db.close()


def _get_current_stock(db: Session, item_id: int, target_date: date) -> int:
    """Internal function to get current stock for an item on a specific date."""
    
    query = text("""
        SELECT
            IFNULL((SELECT sum_stock_increment FROM stock_moves_history WHERE item_id = :item_id AND date = :yesterday), 0)
            +
            IFNULL((SELECT SUM(stock_increment) FROM stock_moves WHERE item_id = :item_id AND date = :today), 0)
        AS stock_total_count;
    """)
    
    yesterday = target_date - timedelta(days=1)
    
    result = db.execute(query, {"item_id": item_id, "yesterday": yesterday, "today": target_date}).scalar_one_or_none()
    
    return result or 0

@app.command()
def get_stock(item_id: int = typer.Option(..., "--item-id"), target_date_str: str = typer.Option(str(date.today()), "--date", help="Target date in YYYY-MM-DD format.")):
    """Gets the current calculated stock for an item on a specific date."""
    db: Session = next(get_db())
    try:
        target_date = date.fromisoformat(target_date_str)
        stock_level = _get_current_stock(db, item_id, target_date)
        print(f"Calculated stock for item {item_id} on {target_date_str}: {stock_level}")
    finally:
        db.close()

@app.command()
def add_stock(item_id: int = typer.Option(..., "--item-id"), quantity: int = typer.Option(..., "--quantity"), target_date_str: str = typer.Option(str(date.today()), "--date", help="Target date in YYYY-MM-DD format.")):
    """Adds stock (inbound) for an item on a specific date."""
    db: Session = next(get_db())
    try:
        target_date = date.fromisoformat(target_date_str)
        movement = StockMove(item_id=item_id, stock_increment=quantity, date=target_date)
        db.add(movement)
        db.commit()
        print(f"Successfully added {quantity} units to item {item_id} on {target_date_str}.")
    finally:
        db.close()

@app.command()
def remove_stock_check(item_id: int = typer.Option(..., "--item-id"), quantity: int = typer.Option(..., "--quantity"), target_date_str: str = typer.Option(str(date.today()), "--date", help="Target date in YYYY-MM-DD format.")):
    """Removes stock (outbound) with an app-side check on a specific date."""
    db: Session = next(get_db())
    try:
        target_date = date.fromisoformat(target_date_str)
        current_stock = _get_current_stock(db, item_id, target_date)
        print(f"Current stock on {target_date_str} is {current_stock}. Trying to remove {quantity}.")
        
        if current_stock >= quantity:
            movement = StockMove(item_id=item_id, stock_increment=-quantity, date=target_date)
            db.add(movement)
            db.commit()
            print(f"Successfully removed {quantity} units from item {item_id} on {target_date_str}.")
        else:
            print(f"Failed to remove stock: Insufficient stock. Available: {current_stock}, Required: {quantity}.")
    finally:
        db.close()

@app.command()
def remove_stock_atomic(item_id: int = typer.Option(..., "--item-id"), quantity: int = typer.Option(..., "--quantity"), target_date_str: str = typer.Option(str(date.today()), "--date", help="Target date in YYYY-MM-DD format.")):
    """Removes stock (outbound) atomically on a specific date."""
    db: Session = next(get_db())
    try:
        target_date = date.fromisoformat(target_date_str)
        yesterday = target_date - timedelta(days=1)

        query = text("""
            INSERT INTO stock_moves (item_id, stock_increment, date)
            SELECT :item_id, :quantity, :today
            WHERE
            IFNULL((
                SELECT sum_stock_increment
                FROM stock_moves_history
                WHERE item_id = :item_id
                AND date = :yesterday
            ), 0)
            +
            IFNULL((
                SELECT SUM(stock_increment)
                FROM stock_moves
                WHERE item_id = :item_id
                AND date = :today
            ), 0) >= :abs_quantity;
        """)
        
        result = db.execute(query, {
            "item_id": item_id,
            "quantity": -quantity,
            "today": target_date,
            "yesterday": yesterday,
            "abs_quantity": quantity
        })
        db.commit()
        
        if result.rowcount > 0:
            print(f"Successfully removed {quantity} units from item {item_id} on {target_date_str} (atomic).")
        else:
            print(f"Failed to remove stock on {target_date_str} (atomic): Insufficient stock.")
            
    finally:
        db.close()

@app.command()
def daily_summary(target_date: str = typer.Option(str(date.today()), "--date")):
    """Gets the sum of stock movements for a given day using TiFlash."""
    db: Session = next(get_db())
    try:
        # Using a hint to force reading from TiFlash
        query = text("""
            SELECT /*+ READ_FROM_STORAGE(TIFLASH[stock_moves]) */
                item_id,
                SUM(stock_increment) as stock_level
            FROM stock_moves
            WHERE date = :target_date
            GROUP BY item_id;
        """)
        
        results = db.execute(query, {"target_date": target_date}).fetchall()
        
        print(f"Daily summary for {target_date} (from TiFlash):")
        if not results:
            print("No movements found.")
        for row in results:
            print(f"  Item ID: {row[0]}, Total Increment: {row[1]}")
            
    finally:
        db.close()

@app.command()
def run_batch(target_date: str = typer.Option(..., "--date")):
    """
    Runs the end-of-day batch to consolidate daily movements into the history table.
    This uses TiFlash for reading and an ON DUPLICATE KEY UPDATE (UPSERT) clause.
    """
    db: Session = next(get_db())
    try:
        print(f"Running batch for date: {target_date}...")
        
        query = text("""
            INSERT INTO stock_moves_history (item_id, date, sum_stock_increment)
            SELECT /*+ READ_FROM_STORAGE(TIFLASH[sm]) */
                sm.item_id,
                :target_date AS date,
                IFNULL((
                    SELECT /*+ READ_FROM_STORAGE(TIFLASH[h]) */ h.sum_stock_increment
                    FROM stock_moves_history h
                    WHERE h.item_id = sm.item_id
                    AND h.date = :yesterday
                ), 0) + IFNULL(SUM(sm.stock_increment), 0) AS closing_d
            FROM stock_moves sm
            WHERE sm.date = :target_date
            GROUP BY sm.item_id
            ON DUPLICATE KEY UPDATE
            sum_stock_increment = VALUES(sum_stock_increment),
            updated_at = CURRENT_TIMESTAMP;
        """)
        
        parsed_date = date.fromisoformat(target_date)
        yesterday = parsed_date - timedelta(days=1)
        
        result = db.execute(query, {"target_date": target_date, "yesterday": yesterday})
        db.commit()
        
        print(f"Batch completed. {result.rowcount} rows affected.")
        
    finally:
        db.close()


if __name__ == "__main__":
    app()