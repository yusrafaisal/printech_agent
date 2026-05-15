"""
Database setup — engine, table creation, shared DB helpers.
"""
from sqlalchemy import create_engine, text
from config import DB_URI

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(DB_URI)
    return _engine


def create_chat_tables():
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS conversations (
                id VARCHAR(36) PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL DEFAULT 'New Conversation',
                created_at TIMESTAMP DEFAULT NOW(),
                updated_at TIMESTAMP DEFAULT NOW()
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS messages (
                id SERIAL PRIMARY KEY,
                conversation_id VARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                role VARCHAR(20) NOT NULL,
                content TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT NOW()
            )
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_conv_user_id ON conversations(user_id);"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_msg_conv_id ON messages(conversation_id);"))
        conn.commit()
    print("Chat tables ready")


def get_user_agents(user_id: int) -> list[str]:
    """Return list of agents the user has access to."""
    engine = get_engine()
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT access_scope FROM users WHERE id = :uid"),
            {"uid": user_id}
        ).fetchone()
        if result and result[0]:
            return [s.strip() for s in result[0].split(",")]
    return ["receivable", "payable", "sales_tax"]