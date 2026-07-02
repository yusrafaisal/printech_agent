"""
Shared configuration — all environment variables and constants.
Single source of truth for the entire application.
config.py
"""

import os
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

# ── Azure OpenAI (GPT-4o) ──
AZURE_ENDPOINT     = os.getenv("AZURE_ENDPOINT")
AZURE_API_KEY      = os.getenv("AZURE_API_KEY")
AZURE_API_VERSION  = os.getenv("AZURE_API_VERSION")
AZURE_DEPLOYMENT   = os.getenv("AZURE_DEPLOYMENT")
AZURE_DEPLOYMENT_MINI = os.getenv("AZURE_DEPLOYMENT_MINI", "gpt-4o-mini")

# ── Azure Whisper ──
WHISPER_ENDPOINT   = os.getenv("WHISPER_ENDPOINT")
WHISPER_API_KEY    = os.getenv("WHISPER_API_KEY")
WHISPER_DEPLOYMENT = os.getenv("WHISPER_DEPLOYMENT", "whisper")

# ── PostgreSQL ──
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_HOST     = os.getenv("DB_HOST", "localhost")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "printtech")

DB_URI = f"postgresql+psycopg2://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

# ── JWT ──
SECRET_KEY = os.getenv("SECRET_KEY", "fallback-secret-key")

# ── App Limits ──
MAX_CONVERSATIONS = 50
MAX_MESSAGES_PER_CONVERSATION = 50  # user messages only

# ── Logging ──
DEBUG_LOGS = os.getenv("DEBUG_LOGS", "").strip().lower() in ("1", "true", "yes", "on")

# ── CORS Origins ──
CORS_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:3001",
    "http://192.168.40.31:3000",
    "http://192.168.40.31",
    "https://192.168.40.31",
    "https://chat.printechpackages.com",
]

# ── Email (SMTP) ──
EMAIL_ADDRESS   = os.getenv("EMAIL_ADDRESS", "")
EMAIL_PASSWORD  = os.getenv("EMAIL_PASSWORD", "")
EMAIL_SMTP_HOST = os.getenv("EMAIL_SMTP_HOST", "smtp.gmail.com")
EMAIL_SMTP_PORT = int(os.getenv("EMAIL_SMTP_PORT", "587"))

# ── Base directory (for timestamp files etc.) ──
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ── ERP Network Drive ──
ERP_REPORTS_BASE_PATH = os.getenv("ERP_REPORTS_BASE_PATH", r"\\192.168.40.9\ERP  Reports")
ERP_USER     = os.getenv("ERP_USER", "Administrator")
ERP_PASSWORD = os.getenv("ERP_PASSWORD", "")

# ── Generated PDFs directory ──
GENERATED_PDFS_DIR = os.path.join(BASE_DIR, "generated_pdfs")

# ── Public base URL (override so download links use the correct VM address) ──
# Set this in .env as BASE_URL=http://192.168.40.31:8000 (no trailing slash)
BASE_URL = os.getenv("BASE_URL", "")

# ── Azure OpenAI Token Pricing (USD per 1K tokens) ──
# Update these to match your Azure pricing tier
GPT4O_INPUT_RATE_PER_1K  = 0.0025   # $2.50 per 1M = $0.0025 per 1K
GPT4O_OUTPUT_RATE_PER_1K = 0.010    # $10.00 per 1M = $0.010 per 1K
GPT4O_MINI_INPUT_RATE_PER_1K  = 0.000165
GPT4O_MINI_OUTPUT_RATE_PER_1K = 0.000660

# Whisper pricing (USD per minute of audio)
WHISPER_RATE_PER_MINUTE = 0.006  # $0.006/min