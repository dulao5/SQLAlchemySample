# TiDB/TiFlash SQLAlchemy Stock Management PoC

This project is a Proof of Concept (PoC) for a lock-free stock management solution using Python, SQLAlchemy, and TiDB/TiFlash.

## Requirements

- Python 3.8+
- A running TiDB instance (local or remote)
  - eg. `tiup playground v8.5.3 --tiflash 1`

## Setup

1.  **Create a virtual environment:**
    ```bash
    python3 -m venv venv
    source venv/bin/activate
    ```

2.  **Install dependencies:**
    ```bash
    pip install -r requirements.txt
    ```

3.  **Configure database connection:**
    Update the `DATABASE_URI` in `database.py` if your TiDB connection details are different from the default (`mysql+mysqlconnector://root:@127.0.0.1:4000/test`).

4.  **Initialize the database:**
    This command will create the tables, set up TiFlash replicas, and insert initial data.
    ```bash
    python app.py setup-db
    ```
    **Note:** Creating TiFlash replicas can take a few minutes. You can monitor the progress with the following SQL command:
    ```sql
    SELECT AVAILABLE, PROGRESS FROM INFORMATION_SCHEMA.TIFLASH_REPLICA WHERE TABLE_NAME IN ('stock_moves', 'stock_moves_history');
    ```
    Wait until `AVAILABLE` is `1` for both tables before proceeding.

## Usage

The application provides a command-line interface to perform stock operations.

### Add Stock (Inbound)

```bash
# Add 10 units of item 101
python app.py add-stock --item-id 101 --quantity 10
```

### Get Current Stock

```bash
# Get the current stock level for item 101
python app.py get-stock --item-id 101
```

### Remove Stock (Outbound)

There are two ways to handle outbound stock movements.

1.  **With Application-Side Check:**
    The application first checks the available stock and then proceeds with the removal if the stock is sufficient.
    ```bash
    # Try to remove 20 units of item 101
    python app.py remove-stock-check --item-id 101 --quantity 20
    ```

2.  **With Database-Side Check:**
    A single `INSERT ... SELECT ... WHERE` query attempts the stock removal only if the condition (sufficient stock) is met. This is an atomic and non-locking approach.
    ```bash
    # Try to remove 10 units of item 101, will only succeed if stock is >= 10
    python app.py remove-stock-atomic --item-id 101 --quantity 10
    ```

### View Daily Movements

This command uses TiFlash to read the `stock_moves` table and show the sum of movements for the current day.
```bash
python app.py daily-summary
```

### Run End-of-Day Batch

This command simulates a daily batch process. It calculates the closing stock for a given day from `stock_moves` (read from TiFlash) and upserts it into the `stock_moves_history` table.
```bash
# Run batch for today's date
python app.py run-batch --date $(date +%Y-%m-%d)

# Run batch for a specific date
python app.py run-batch --date 2025-09-10
```

