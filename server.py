import asyncio
asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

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

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from config import CORS_ORIGINS
from auth import create_users_table
from database import create_chat_tables, create_api_usage_table
from routes.auth_routes import router as auth_router
from routes.chat_routes import router as chat_router
from routes.document_routes import router as document_router
from routes.transcribe_routes import router as transcribe_router
from jobs.weekly_receivables import send_weekly_receivables_emails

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
        trigger=CronTrigger(day_of_week="mon,tue,thu", hour=5, minute=30, timezone="UTC"),
        id="weekly_receivables",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.start()
    print("[SERVER] Started")
    yield
    scheduler.shutdown()

app = FastAPI(title="PrintTech Financial Agent", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])

app.include_router(auth_router)
app.include_router(chat_router)
app.include_router(document_router)
app.include_router(transcribe_router)

@app.get("/health")
def health():
    return {"status": "ok"}