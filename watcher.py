"""
PrintTech Report Watcher — Network Drive Event-Based Watcher
=============================================================
Watches BOTH receivable and payable files for changes and auto-loads into PostgreSQL.
Only triggers when the ERP actually modifies a file — no fixed interval polling.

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
from tools.pdf import cleanup_pdf_folder
from watchdog.observers.polling import PollingObserver
from watchdog.events import FileSystemEventHandler
import subprocess

# Mount network drive
subprocess.run(
    ['net', 'use', r'\\192.168.40.9\ERP  Reports', 'pTp)(87^%43', '/user:Administrator', '/persistent:no'],
    capture_output=True
)

# ── Config ───────────────────────────────────────────
WATCH_FOLDER    = r"\\192.168.40.9\ERP  Reports"
RECEIVABLE_FILE = "fgl_agingreceivable.xls"
PAYABLE_FILE    = "fgl_agingpayable.xls"
BACKUP_FOLDER   = r"C:\printech-reports\processed"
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
            print(f"\n[{now}] Change detected: RECEIVABLES")
            _do_load(event.src_path, load_receivables_report, RECEIVABLE_FILE, "RECEIVABLES")

        elif filename == PAYABLE_FILE.lower():
            print(f"\n[{now}] Change detected: PAYABLES")
            _do_load(event.src_path, load_payables_report, PAYABLE_FILE, "PAYABLES")


if __name__ == "__main__":
    print("=" * 50)
    print("  PrintTech Network Report Watcher")
    print("=" * 50)
    print(f"\nWatching folder: {WATCH_FOLDER}")
    print(f"Waiting for changes to:")
    print(f"  - {RECEIVABLE_FILE}")
    print(f"  - {PAYABLE_FILE}")
    print(f"Backups saved to: {BACKUP_FOLDER}")
    print("\nMake sure VPN is connected before starting.")
    print("Press Ctrl+C to stop.\n")

    event_handler = ReportChangeHandler()

    # PollingObserver works better for network drives
    observer = PollingObserver(timeout=30)
    observer.schedule(event_handler, WATCH_FOLDER, recursive=False)
    observer.start()

    print("Watcher active. Listening for file changes...\n")

    cleanup_interval_s = 24 * 60 * 60
    last_cleanup_at = time.monotonic()
    cleanup_pdf_folder()

    try:
        while True:
            now = time.monotonic()
            if now - last_cleanup_at >= cleanup_interval_s:
                cleanup_pdf_folder()
                last_cleanup_at = now
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping watcher...")
        observer.stop()

    observer.join()
    print("Watcher stopped.")