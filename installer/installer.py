# ตัวติดตั้ง ConveniencePOS - คัดลอกโปรแกรมลงเครื่อง + สร้างไอคอน + ถนอม pos.db เดิม
import os, sys, shutil, subprocess

APP_NAME = "ConveniencePOS"
DEST = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", APP_NAME)


def resource_dir():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def payload_dir():
    if getattr(sys, "frozen", False):
        return os.path.join(getattr(sys, "_MEIPASS", ""), "payload")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "installer_payload")


def create_shortcut(link_path, target, workdir):
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{link_path}'); "
        f"$s.TargetPath = '{target}'; $s.WorkingDirectory = '{workdir}'; "
        "$s.WindowStyle = 1; $s.Description = 'Convenience POS'; $s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=60)


def main():
    src_dir = payload_dir()
    src_exe = os.path.join(src_dir, "ConveniencePOS.exe")
    src_db = os.path.join(src_dir, "pos.db")
    os.makedirs(DEST, exist_ok=True)

    dst_exe = os.path.join(DEST, "ConveniencePOS.exe")
    shutil.copy2(src_exe, dst_exe)

    dst_db = os.path.join(DEST, "pos.db")
    db_kept = os.path.exists(dst_db)
    if not db_kept:
        shutil.copy2(src_db, dst_db)

    # โฟลเดอร์รูป QR ของร้าน: สร้างให้ + คัดลอกไฟล์เริ่มต้นเฉพาะที่ยังไม่มี (ไม่ทับรูปเดิมของเจ้าของร้าน)
    src_qr = os.path.join(src_dir, "qr_codes")
    dst_qr = os.path.join(DEST, "qr_codes")
    os.makedirs(dst_qr, exist_ok=True)
    if os.path.isdir(src_qr):
        for name in os.listdir(src_qr):
            s = os.path.join(src_qr, name)
            t = os.path.join(dst_qr, name)
            if os.path.isfile(s) and not os.path.exists(t):
                shutil.copy2(s, t)

    desktop = os.path.join(os.path.expanduser("~"), "Desktop", "ConveniencePOS.lnk")
    create_shortcut(desktop, dst_exe, DEST)
    start_menu = os.path.join(
        os.environ.get("APPDATA", os.path.expanduser("~")),
        "Microsoft", "Windows", "Start Menu", "Programs", "ConveniencePOS.lnk")
    create_shortcut(start_menu, dst_exe, DEST)

    if os.environ.get("POS_INSTALLER_NO_PROMPT"):
        open_now = os.environ.get("POS_INSTALLER_NO_PROMPT") != "0"
        if open_now:
            subprocess.Popen([dst_exe], cwd=DEST)
        return

    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk(); root.withdraw()
        msg = ("ติดตั้งโปรแกรมขายหน้าร้านเรียบร้อยแล้ว\n\n"
               f"โฟลเดอร์ติดตั้ง: {DEST}\n"
               + ("ฐานข้อมูลเดิมของคุณถูกเก็บไว้ ไม่ถูกทับ\n" if db_kept else "ติดตั้งฐานข้อมูลสินค้า 571 รายการแล้ว\n")
               + "\nต้องการเปิดโปรแกรมตอนนี้ไหม?")
        open_now = messagebox.askyesno("ติดตั้งสำเร็จ", msg)
        root.destroy()
    except Exception:
        open_now = True

    if open_now:
        subprocess.Popen([dst_exe], cwd=DEST)


if __name__ == "__main__":
    main()
