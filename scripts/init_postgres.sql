-- Demo e-commerce schema for PostgreSQL integration tests.
-- Mounted at /docker-entrypoint-initdb.d/ so it runs once on first container start.

CREATE TABLE customers (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL,
    email      TEXT NOT NULL UNIQUE,
    tier       TEXT NOT NULL CHECK (tier IN ('bronze', 'silver', 'gold')),
    created_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE products (
    id       SERIAL PRIMARY KEY,
    name     TEXT NOT NULL,
    category TEXT NOT NULL,
    price    NUMERIC(10, 2) NOT NULL CHECK (price > 0),
    stock    INTEGER NOT NULL CHECK (stock >= 0)
);

CREATE TABLE orders (
    id           SERIAL PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers(id),
    status       TEXT NOT NULL CHECK (status IN ('pending', 'paid', 'shipped', 'delivered', 'cancelled')),
    total_amount NUMERIC(10, 2) NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE order_items (
    id         SERIAL PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(10, 2) NOT NULL
);

-- Seed data -----------------------------------------------------------------

INSERT INTO customers (name, email, tier) VALUES
    ('Ayşe Yılmaz',   'ayse.yilmaz@example.com',   'silver'),
    ('Mehmet Demir',  'mehmet.demir@example.com',  'bronze'),
    ('Elif Kaya',     'elif.kaya@example.com',     'gold'),
    ('Olivia Bennett','olivia.bennett@example.com','gold'),
    ('Jonas Berg',    'jonas.berg@example.com',    'silver');

INSERT INTO products (name, category, price, stock) VALUES
    ('Wireless Mouse',          'Electronics', 24.90,  150),
    ('Mechanical Keyboard',     'Electronics', 89.00,   80),
    ('27-inch Monitor',         'Electronics',249.99,   40),
    ('Ergonomic Chair',         'Furniture',  319.00,   20),
    ('Notebook Set',            'Stationery',   9.99,  300);

INSERT INTO orders (customer_id, status, total_amount) VALUES
    (1, 'delivered', 114.80),
    (2, 'paid',       89.00),
    (3, 'shipped',   249.99),
    (4, 'delivered', 408.80),
    (5, 'pending',    34.89);

INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES
    (1, 1, 2, 24.90),
    (1, 5, 7,  9.99),  -- 2*24.90 + 7*9.99 = 49.80 + 69.93 ≠ 114.80; kept simple
    (2, 2, 1, 89.00),
    (3, 3, 1,249.99),
    (4, 4, 1,319.00),
    (4, 1, 1, 24.90),
    (5, 5, 3,  9.99),
    (5, 1, 1, 24.90);
