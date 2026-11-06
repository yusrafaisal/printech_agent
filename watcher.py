"""
PrintTech Report Watcher — Network Drive Event-Based Watcher
=============================================================
Watches BOTH receivable and payable files for changes and auto-loads into PostgreSQL.
Combines watchdog events + 5-minute polling fallback for reliability on SMB shares.

Usage:
    pip install watchdog
    python watcher.py
"""

import time
import os
import shutil
from datetime import datetime
from load_receivables_to_postgres import load_receivables_report
from load_payables_to_postgres import load_payables_report
from load_stock_p1_to_postgres import load_stock_p1_report
from load_stock_p3_to_postgres import load_stock_p3_report
from load_sale_orders_p1_to_postgres import load_sale_orders_p1_report
from load_sale_orders_p3_to_postgres import load_sale_orders_p3_report
from load_item_list_to_postgres import load_item_list
from load_product_list_to_postgres import load_product_list
from load_product_bom_to_postgres import load_product_bom
from load_product_bom_pt3_to_postgres import load_product_bom_pt3
from jobs.daily_complaints import send_new_complaints_email
from tools.pdf import cleanup_pdf_folder
from watchdog.observers.polling import PollingObserver
from watchdog.events import FileSystemEventHandler
import subprocess

# Mount network drive
result = subprocess.run(
    ['net', 'use', r'\\192.168.40.9\ERP  Reports', 'pTp)(87^%43', '/user:Administrator', '/persistent:no'],
    capture_output=True, text=True
)
print(f"[NET USE] returncode: {result.returncode}")
print(f"[NET USE] stdout: {result.stdout.strip()}")
print(f"[NET USE] stderr: {result.stderr.strip()}")

# ── Config ───────────────────────────────────────────
WATCH_FOLDER    = r"\\192.168.40.9\ERP  Reports"
RECEIVABLE_FILE = "fgl_agingreceivable.xls"
PAYABLE_FILE    = "fgl_agingpayable.xls"
STOCK_P1_FILE   = "fin_itemtrialbalance_52.xls"
STOCK_P3_FILE   = "fin_itemtrialbalance_pt3.xls"
SALE_ORDER_P1_FILE = "fin_saleorderlog.xls"
SALE_ORDER_P3_FILE = "fin_saleorderlog_pt3.xls"
COMPLAINTS_FILE = "fgl_customercomplaintlist.xls"
ITEM_LIST_FILE    = "item_list.xlsx"
PRODUCT_LIST_FILE = "product_list.xlsx"
PRODUCT_BOM_FILE      = "fin_item_list_1_cw.xls"
PRODUCT_BOM_PT3_FILE  = "fin_item_list_3_cw.xlsx"
BACKUP_FOLDER   = r"C:\printech-reports\processed"
POLL_INTERVAL_S = 5 * 60  # 5 minutes
# ─────────────────────────────────────────────────────

os.makedirs(BACKUP_FOLDER, exist_ok=True)


def _do_load(source_file, load_function, backup_prefix, file_label):
    try:
        ts_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = os.path.join(BACKUP_FOLDER, f"{ts_str}_{backup_prefix}")
        shutil.copy2(source_file, backup_path)
        print(f"  [{file_label}] Backup saved: {backup_path}")

        timestamp = load_function(source_file)
        print(f"  [{file_label}] Database updated successfully at {timestamp}")

    except Exception as e:
        print(f"  [{file_label}] Load failed: {e}")


class ReportChangeHandler(FileSystemEventHandler):
    def on_modified(self, event):
        self._handle(event)

    def on_created(self, event):
        self._handle(event)

    def _handle(self, event):
        if event.is_directory:
            return

        filename = os.path.basename(event.src_path).lower()
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        if filename == RECEIVABLE_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: RECEIVABLES")
            _do_load(event.src_path, load_receivables_report, RECEIVABLE_FILE, "RECEIVABLES")

        elif filename == PAYABLE_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: PAYABLES")
            _do_load(event.src_path, load_payables_report, PAYABLE_FILE, "PAYABLES")

        elif filename == STOCK_P1_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: STOCK P1")
            _do_load(event.src_path, load_stock_p1_report, STOCK_P1_FILE, "STOCK P1")
        
        elif filename == STOCK_P3_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: STOCK P3")
            _do_load(event.src_path, load_stock_p3_report, STOCK_P3_FILE, "STOCK P3")
        elif filename == SALE_ORDER_P1_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: SALE ORDERS P1")
            _do_load(event.src_path, load_sale_orders_p1_report, SALE_ORDER_P1_FILE, "SALE ORDERS P1")
        elif filename == SALE_ORDER_P3_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: SALE ORDERS P3")
            _do_load(event.src_path, load_sale_orders_p3_report, SALE_ORDER_P3_FILE, "SALE ORDERS P3")
        elif filename == COMPLAINTS_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: COMPLAINTS")
            try:
                send_new_complaints_email(event.src_path)
            except Exception as e:
                print(f"  [COMPLAINTS] Failed: {e}")
        elif filename == ITEM_LIST_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: ITEM LIST")
            _do_load(event.src_path, load_item_list, ITEM_LIST_FILE, "ITEM LIST")
        elif filename == PRODUCT_LIST_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: PRODUCT LIST")
            _do_load(event.src_path, load_product_list, PRODUCT_LIST_FILE, "PRODUCT LIST")
        elif filename == PRODUCT_BOM_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: PRODUCT BOM")
            _do_load(event.src_path, load_product_bom, PRODUCT_BOM_FILE, "PRODUCT BOM")
        elif filename == PRODUCT_BOM_PT3_FILE.lower():
            print(f"\n[{now}] Watchdog detected change: PRODUCT BOM PT-3")
            _do_load(event.src_path, load_product_bom_pt3, PRODUCT_BOM_PT3_FILE, "PRODUCT BOM PT-3")


if __name__ == "__main__":
    print("=" * 50)
    print("  PrintTech Network Report Watcher")
    print("=" * 50)
    print(f"\nWatching folder: {WATCH_FOLDER}")
    print(f"Waiting for changes to:")
    print(f"  - {RECEIVABLE_FILE}")
    print(f"  - {PAYABLE_FILE}")
    print(f"  - {STOCK_P1_FILE}")
    print(f"  - {STOCK_P3_FILE}")
    print(f"  - {SALE_ORDER_P1_FILE}")
    print(f"  - {SALE_ORDER_P3_FILE}")
    print(f"  - {COMPLAINTS_FILE}")
    print(f"  - {PRODUCT_BOM_PT3_FILE}")
    print(f"Backups saved to: {BACKUP_FOLDER}")
    print(f"Poll interval: every {POLL_INTERVAL_S // 60} minutes")
    print("\nPress Ctrl+C to stop.\n")

    event_handler = ReportChangeHandler()
    observer = PollingObserver(timeout=30)
    observer.schedule(event_handler, WATCH_FOLDER, recursive=False)
    observer.start()
    print("Watcher active. Listening for file changes...\n")

    # Polling fallback state
    last_poll_at    = time.monotonic() - POLL_INTERVAL_S  # fire immediately on first loop
    last_recv_mtime = 0
    last_pay_mtime  = 0
    last_stock_p1_mtime = 0
    last_stock_p3_mtime = 0
    last_sale_order_p1_mtime = 0
    last_complaints_mtime = 0
    last_sale_order_p3_mtime = 0
    last_item_list_mtime    = 0
    last_product_list_mtime = 0
    last_product_bom_mtime      = 0
    last_product_bom_pt3_mtime  = 0
    cleanup_interval_s = 24 * 60 * 60
    last_cleanup_at    = time.monotonic()
    cleanup_pdf_folder()

    try:
        while True:
            now_m = time.monotonic()

            # ── 5-minute polling fallback ──
            if now_m - last_poll_at >= POLL_INTERVAL_S:
                last_poll_at = now_m
                now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                print(f"[{now_str}] Polling file mtimes...")

                recv_path = os.path.join(WATCH_FOLDER, RECEIVABLE_FILE)
                try:
                    mtime = os.path.getmtime(recv_path)
                    if mtime != last_recv_mtime:
                        last_recv_mtime = mtime
                        print(f"[POLL] Change detected: RECEIVABLES")
                        _do_load(recv_path, load_receivables_report, RECEIVABLE_FILE, "RECEIVABLES")
                    else:
                        print(f"[POLL] RECEIVABLES unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking RECEIVABLES: {e}")

                pay_path = os.path.join(WATCH_FOLDER, PAYABLE_FILE)
                try:
                    mtime = os.path.getmtime(pay_path)
                    if mtime != last_pay_mtime:
                        last_pay_mtime = mtime
                        print(f"[POLL] Change detected: PAYABLES")
                        _do_load(pay_path, load_payables_report, PAYABLE_FILE, "PAYABLES")
                    else:
                        print(f"[POLL] PAYABLES unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking PAYABLES: {e}")

                stock_p1_path = os.path.join(WATCH_FOLDER, STOCK_P1_FILE)
                try:
                    mtime = os.path.getmtime(stock_p1_path)
                    if mtime != last_stock_p1_mtime:
                        last_stock_p1_mtime = mtime
                        print(f"[POLL] Change detected: STOCK P1")
                        _do_load(stock_p1_path, load_stock_p1_report, STOCK_P1_FILE, "STOCK P1")
                    else:
                        print(f"[POLL] STOCK P1 unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking STOCK P1: {e}")
                stock_p3_path = os.path.join(WATCH_FOLDER, STOCK_P3_FILE)
                try:
                    mtime = os.path.getmtime(stock_p3_path)
                    if mtime != last_stock_p3_mtime:
                        last_stock_p3_mtime = mtime
                        print(f"[POLL] Change detected: STOCK P3")
                        _do_load(stock_p3_path, load_stock_p3_report, STOCK_P3_FILE, "STOCK P3")
                    else:
                        print(f"[POLL] STOCK P3 unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking STOCK P3: {e}")
                sale_order_p1_path = os.path.join(WATCH_FOLDER, SALE_ORDER_P1_FILE)
                try:
                    mtime = os.path.getmtime(sale_order_p1_path)
                    if mtime != last_sale_order_p1_mtime:
                        last_sale_order_p1_mtime = mtime
                        print(f"[POLL] Change detected: SALE ORDERS P1")
                        _do_load(sale_order_p1_path, load_sale_orders_p1_report, SALE_ORDER_P1_FILE, "SALE ORDERS P1")
                    else:
                        print(f"[POLL] SALE ORDERS P1 unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking SALE ORDERS P1: {e}")
                sale_order_p3_path = os.path.join(WATCH_FOLDER, SALE_ORDER_P3_FILE)
                try:
                    mtime = os.path.getmtime(sale_order_p3_path)
                    if mtime != last_sale_order_p3_mtime:
                        last_sale_order_p3_mtime = mtime
                        print(f"[POLL] Change detected: SALE ORDERS P3")
                        _do_load(sale_order_p3_path, load_sale_orders_p3_report, SALE_ORDER_P3_FILE, "SALE ORDERS P3")
                    else:
                        print(f"[POLL] SALE ORDERS P3 unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking SALE ORDERS P3: {e}")
                complaints_path = os.path.join(WATCH_FOLDER, COMPLAINTS_FILE)
                try:
                    mtime = os.path.getmtime(complaints_path)
                    if mtime != last_complaints_mtime:
                        last_complaints_mtime = mtime
                        print(f"[POLL] Change detected: COMPLAINTS")
                        try:
                            send_new_complaints_email(complaints_path)
                        except Exception as e:
                            print(f"[POLL] COMPLAINTS email failed: {e}")
                    else:
                        print(f"[POLL] COMPLAINTS unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking COMPLAINTS: {e}")
                item_list_path = os.path.join(WATCH_FOLDER, ITEM_LIST_FILE)
                try:
                    mtime = os.path.getmtime(item_list_path)
                    if mtime != last_item_list_mtime:
                        last_item_list_mtime = mtime
                        print(f"[POLL] Change detected: ITEM LIST")
                        _do_load(item_list_path, load_item_list, ITEM_LIST_FILE, "ITEM LIST")
                    else:
                        print(f"[POLL] ITEM LIST unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking ITEM LIST: {e}")
                product_list_path = os.path.join(WATCH_FOLDER, PRODUCT_LIST_FILE)
                try:
                    mtime = os.path.getmtime(product_list_path)
                    if mtime != last_product_list_mtime:
                        last_product_list_mtime = mtime
                        print(f"[POLL] Change detected: PRODUCT LIST")
                        _do_load(product_list_path, load_product_list, PRODUCT_LIST_FILE, "PRODUCT LIST")
                    else:
                        print(f"[POLL] PRODUCT LIST unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking PRODUCT LIST: {e}")
                product_bom_path = os.path.join(WATCH_FOLDER, PRODUCT_BOM_FILE)
                try:
                    mtime = os.path.getmtime(product_bom_path)
                    if mtime != last_product_bom_mtime:
                        last_product_bom_mtime = mtime
                        print(f"[POLL] Change detected: PRODUCT BOM")
                        _do_load(product_bom_path, load_product_bom, PRODUCT_BOM_FILE, "PRODUCT BOM")
                    else:
                        print(f"[POLL] PRODUCT BOM unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking PRODUCT BOM: {e}")
                product_bom_pt3_path = os.path.join(WATCH_FOLDER, PRODUCT_BOM_PT3_FILE)
                try:
                    mtime = os.path.getmtime(product_bom_pt3_path)
                    if mtime != last_product_bom_pt3_mtime:
                        last_product_bom_pt3_mtime = mtime
                        print(f"[POLL] Change detected: PRODUCT BOM PT-3")
                        _do_load(product_bom_pt3_path, load_product_bom_pt3, PRODUCT_BOM_PT3_FILE, "PRODUCT BOM PT-3")
                    else:
                        print(f"[POLL] PRODUCT BOM PT-3 unchanged")
                except Exception as e:
                    print(f"[POLL] Error checking PRODUCT BOM PT-3: {e}")

            # ── Daily PDF cleanup ──
            if now_m - last_cleanup_at >= cleanup_interval_s:
                cleanup_pdf_folder()
                last_cleanup_at = now_m

            time.sleep(1)

    except KeyboardInterrupt:
        print("\nStopping watcher...")
        observer.stop()

    observer.join()
    print("Watcher stopped.")