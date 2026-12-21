# Convenience POS

ระบบ POS ร้านสะดวกซื้อ (Python + Flask + SQLite) พร้อมหน้าขาย สินค้าไทย 571 รายการ
ชำระเงิน เงินสด / โอนเงิน QR / พร้อมเพย์, รูปชำระเงินของร้านวางในโฟลเดอร์ `app/qr_codes/`
(ชื่อไฟล์ `cash`, `qr_payment`, `promptpay` นามสกุล .png/.jpg)

## รันจากซอร์สโค้ด

```powershell
cd app
py -3 -m pip install -r requirements.txt
py -3 app.py
```

เปิด http://localhost:5000 — เข้าระบบครั้งแรก: `admin / admin123`
(เปลี่ยนรหัสหลังเข้าใช้จริง และแก้ `secret_key` ใน `app.py`)

ฐานข้อมูล `pos.db` จะถูกสร้างอัตโนมัติครั้งแรกที่รัน (ไม่อยู่ใน repo)

## สร้างไฟล์ติดตั้ง Windows (.exe)

แพ็กด้วย PyInstaller แบบ windowed แล้วใช้ `installer/installer.py` เป็นตัวติดตั้ง
(คัดลอกโปรแกรมลง `%LOCALAPPDATA%\Programs\ConveniencePOS`, ไม่ทับ `pos.db` เดิม
และไม่ทับรูปใน `qr_codes` ของร้าน) — ดูรายละเอียดในแชท/เอกสารประกอบการสร้างครั้งแรก

## หมายเหตุ

- ราคาสินค้าไทยใน `th_products.py` เป็นราคาเริ่มต้นประมาณ ต้องแก้ให้ตรงป้ายจริงของร้าน
- ไฟล์ `pos.db` และรูป QR ของร้านไม่ถูกเก็บใน repo (ดู `.gitignore`)
