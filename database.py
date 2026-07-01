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


def create_api_usage_table():
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS api_usage (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                conversation_id VARCHAR(36),
                agent VARCHAR(50),
                model VARCHAR(100),
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                cost_usd NUMERIC(10,6) DEFAULT 0,
                created_at TIMESTAMP DEFAULT NOW()
            )
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_api_usage_user_id ON api_usage(user_id);"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_api_usage_created_at ON api_usage(created_at);"))
        conn.commit()
    print("API usage table ready")


def record_api_usage(
    user_id: int,
    conversation_id: str | None,
    agent: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
):
    """Insert one api_usage row and increment the users running total — in one transaction."""
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            INSERT INTO api_usage (user_id, conversation_id, agent, model, input_tokens, output_tokens, cost_usd)
            VALUES (:uid, :cid, :agent, :model, :input_tokens, :output_tokens, :cost_usd)
        """), {
            "uid": user_id,
            "cid": conversation_id,
            "agent": agent,
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
        })
        conn.execute(text("""
            UPDATE users
            SET total_input_tokens  = total_input_tokens  + :input_tokens,
                total_output_tokens = total_output_tokens + :output_tokens,
                total_cost_usd      = total_cost_usd      + :cost_usd
            WHERE id = :uid
        """), {
            "uid": user_id,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
        })
        conn.commit()