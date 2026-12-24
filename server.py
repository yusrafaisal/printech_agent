import asyncio

import sys, io
try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
except AttributeError:
    pass

import logging
from logging.handlers import RotatingFileHandler

handler = RotatingFileHandler(
    r"C:\Users\Administrator\Desktop\printech_agent\logs\printtech.log",
    maxBytes=5 * 1024 * 1024,
    backupCount=2
)
handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
logging.getLogger().addHandler(handler)
logging.getLogger().setLevel(logging.INFO)

# import asyncio

# import sys, io
# try:
#     sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
#     sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
# except AttributeError:
#     pass

# import os
# import logging
# from logging.handlers import RotatingFileHandler

# LOG_PATH = os.path.join(os.path.dirname(__file__), "logs", "printtech.log")
# os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)

# handler = RotatingFileHandler(LOG_PATH, maxBytes=5 * 1024 * 1024, backupCount=2)
# handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
# logging.getLogger().addHandler(handler)
# logging.getLogger().setLevel(logging.INFO)

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from config import CORS_ORIGINS
from auth import create_users_table
from database import create_chat_tables, create_api_usage_table
from routes.auth_routes import router as auth_router
from routes.chat_routes import router as chat_router
from routes.document_routes import router as document_router
from routes.transcribe_routes import router as transcribe_router
from jobs.weekly_receivables import send_weekly_receivables_emails
from jobs.weekly_stock_p3 import send_weekly_stock_p3_email
from jobs.weekly_stock_p1_qc_reject import send_weekly_stock_p1_qc_reject_email
from jobs.unapproved_po_alerts import send_unapproved_po_alerts
from jobs.customer_aging_email import send_customer_aging_emails
from jobs.unapproved_tech_po_alerts import send_unapproved_tech_po_alerts
from jobs.gate_pass_alerts import run_gate_pass_check

scheduler = AsyncIOScheduler()

@asynccontextmanager
async def lifespan(app):
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(max_workers=20))
    create_users_table()
    create_chat_tables()
    create_api_usage_table()
    scheduler.add_job(
        send_weekly_receivables_emails,
        trigger=CronTrigger(day_of_week="mon,thu", hour=6, minute=30, timezone="UTC"),
        id="weekly_receivables",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        send_weekly_stock_p3_email,
        trigger=CronTrigger(day_of_week="tue,fri", hour=6, minute=30, timezone="UTC"),  # tuesday and friday 10AM PKT — change as needed
        id="weekly_stock_p3",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        send_weekly_stock_p1_qc_reject_email,
        trigger=CronTrigger(day_of_week="mon,wed,fri", hour=11, minute=0, timezone="UTC"),  # Mon/Wed/Fri 4:00 PM PKT
        # trigger=DateTrigger(run_date="2026-09-22 15:33:00", timezone="UTC"),  # 6:15 PM PKT today
        id="weekly_stock_p1_qc_reject",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        send_customer_aging_emails,
        trigger=CronTrigger(day_of_week="mon,tue,wed,thu,fri", hour=5, minute=0, timezone="UTC"),  # Mon/Thu 9:00 AM PKT
        # trigger=DateTrigger(run_date="2026-12-08 12:05:00", timezone="UTC"),  # ~3:55 PM PKT
        id="customer_aging_email",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    # scheduler.add_job(
    #     send_unapproved_po_alerts,
    #     # trigger=CronTrigger(day_of_week="mon,wed", hour=10, minute=0, timezone="UTC"),  # Mon/Wed 3:00 PM PKT
    #     trigger=DateTrigger(run_date="2026-12-03 12:30:00", timezone="UTC"),  # ~3:55 PM PKT
    #     id="unapproved_po_alerts",
    #     replace_existing=True,
    #     misfire_grace_time=3600,
    # )
    scheduler.add_job(
        send_unapproved_tech_po_alerts,
        trigger=CronTrigger(hour=8, minute=0, timezone="UTC"), 
        id="unapproved_tech_po_alerts",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        run_gate_pass_check,
        trigger=CronTrigger(hour=10, minute=0, timezone="UTC"),  # 3:00 PM PKT
        id="gate_pass_alerts",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.start()
    print("[SERVER] Started")
    yield
    scheduler.shutdown()

app = FastAPI(title="PrintTech Agent", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])

app.include_router(auth_router)
app.include_router(chat_router)
app.include_router(document_router)
app.include_router(transcribe_router)

@app.get("/health")
def health():
    return {"status": "ok"}