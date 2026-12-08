"""Deterministic demo e-commerce database generator."""

import argparse
import random
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

DEFAULT_DB_PATH = Path("demo_ecommerce.db")

_BASE_DATE = datetime(2025, 1, 1, 9, 0, 0)

_SCHEMA = """
CREATE TABLE customers (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL UNIQUE,
    tier        TEXT NOT NULL CHECK (tier IN ('bronze', 'silver', 'gold')),
    created_at  TEXT NOT NULL
);
CREATE TABLE products (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    category  TEXT NOT NULL,
    price     REAL NOT NULL CHECK (price > 0),
    stock     INTEGER NOT NULL CHECK (stock >= 0)
);
CREATE TABLE orders (
    id            INTEGER PRIMARY KEY,
    customer_id   INTEGER NOT NULL REFERENCES customers(id),
    status        TEXT NOT NULL
                  CHECK (status IN ('pending', 'paid', 'shipped', 'delivered', 'cancelled')),
    total_amount  REAL NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE order_items (
    id          INTEGER PRIMARY KEY,
    order_id    INTEGER NOT NULL REFERENCES orders(id),
    product_id  INTEGER NOT NULL REFERENCES products(id),
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    unit_price  REAL NOT NULL
);
"""

_CUSTOMER_NAMES = [
    "Ayşe Yılmaz", "Mehmet Demir", "Elif Kaya", "Can Öztürk", "Zeynep Arslan",
    "Burak Şahin", "Selin Aydın", "Emre Çelik", "Deniz Koç", "Merve Aksoy",
    "Olivia Bennett", "Liam Carter", "Sofia Rossi", "Noah Fischer", "Emma Dubois",
    "Lucas Silva", "Mia Novak", "Hugo Martin", "Aiko Tanaka", "Omar Haddad",
    "Priya Sharma", "Jonas Berg", "Clara Jensen", "Mateo García",
]  # fmt: skip

_PRODUCTS = [
    ("Wireless Mouse", "Electronics", 24.90),
    ("Mechanical Keyboard", "Electronics", 89.00),
    ("27-inch Monitor", "Electronics", 249.99),
    ("USB-C Hub", "Electronics", 39.50),
    ("Noise Cancelling Headphones", "Electronics", 179.00),
    ("Ergonomic Chair", "Furniture", 319.00),
    ("Standing Desk", "Furniture", 429.00),
    ("Bookshelf", "Furniture", 119.90),
    ("Desk Lamp", "Home", 34.75),
    ("Ceramic Mug", "Home", 12.50),
    ("French Press", "Home", 29.90),
    ("Notebook Set", "Stationery", 9.99),
    ("Gel Pen Pack", "Stationery", 7.45),
    ("Laptop Backpack", "Accessories", 64.00),
    ("Water Bottle", "Accessories", 18.20),
    ("Webcam 1080p", "Electronics", 54.90),
]

_ASCII_MAP = str.maketrans("çğıöşüáéíóú", "cgiosuaeiou")


def _email(name: str) -> str:
    local = name.replace("İ", "I").lower().translate(_ASCII_MAP).replace(" ", ".")
    return f"{local}@example.com"


def _timestamp(rng: random.Random, start: datetime, max_days: int) -> datetime:
    return start + timedelta(days=rng.randrange(max_days), seconds=rng.randrange(12 * 3600))


def _populate(conn: sqlite3.Connection, rng: random.Random) -> None:
    signups: dict[int, datetime] = {}
    for customer_id, name in enumerate(_CUSTOMER_NAMES, start=1):
        signups[customer_id] = _timestamp(rng, _BASE_DATE, 180)
        tier = rng.choices(["bronze", "silver", "gold"], weights=[5, 3, 2])[0]
        conn.execute(
            "INSERT INTO customers VALUES (?, ?, ?, ?, ?)",
            (customer_id, name, _email(name), tier, signups[customer_id].isoformat(" ")),
        )

    for product_id, (name, category, price) in enumerate(_PRODUCTS, start=1):
        conn.execute(
            "INSERT INTO products VALUES (?, ?, ?, ?, ?)",
            (product_id, name, category, price, rng.randrange(0, 200)),
        )

    item_id = 0
    for order_id in range(1, 61):
        customer_id = rng.randint(1, len(_CUSTOMER_NAMES))
        status = rng.choices(
            ["pending", "paid", "shipped", "delivered", "cancelled"],
            weights=[2, 2, 2, 5, 1],
        )[0]
        created_at = _timestamp(rng, signups[customer_id] + timedelta(days=1), 180)

        items = []
        for product_id in rng.sample(range(1, len(_PRODUCTS) + 1), rng.randint(1, 4)):
            item_id += 1
            unit_price = _PRODUCTS[product_id - 1][2]
            items.append((item_id, order_id, product_id, rng.randint(1, 3), unit_price))
        total = round(sum(quantity * price for *_, quantity, price in items), 2)

        conn.execute(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
            (order_id, customer_id, status, total, created_at.isoformat(" ")),
        )
        conn.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?, ?)", items)


def seed_database(path: Path | str = DEFAULT_DB_PATH, *, overwrite: bool = False) -> Path:
    """Create the demo database at ``path`` and return its absolute path."""
    target = Path(path).resolve()
    if target.exists():
        if not overwrite:
            raise FileExistsError(f"{target} already exists")
        target.unlink()

    rng = random.Random(42)  # same sequence as random.seed(42), without global state

    with closing(sqlite3.connect(target)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(_SCHEMA)
        with conn:
            _populate(conn, rng)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the demo e-commerce SQLite database.")
    parser.add_argument("--output", type=Path, default=DEFAULT_DB_PATH, help="database file path")
    parser.add_argument("--force", action="store_true", help="replace an existing file")
    args = parser.parse_args()

    try:
        target = seed_database(args.output, overwrite=args.force)
    except FileExistsError as exc:
        parser.error(f"{exc}; use --force to replace it")

    with closing(sqlite3.connect(target)) as conn:
        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("customers", "products", "orders", "order_items")
        }
    print(f"Created {target}: " + ", ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
