"""
Database setup - SQLite รองรับหลายเครื่องผ่าน Network Share
หรือเปลี่ยนเป็น MySQL/PostgreSQL ได้ง่าย
"""
import sqlite3
import os
import sys
from datetime import datetime
from werkzeug.security import generate_password_hash

if getattr(sys, "frozen", False):
    # รันเป็น .exe: เก็บ pos.db ข้างไฟล์ exe (โฟลเดอร์เดียวกับโปรแกรม)
    DB_PATH = os.path.join(os.path.dirname(sys.executable), "pos.db")
else:
    DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pos.db")


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")  # รองรับ concurrent access
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()

    # ---------- Users ----------
    c.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('admin','staff')),
        active INTEGER DEFAULT 1,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")

    # ---------- Categories ----------
    c.execute("""
    CREATE TABLE IF NOT EXISTS categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL
    )""")

    # ---------- Products ----------
    c.execute("""
    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        barcode TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        category_id INTEGER,
        price REAL NOT NULL CHECK(price >= 0),
        cost REAL DEFAULT 0,
        stock INTEGER NOT NULL DEFAULT 0,
        unit TEXT DEFAULT 'ชิ้น',
        active INTEGER DEFAULT 1,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (category_id) REFERENCES categories(id)
    )""")

    # ---------- Sales ----------
    c.execute("""
    CREATE TABLE IF NOT EXISTS sales (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        receipt_no TEXT UNIQUE NOT NULL,
        user_id INTEGER NOT NULL,
        total REAL NOT NULL,
        payment REAL NOT NULL,
        change REAL NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    )""")

    c.execute("""
    CREATE TABLE IF NOT EXISTS sale_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sale_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        barcode TEXT NOT NULL,
        name TEXT NOT NULL,
        price REAL NOT NULL,
        qty INTEGER NOT NULL,
        subtotal REAL NOT NULL,
        FOREIGN KEY (sale_id) REFERENCES sales(id) ON DELETE CASCADE,
        FOREIGN KEY (product_id) REFERENCES products(id)
    )""")

    # ---------- Stock movements (audit trail) ----------
    c.execute("""
    CREATE TABLE IF NOT EXISTS stock_movements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER NOT NULL,
        change INTEGER NOT NULL,
        reason TEXT NOT NULL,
        user_id INTEGER,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (product_id) REFERENCES products(id)
    )""")

    # ---------- Default users ----------
    cur = c.execute("SELECT COUNT(*) FROM users").fetchone()
    if cur[0] == 0:
        c.execute(
            "INSERT INTO users (username, password_hash, full_name, role) VALUES (?,?,?,?)",
            ("admin", generate_password_hash("admin123"), "Administrator", "admin"),
        )
        c.execute(
            "INSERT INTO users (username, password_hash, full_name, role) VALUES (?,?,?,?)",
            ("staff1", generate_password_hash("staff123"), "พนักงานคนที่ 1", "staff"),
        )

    # ---------- Sales: คอลัมน์ใหม่สำหรับหน้าขายแบบในรูป (ย้ายฐานข้อมูลเดิมอัตโนมัติ) ----------
    sale_cols = {r[1] for r in c.execute("PRAGMA table_info(sales)").fetchall()}
    for col, ddl in [
        ("discount", "discount REAL DEFAULT 0"),
        ("payment_method", "payment_method TEXT DEFAULT 'cash'"),
        ("customer_name", "customer_name TEXT"),
        ("customer_phone", "customer_phone TEXT"),
        ("returned", "returned INTEGER DEFAULT 0"),
    ]:
        if col not in sale_cols:
            c.execute(f"ALTER TABLE sales ADD COLUMN {ddl}")

    # ---------- Settings (ชื่อร้าน / พร้อมเพย์) ----------
    c.execute("""
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT DEFAULT ''
    )""")
    for k, v in [("store_name", "ร้านสะดวกซื้อ"), ("promptpay_id", "")]:
        c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?,?)", (k, v))

    # ---------- Sample categories ----------
    for name in ["เครื่องดื่ม", "ขนม", "อาหารสำเร็จรูป", "เบเกอรี่", "นมและผลิตภัณฑ์นม", "ของใช้", "บุหรี่",
                 "ขนมขบเคี้ยว", "ของใช้ส่วนตัว", "ของใช้ในบ้าน", "อาหารแห้ง", "เครื่องปรุง",
                 "อาหารกระป๋อง", "ผักผลไม้", "สินค้าพิเศษ", "สินค้าใหม่", "สินค้าแนะนำ",
                 "บริการเติมเงิน", "ชำระบิล"]:
        c.execute("INSERT OR IGNORE INTO categories (name) VALUES (?)", (name,))

    # ---------- Sample products (ตรงกับปุ่มด่วนใน pos.html) ----------
    samples = [
        ("8850001000011", "สินค้าตัวอย่าง 1", "เครื่องดื่ม", 15.00, 10.00, 100),
        ("8850001000028", "สินค้าตัวอย่าง 2", "ขนม", 20.00, 12.00, 100),
        ("8850001000035", "สินค้าตัวอย่าง 3", "อาหารสำเร็จรูป", 35.00, 25.00, 100),
    ]
    for barcode, name, cat_name, price, cost, stock in samples:
        cat = c.execute("SELECT id FROM categories WHERE name=?", (cat_name,)).fetchone()
        c.execute(
            """INSERT OR IGNORE INTO products (barcode, name, category_id, price, cost, stock)
               VALUES (?,?,?,?,?,?)""",
            (barcode, name, cat[0] if cat else None, price, cost, stock),
        )

    # ---------- สินค้าร้านสะดวกซื้อในไทย (th_products.py) ----------
    try:
        from th_products import PRODUCTS as TH_PRODUCTS
    except Exception:
        TH_PRODUCTS = []
    cat_ids = {r[1]: r[0] for r in c.execute("SELECT id, name FROM categories").fetchall()}
    for barcode, name, cat_name, price, cost, stock in TH_PRODUCTS:
        if cat_name not in cat_ids:
            cur2 = c.execute("INSERT INTO categories (name) VALUES (?)", (cat_name,))
            cat_ids[cat_name] = cur2.lastrowid
        c.execute(
            """INSERT OR IGNORE INTO products (barcode, name, category_id, price, cost, stock)
               VALUES (?,?,?,?,?,?)""",
            (barcode, name, cat_ids[cat_name], price, cost, stock),
        )

    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()
    print("✅ Database initialized at:", DB_PATH)
