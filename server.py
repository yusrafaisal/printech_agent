import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config import CORS_ORIGINS
from auth import create_users_table
from database import create_chat_tables
from routes.auth_routes import router as auth_router
from routes.chat_routes import router as chat_router
from routes.document_routes import router as document_router
from routes.transcribe_routes import router as transcribe_router
from database import create_chat_tables, create_api_usage_table

scheduler = AsyncIOScheduler()

@asynccontextmanager
async def lifespan(app):
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(max_workers=20))
    create_users_table()
    create_chat_tables()
    create_api_usage_table()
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