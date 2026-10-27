"""
PrintTech Agent — Authentication
"""
from datetime import datetime, timedelta
from typing import Optional
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import create_engine, text
from dotenv import load_dotenv
import os

load_dotenv()

SECRET_KEY = os.getenv("SECRET_KEY", "printtech-agent-change-in-production")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24

DB_URL = f"postgresql+psycopg2://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT')}/{os.getenv('DB_NAME')}"

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=12)
bearer_scheme = HTTPBearer()

VALID_AGENTS = ["receivable", "payable", "sales_tax", "stock_p1", "stock_p3", "sale_order_p1", "sale_order_p3", "material_availability", "material_availability_pt3"]


def get_engine():
    return create_engine(DB_URL)

def create_users_table():
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                employee_id VARCHAR(50) UNIQUE NOT NULL,
                first_name VARCHAR(100) NOT NULL,
                last_name VARCHAR(100) NOT NULL,
                password_hash VARCHAR(255) NOT NULL,
                access_scope VARCHAR(100) DEFAULT 'receivable,payable,sales_tax,stock_p1,stock_p3,sale_order_p1,sale_order_p3,material_availability,material_availability_pt3',
                created_at TIMESTAMP DEFAULT NOW(),
                last_login TIMESTAMP,
                total_input_tokens BIGINT DEFAULT 0,
                total_output_tokens BIGINT DEFAULT 0,
                total_cost_usd NUMERIC(10,6) DEFAULT 0
            )
        """))
        conn.execute(text("""
            UPDATE users SET access_scope = 'receivable,payable,sales_tax,stock_p1,stock_p3,sale_order_p1,sale_order_p3,material_availability,material_availability_pt3'
            WHERE access_scope = 'both'
        """))
        # Migrate existing users table if columns don't exist yet
        for col, coltype in [
            ("total_input_tokens", "BIGINT DEFAULT 0"),
            ("total_output_tokens", "BIGINT DEFAULT 0"),
            ("total_cost_usd", "NUMERIC(10,6) DEFAULT 0"),
        ]:
            try:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {col} {coltype}"))
                conn.commit()
            except Exception:
                conn.rollback()
        conn.commit()
    print("Users table ready")

def hash_password(password: str) -> str:
    return pwd_context.hash(password[:72])


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain[:72], hashed)


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        return None


def get_user_by_employee_id(employee_id: str) -> Optional[dict]:
    engine = get_engine()
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT * FROM users WHERE employee_id = :eid"),
            {"eid": employee_id}
        ).fetchone()
        return dict(result._mapping) if result else None


def create_user(employee_id: str, first_name: str, last_name: str,
                password: str, access_scope: str) -> dict:
    engine = get_engine()
    password_hash = hash_password(password)
    with engine.connect() as conn:
        result = conn.execute(
            text("""
                INSERT INTO users (employee_id, first_name, last_name, password_hash, access_scope)
                VALUES (:eid, :fn, :ln, :ph, :scope)
                RETURNING id, employee_id, first_name, last_name, access_scope, created_at
            """),
            {"eid": employee_id, "fn": first_name, "ln": last_name,
             "ph": password_hash, "scope": access_scope}
        ).fetchone()
        conn.commit()
        return dict(result._mapping)


def update_last_login(employee_id: str):
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(
            text("UPDATE users SET last_login = NOW() WHERE employee_id = :eid"),
            {"eid": employee_id}
        )
        conn.commit()


def parse_access_scope(scope_str: str) -> list[str]:
    """Convert 'receivable,payable,sales_tax' to ['receivable', 'payable', 'sales_tax']"""
    return [s.strip() for s in scope_str.split(",") if s.strip() in VALID_AGENTS]


async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme)) -> dict:
    token = credentials.credentials
    payload = decode_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return payload


def verify_admin(employee_id: str, password: str) -> bool:
    admin_id = os.getenv("ADMIN_EMPLOYEE_ID", "administrator")
    admin_pw = os.getenv("ADMIN_PASSWORD", "")
    return employee_id == admin_id and password == admin_pw


def create_admin_token() -> str:
    payload = {
        "sub": "administrator",
        "role": "admin",
        "exp": datetime.utcnow() + timedelta(hours=8)
    }
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")


def verify_admin_token(token: str) -> bool:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        return payload.get("role") == "admin"
    except:
        return False