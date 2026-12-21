from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session, send_from_directory
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from datetime import datetime, timedelta
from decimal import Decimal
import random, string, io, os, sys, threading, webbrowser

from database import get_db, init_db


def _resource_dir():
    # ตอนรันเป็น .exe (PyInstaller) ไฟล์ templates/static จะถูกแตกไว้ใน temp (_MEIPASS)
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


_BASE = _resource_dir()
app = Flask(__name__, template_folder=os.path.join(_BASE, "templates"),
            static_folder=os.path.join(_BASE, "static"))
app.secret_key = "CHANGE_THIS_SECRET_KEY_IN_PRODUCTION"
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

login_manager = LoginManager(app)
login_manager.login_view = "login"


# =============== User Model ===============
class User(UserMixin):
    def __init__(self, row):
        self.id = row["id"]
        self.username = row["username"]
        self.full_name = row["full_name"]
        self.role = row["role"]

    @property
    def is_admin(self):
        return self.role == "admin"


@login_manager.user_loader
def load_user(user_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
    conn.close()
    return User(row) if row else None


# =============== Utility ===============
def gen_receipt_no():
    now = datetime.now()
    return f"R{now.strftime('%Y%m%d%H%M%S')}{random.randint(100,999)}"


# =============== Auth ===============
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        conn = get_db()
        row = conn.execute(
            "SELECT * FROM users WHERE username=? AND active=1", (username,)
        ).fetchone()
        conn.close()
        if row and check_password_hash(row["password_hash"], password):
            login_user(User(row))
            return redirect(url_for("pos"))
        flash("ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง", "danger")
    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))


# =============== POS (หน้าขาย) ===============
@app.route("/")
@login_required
def pos():
    conn = get_db()
    cats = conn.execute("""
        SELECT c.*, COUNT(p.id) AS prod_count
        FROM categories c LEFT JOIN products p ON p.category_id = c.id AND p.active = 1
        GROUP BY c.id ORDER BY c.name
    """).fetchall()
    settings = {r["key"]: r["value"] for r in conn.execute("SELECT * FROM settings").fetchall()}
    total_prod = conn.execute("SELECT COUNT(*) FROM products WHERE active=1").fetchone()[0]
    conn.close()
    return render_template("pos.html", categories=[dict(c) for c in cats], settings=settings, total_prod=total_prod)


# =============== Settings + PromptPay QR ===============
def get_setting(key, default=""):
    conn = get_db()
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def _tlv(tag, value):
    return f"{tag}{len(value):02d}{value}"


def _crc16(data):
    crc = 0xFFFF
    for ch in data:
        crc ^= ord(ch) << 8
        for _ in range(8):
            crc = (crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return f"{crc:04X}"


def promptpay_payload(promptpay_id, amount):
    """สร้างข้อความ PromptPay (EMVCo) ให้แอปธนาคารสแกนจ่ายได้จริง"""
    pid = "".join(c for c in (promptpay_id or "") if c.isdigit())
    if len(pid) == 10 and pid.startswith("0"):          # เบอร์มือถือ
        account = "0066" + pid[1:]
        sub = _tlv("01", account)
    elif len(pid) == 13:                                 # เลขบัตรประชาชน
        sub = _tlv("02", pid)
    elif len(pid) == 15:                                 # e-Wallet
        sub = _tlv("03", pid)
    else:
        return None
    merchant = _tlv("00", "A000000677010111") + sub     # PromptPay AID
    body = (_tlv("00", "01") + _tlv("01", "11") + _tlv("29", merchant)
            + _tlv("53", "764")                          # สกุลเงินบาท
            + _tlv("54", f"{float(amount):.2f}") + _tlv("58", "TH"))
    return body + "6304" + _crc16(body + "6304")


@app.route("/api/qr")
@login_required
def api_qr():
    try:
        amount = float(request.args.get("amount", 0))
    except ValueError:
        amount = 0
    text = promptpay_payload(get_setting("promptpay_id"), amount)
    configured = text is not None
    if not configured:
        text = f"ConveniencePOS:{amount:.2f} (ตั้งค่า PromptPay ID ในปุ่ม ตั้งค่า F10)"
    try:
        import segno
        svg = segno.make(text, error="m").svg_inline(scale=4, border=2, dark="#0d2f57")
        return svg, 200, {"Content-Type": "image/svg+xml", "X-QR-Configured": "1" if configured else "0"}
    except ImportError:
        return jsonify({"ok": False, "message": "segno ไม่ได้ติดตั้ง"}), 500


def _qr_dir():
    """โฟลเดอร์รูป QR ของร้าน: ข้างไฟล์ .exe (ตอนติดตั้ง) หรือใน pos_system (ตอนรันโค้ด)"""
    if getattr(sys, "frozen", False):
        d = os.path.join(os.path.dirname(sys.executable), "qr_codes")
    else:
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qr_codes")
    os.makedirs(d, exist_ok=True)
    return d


@app.route("/api/store_qr")
@login_required
def api_store_qr():
    """รูป QR ที่เจ้าของร้านวางไว้ในโฟลเดอร์ qr_codes ข้างโปรแกรม
    kind=qr_payment -> qr_payment.png/.jpg/...  kind=promptpay -> promptpay.png/.jpg/..."""
    kind = request.args.get("kind", "qr_payment")
    prefixes = {"qr_payment": "qr_payment", "promptpay": "promptpay", "cash": "cash"}
    prefix = prefixes.get(kind)
    if not prefix:
        return jsonify({"ok": False, "message": "ชนิด QR ไม่ถูกต้อง"}), 400
    d = _qr_dir()
    for name in sorted(os.listdir(d)):
        stem, ext = os.path.splitext(name)
        if stem.lower() == prefix and ext.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"):
            return send_from_directory(d, name, max_age=0)
    return jsonify({"ok": False, "message": "ยังไม่มีรูป QR ในโฟลเดอร์ qr_codes"}), 404


@app.route("/api/settings")
@login_required
def api_settings_get():
    conn = get_db()
    rows = {r["key"]: r["value"] for r in conn.execute("SELECT * FROM settings").fetchall()}
    conn.close()
    return jsonify({"ok": True, "settings": rows})


@app.route("/api/settings", methods=["POST"])
@login_required
def api_settings_post():
    data = request.get_json(silent=True) or {}
    allowed = {"store_name", "promptpay_id"}
    conn = get_db()
    for k in allowed:
        if k in data:
            conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (k, str(data[k]).strip()))
    conn.commit(); conn.close()
    return jsonify({"ok": True})


@app.route("/api/receipt/<receipt_no>")
@login_required
def api_receipt(receipt_no):
    conn = get_db()
    s = conn.execute("SELECT * FROM sales WHERE receipt_no=?", (receipt_no,)).fetchone()
    if not s:
        conn.close(); return jsonify({"ok": False, "message": "ไม่พบเลขที่บิลนี้"}), 404
    items = conn.execute("SELECT * FROM sale_items WHERE sale_id=?", (s["id"],)).fetchall()
    conn.close()
    return jsonify({"ok": True, "sale": dict(s), "items": [dict(i) for i in items]})


@app.route("/api/return", methods=["POST"])
@login_required
def api_return():
    """คืนสินค้าทั้งบิล: วนสต๊อกกลับเข้า"""
    receipt_no = (request.get_json(silent=True) or {}).get("receipt_no", "").strip()
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        s = conn.execute("SELECT * FROM sales WHERE receipt_no=?", (receipt_no,)).fetchone()
        if not s:
            raise ValueError("ไม่พบเลขที่บิลนี้")
        if s["returned"]:
            raise ValueError("บิลนี้คืนสินค้าไปแล้ว")
        items = conn.execute("SELECT * FROM sale_items WHERE sale_id=?", (s["id"],)).fetchall()
        for it in items:
            conn.execute("UPDATE products SET stock = stock + ? WHERE id=?", (it["qty"], it["product_id"]))
            conn.execute("INSERT INTO stock_movements (product_id, change, reason, user_id) VALUES (?,?,?,?)",
                         (it["product_id"], it["qty"], f"คืนสินค้า #{receipt_no}", current_user.id))
        conn.execute("UPDATE sales SET returned=1 WHERE id=?", (s["id"],))
        conn.commit()
        return jsonify({"ok": True, "message": f"คืนสินค้าบิล {receipt_no} เรียบร้อย วนสต๊อกกลับแล้ว"})
    except Exception as e:
        conn.rollback(); return jsonify({"ok": False, "message": str(e)}), 400
    finally:
        conn.close()


@app.route("/api/stock_in", methods=["POST"])
@login_required
def api_stock_in():
    data = request.get_json(silent=True) or {}
    barcode = str(data.get("barcode", "")).strip()
    try:
        qty = int(data.get("qty", 0))
    except (TypeError, ValueError):
        qty = 0
    if qty <= 0:
        return jsonify({"ok": False, "message": "จำนวนต้องมากกว่า 0"}), 400
    conn = get_db()
    p = conn.execute("SELECT * FROM products WHERE barcode=? AND active=1", (barcode,)).fetchone()
    if not p:
        conn.close(); return jsonify({"ok": False, "message": "ไม่พบสินค้าบาร์โค้ดนี้"}), 404
    conn.execute("UPDATE products SET stock = stock + ? WHERE id=?", (qty, p["id"]))
    conn.execute("INSERT INTO stock_movements (product_id, change, reason, user_id) VALUES (?,?,?,?)",
                 (p["id"], qty, "รับสินค้าเข้า", current_user.id))
    conn.commit()
    new_stock = conn.execute("SELECT stock FROM products WHERE id=?", (p["id"],)).fetchone()[0]
    conn.close()
    return jsonify({"ok": True, "name": p["name"], "stock": new_stock})


# --------- API: ค้นหาสินค้าจากบาร์โค้ด ----------
@app.route("/api/product/<barcode>")
@login_required
def api_product(barcode):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM products WHERE barcode=? AND active=1", (barcode,)
    ).fetchone()
    conn.close()
    if not row:
        return jsonify({"ok": False, "message": "ไม่พบสินค้าในระบบ"}), 404
    return jsonify({
        "ok": True,
        "product": {
            "id": row["id"],
            "barcode": row["barcode"],
            "name": row["name"],
            "price": row["price"],
            "stock": row["stock"],
            "unit": row["unit"],
        },
    })


# --------- API: รายการสินค้าในหน้าขาย (ค้นหา/กรองหมวด) ----------
@app.route("/api/products")
@login_required
def api_products():
    q = request.args.get("q", "").strip()
    cat = request.args.get("category_id", "").strip()
    try:
        limit = min(int(request.args.get("limit", 300)), 1000)
    except ValueError:
        limit = 300
    sql = """SELECT p.id, p.barcode, p.name, p.price, p.stock, p.unit, c.name AS category_name
             FROM products p LEFT JOIN categories c ON p.category_id = c.id
             WHERE p.active = 1 AND p.stock > 0"""
    params = []
    if q:
        sql += " AND (p.name LIKE ? OR p.barcode LIKE ?)"
        params += [f"%{q}%", f"%{q}%"]
    if cat.isdigit():
        sql += " AND p.category_id = ?"
        params.append(int(cat))
    sql += " ORDER BY p.name LIMIT ?"
    params.append(limit)
    conn = get_db()
    rows = conn.execute(sql, params).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM products WHERE active=1 AND stock>0").fetchone()[0]
    conn.close()
    return jsonify({"ok": True, "total_all": total, "count": len(rows),
                    "products": [dict(r) for r in rows]})


# --------- API: บันทึกการขาย ----------
@app.route("/api/checkout", methods=["POST"])
@login_required
def api_checkout():
    data = request.get_json()
    items = data.get("items", [])
    payment = float(data.get("payment", 0) or 0)
    try:
        discount = max(0.0, float(data.get("discount", 0) or 0))
    except (TypeError, ValueError):
        discount = 0.0
    payment_method = data.get("payment_method", "cash") or "cash"
    if payment_method not in ("cash", "qr", "promptpay"):
        payment_method = "cash"
    customer_name = (data.get("customer_name") or "").strip()[:80]
    customer_phone = (data.get("customer_phone") or "").strip()[:30]

    if not items:
        return jsonify({"ok": False, "message": "ไม่มีสินค้าในตะกร้า"}), 400

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")

        # ตรวจสต๊อก + คำนวณราคา (ใช้ราคาจาก DB เพื่อความปลอดภัย)
        total = 0.0
        prepared = []
        for it in items:
            p = conn.execute(
                "SELECT * FROM products WHERE id=? AND active=1", (it["product_id"],)
            ).fetchone()
            if not p:
                raise ValueError(f"ไม่พบสินค้า ID {it['product_id']}")
            if p["stock"] < it["qty"]:
                raise ValueError(f"สต๊อก '{p['name']}' ไม่พอ (เหลือ {p['stock']})")
            subtotal = p["price"] * it["qty"]
            total += subtotal
            prepared.append({
                "product_id": p["id"],
                "barcode": p["barcode"],
                "name": p["name"],
                "price": p["price"],
                "qty": it["qty"],
                "subtotal": subtotal,
            })

        discount = min(discount, total)
        net_total = round(total - discount, 2)
        if payment_method != "cash":
            payment = net_total  # QR/บัตร/พร้อมเพย์ จ่ายยอดสุทธิพอดี ไม่มีเงินทอน
        if payment < net_total:
            raise ValueError(f"เงินที่รับไม่พอ (ต้องชำระ {net_total:.2f})")

        change = round(payment - net_total, 2)
        receipt = gen_receipt_no()

        cur = conn.execute(
            """INSERT INTO sales (receipt_no, user_id, total, payment, change,
               discount, payment_method, customer_name, customer_phone)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (receipt, current_user.id, net_total, payment, change,
             discount, payment_method, customer_name or None, customer_phone or None),
        )
        sale_id = cur.lastrowid

        for p in prepared:
            conn.execute(
                """INSERT INTO sale_items (sale_id, product_id, barcode, name, price, qty, subtotal)
                   VALUES (?,?,?,?,?,?,?)""",
                (sale_id, p["product_id"], p["barcode"], p["name"],
                 p["price"], p["qty"], p["subtotal"]),
            )
            conn.execute(
                "UPDATE products SET stock = stock - ? WHERE id=?",
                (p["qty"], p["product_id"]),
            )
            conn.execute(
                "INSERT INTO stock_movements (product_id, change, reason, user_id) VALUES (?,?,?,?)",
                (p["product_id"], -p["qty"], f"ขาย #{receipt}", current_user.id),
            )

        conn.commit()
        return jsonify({
            "ok": True,
            "receipt_no": receipt,
            "total": net_total,
            "subtotal": total,
            "discount": discount,
            "payment_method": payment_method,
            "customer_name": customer_name,
            "payment": payment,
            "change": change,
            "items": prepared,
            "cashier": current_user.full_name,
            "datetime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
    except Exception as e:
        conn.rollback()
        return jsonify({"ok": False, "message": str(e)}), 400
    finally:
        conn.close()


# =============== จัดการสินค้า (Admin) ===============
@app.route("/products")
@login_required
def products():
    if not current_user.is_admin:
        flash("ไม่มีสิทธิ์เข้าถึง", "danger")
        return redirect(url_for("pos"))
    conn = get_db()
    rows = conn.execute("""
        SELECT p.*, c.name AS category_name
        FROM products p LEFT JOIN categories c ON p.category_id=c.id
        ORDER BY p.name
    """).fetchall()
    cats = conn.execute("SELECT * FROM categories ORDER BY name").fetchall()
    conn.close()
    return render_template("products.html", products=rows, categories=cats)


@app.route("/products/save", methods=["POST"])
@login_required
def product_save():
    if not current_user.is_admin:
        return jsonify({"ok": False, "message": "ไม่มีสิทธิ์"}), 403
    d = request.form
    pid = d.get("id")
    barcode = d.get("barcode", "").strip()
    name = d.get("name", "").strip()
    price = float(d.get("price", 0))
    cost = float(d.get("cost", 0) or 0)
    stock = int(d.get("stock", 0))
    unit = d.get("unit", "ชิ้น")
    category_id = d.get("category_id") or None

    if not barcode or not name:
        flash("กรุณากรอกบาร์โค้ดและชื่อสินค้า", "danger")
        return redirect(url_for("products"))

    conn = get_db()
    try:
        if pid:  # update
            conn.execute("""UPDATE products SET barcode=?, name=?, category_id=?,
                            price=?, cost=?, stock=?, unit=? WHERE id=?""",
                         (barcode, name, category_id, price, cost, stock, unit, pid))
            flash("อัปเดตสินค้าแล้ว", "success")
        else:    # insert
            conn.execute("""INSERT INTO products (barcode, name, category_id, price, cost, stock, unit)
                            VALUES (?,?,?,?,?,?,?)""",
                         (barcode, name, category_id, price, cost, stock, unit))
            flash("เพิ่มสินค้าแล้ว", "success")
        conn.commit()
    except Exception as e:
        flash(f"ผิดพลาด: {e}", "danger")
    finally:
        conn.close()
    return redirect(url_for("products"))


@app.route("/products/delete/<int:pid>", methods=["POST"])
@login_required
def product_delete(pid):
    if not current_user.is_admin:
        return jsonify({"ok": False, "message": "ไม่มีสิทธิ์"}), 403
    conn = get_db()
    conn.execute("UPDATE products SET active=0 WHERE id=?", (pid,))
    conn.commit()
    conn.close()
    flash("ลบสินค้าแล้ว (ปิดการใช้งาน)", "success")
    return redirect(url_for("products"))


# =============== รายงานสรุป ===============
@app.route("/dashboard")
@login_required
def dashboard():
    period = request.args.get("period", "day")  # day | week | month | year
    conn = get_db()

    now = datetime.now()
    if period == "day":
        start = now.strftime("%Y-%m-%d 00:00:00")
        label = f"วันนี้ ({now.strftime('%d/%m/%Y')})"
        group_fmt = "%Y-%m-%d"
    elif period == "week":
        start_dt = now - timedelta(days=now.weekday())
        start = start_dt.strftime("%Y-%m-%d 00:00:00")
        label = f"สัปดาห์นี้ (เริ่ม {start_dt.strftime('%d/%m/%Y')})"
        group_fmt = "%Y-%m-%d"
    elif period == "month":
        start = now.strftime("%Y-%m-01 00:00:00")
        label = f"เดือนนี้ ({now.strftime('%m/%Y')})"
        group_fmt = "%Y-%m-%d"
    else:  # year
        start = now.strftime("%Y-01-01 00:00:00")
        label = f"ปีนี้ ({now.year})"
        group_fmt = "%Y-%m"

    totals = conn.execute("""
        SELECT COUNT(*) AS bills, COALESCE(SUM(total),0) AS revenue
        FROM sales WHERE created_at >= ?
    """, (start,)).fetchone()

    daily = conn.execute("""
        SELECT strftime(?, created_at) AS period, COUNT(*) AS bills, SUM(total) AS revenue
        FROM sales WHERE created_at >= ?
        GROUP BY period ORDER BY period
    """, (group_fmt, start)).fetchall()

    top_products = conn.execute("""
        SELECT si.name, SUM(si.qty) AS qty, SUM(si.subtotal) AS revenue
        FROM sale_items si JOIN sales s ON si.sale_id = s.id
        WHERE s.created_at >= ?
        GROUP BY si.product_id ORDER BY revenue DESC LIMIT 10
    """, (start,)).fetchall()

    by_staff = conn.execute("""
        SELECT u.full_name, COUNT(*) AS bills, SUM(s.total) AS revenue
        FROM sales s JOIN users u ON s.user_id = u.id
        WHERE s.created_at >= ?
        GROUP BY s.user_id ORDER BY revenue DESC
    """, (start,)).fetchall()

    conn.close()
    return render_template("dashboard.html",
                           period=period, label=label,
                           totals=totals, daily=daily,
                           top_products=top_products, by_staff=by_staff)


# =============== จัดการผู้ใช้ (Admin) ===============
@app.route("/users")
@login_required
def users():
    if not current_user.is_admin:
        flash("ไม่มีสิทธิ์เข้าถึง", "danger")
        return redirect(url_for("pos"))
    conn = get_db()
    rows = conn.execute("SELECT id, username, full_name, role, active, created_at FROM users").fetchall()
    conn.close()
    return render_template("users.html", users=rows)


@app.route("/users/save", methods=["POST"])
@login_required
def user_save():
    if not current_user.is_admin:
        return jsonify({"ok": False, "message": "ไม่มีสิทธิ์"}), 403
    d = request.form
    username = d.get("username", "").strip()
    password = d.get("password", "").strip()
    full_name = d.get("full_name", "").strip()
    role = d.get("role", "staff")
    if role not in ("admin", "staff"):
        role = "staff"
    if not username or not password or not full_name:
        flash("กรุณากรอกข้อมูลให้ครบ", "danger")
        return redirect(url_for("users"))
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO users (username, password_hash, full_name, role) VALUES (?,?,?,?)",
            (username, generate_password_hash(password), full_name, role),
        )
        conn.commit()
        flash("เพิ่มผู้ใช้แล้ว", "success")
    except Exception as e:
        flash(f"ผิดพลาด: {e}", "danger")
    finally:
        conn.close()
    return redirect(url_for("users"))


@app.route("/users/toggle/<int:uid>", methods=["POST"])
@login_required
def user_toggle(uid):
    if not current_user.is_admin:
        return jsonify({"ok": False, "message": "ไม่มีสิทธิ์"}), 403
    if uid == current_user.id:
        flash("ไม่สามารถปิดการใช้งานตัวเองได้", "danger")
        return redirect(url_for("users"))
    conn = get_db()
    conn.execute("UPDATE users SET active = 1 - active WHERE id=?", (uid,))
    conn.commit()
    conn.close()
    flash("อัปเดตสถานะแล้ว", "success")
    return redirect(url_for("users"))


# =============== บาร์โค้ดจากรูปภาพ (PC Webcam) ===============
@app.route("/api/scan_image", methods=["POST"])
@login_required
def api_scan_image():
    """รับรูปจากเบราว์เซอร์ (webcam) แล้วถอดบาร์โค้ดด้วย pyzbar"""
    try:
        from PIL import Image
        from pyzbar.pyzbar import decode
    except ImportError:
        return jsonify({"ok": False, "message": "pyzbar ไม่ได้ติดตั้ง"}), 500

    if "image" not in request.files:
        return jsonify({"ok": False, "message": "ไม่มีรูป"}), 400
    try:
        img = Image.open(request.files["image"].stream)
        decoded = decode(img)
        codes = [d.data.decode("utf-8") for d in decoded]
        return jsonify({"ok": True, "codes": codes})
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)}), 400


# =============== Run ===============
def _run_desktop():
    """รันเป็นหน้าต่างโปรแกรมบน PC (ไม่เปิดเบราว์เซอร์)"""
    from werkzeug.serving import make_server
    import webview
    server = make_server("0.0.0.0", 5000, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    webview.create_window("POS | ระบบการขายมืออาชีพ - ร้านสะดวกซื้อ",
                          "http://127.0.0.1:5000", width=1440, height=890,
                          min_size=(1024, 640))
    webview.start()


if __name__ == "__main__":
    init_db()
    if getattr(sys, "frozen", False):
        try:
            _run_desktop()
        except Exception:
            # เครื่องไหนเปิดหน้าต่างโปรแกรมไม่ได้ ให้เปิดเบราว์เซอร์แทน
            threading.Timer(1.2, lambda: webbrowser.open("http://localhost:5000")).start()
            app.run(host="0.0.0.0", port=5000, debug=False)
    else:
        # host='0.0.0.0' เพื่อให้เครื่องอื่นใน LAN เข้าถึงได้
        app.run(host="0.0.0.0", port=5000, debug=False)
