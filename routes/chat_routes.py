"""
routes/chat_routes.py
Chat streaming, conversation management, draft send/cancel.
"""
import json
import uuid
import asyncio
import os
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import text
from langchain_core.messages import AIMessage, HumanMessage

from auth import get_current_user
from database import get_engine
from config import MAX_CONVERSATIONS, MAX_MESSAGES_PER_CONVERSATION
from tools.email import send_email, cancel_email, get_draft, capture_draft_from_llm_output, send_bulk_email, get_bulk_draft, format_bulk_draft_display
from agents.stock_p1_agent import run_agent_stream as run_stock_p1_stream
from agents.stock_p3_agent import run_agent_stream as run_stock_p3_stream
from agents.sale_order_p1_agent import run_agent_stream as run_sale_order_p1_stream
from agents.sale_order_p3_agent import run_agent_stream as run_sale_order_p3_stream
from agents.material_availability_agent import run_agent_stream as run_material_availability_stream
from agents.material_availability_pt3_agent import run_agent_stream as run_material_availability_pt3_stream

from database import get_engine, record_api_usage
from config import GPT4O_INPUT_RATE_PER_1K, GPT4O_OUTPUT_RATE_PER_1K, AZURE_DEPLOYMENT

router = APIRouter(tags=["chat"])

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# In-memory chat history: session_key -> list of {role, content}
_histories: dict = {}


# ── Models ──

class ChatRequest(BaseModel):
    session_id: str
    message: str
    agent_type: str = "receivable"   # receivable | payable | sales_tax | stock_p1 | material_availability_pt3
    selected_tool: str | None = None  # "pdf" | "email" | None


class CreateConversationRequest(BaseModel):
    title: str = "New Conversation"


class RenameConversationRequest(BaseModel):
    title: str


class UpdateDraftRequest(BaseModel):
    to_emails: list[str]
    cc_emails: list[str]
    subject: str
    body: str
    filename: str | None = None


class UpdateBulkDraftRequest(BaseModel):
    customers: list[dict]
    subject: str
    body_template: str


# ── Helpers ──

def _session_key(user_id: int, session_id: str) -> str:
    return f"{user_id}_{session_id}"


def _load_history(session_key: str, engine, session_id: str) -> list:
    """Load last 20 messages from DB into LangChain message list."""
    if session_key in _histories:
        return _histories[session_key]
    with engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT role, content FROM messages
                WHERE conversation_id = :cid
                ORDER BY created_at DESC LIMIT 20
            """),
            {"cid": session_id}
        ).fetchall()
    msgs = []
    for r in reversed(rows):
        if r.role == "user":
            msgs.append(HumanMessage(content=r.content))
        else:
            msgs.append(AIMessage(content=r.content))
    _histories[session_key] = msgs
    return msgs


def _save_messages(engine, session_id: str, user_msg: str, assistant_msg: str):
    with engine.connect() as conn:
        conn.execute(
            text("INSERT INTO messages (conversation_id, role, content) VALUES (:cid, 'user', :c)"),
            {"cid": session_id, "c": user_msg}
        )
        conn.execute(
            text("INSERT INTO messages (conversation_id, role, content) VALUES (:cid, 'assistant', :c)"),
            {"cid": session_id, "c": assistant_msg}
        )
        conn.execute(
            text("""
                UPDATE conversations SET updated_at = NOW(),
                title = CASE WHEN title = 'New Conversation' THEN :title ELSE title END
                WHERE id = :cid
            """),
            {"cid": session_id, "title": user_msg[:50]}
        )
        conn.commit()


async def _stream_text(text: str):
    yield f"data: {json.dumps({'chunk': text})}\n\n"
    yield f"data: {json.dumps({'done': True})}\n\n"


def _get_agent(agent_type: str):
    if agent_type == "receivable":
        from agents.receivable_agent import run_agent_stream
        return run_agent_stream
    elif agent_type == "payable":
        from agents.payable_agent import run_agent_stream
        return run_agent_stream
    elif agent_type == "sales_tax":
        from agents.sales_tax_agent import run_agent_stream
        return run_agent_stream
    elif agent_type == "stock_p1":
        return run_stock_p1_stream
    elif agent_type == "stock_p3":
        return run_stock_p3_stream
    elif agent_type == "sale_order_p1":
        return run_sale_order_p1_stream
    elif agent_type == "sale_order_p3":
        return run_sale_order_p3_stream
    elif agent_type == "material_availability":
        return run_material_availability_stream
    elif agent_type == "material_availability_pt3":
        return run_material_availability_pt3_stream
    return None


def _check_agent_access(agents: list, agent_type: str) -> bool:
    return agent_type in agents


def _read_last_updated(filename: str) -> str:
    path = os.path.join(BASE_DIR, filename)
    try:
        with open(path, "r") as f:
            value = f.read().strip()
            return value or "Unknown"
    except Exception:
        return "Unknown"


# ── Chat stream endpoint ──

@router.post("/chat/stream")
async def chat_stream(req: ChatRequest, current_user: dict = Depends(get_current_user)):
    engine       = get_engine()
    user_id      = current_user["user_id"]
    session_key  = _session_key(user_id, req.session_id)
    agents = current_user.get("agents", ["receivable", "payable", "sales_tax", "stock_p1", "stock_p3", "sale_order_p1", "sale_order_p3", "material_availability", "material_availability_pt3"])

    # Access check
    if not _check_agent_access(agents, req.agent_type):
        return StreamingResponse(
            _stream_text(f"You don't have access to the {req.agent_type} agent."),
            media_type="text/event-stream"
        )

    # Message limit check
    with engine.connect() as conn:
        count = conn.execute(
            text("SELECT COUNT(*) FROM messages WHERE conversation_id = :cid AND role = 'user'"),
            {"cid": req.session_id}
        ).scalar()
    if count >= MAX_MESSAGES_PER_CONVERSATION:
        return StreamingResponse(
            _stream_text(f"Conversation limit reached ({MAX_MESSAGES_PER_CONVERSATION} messages). Please start a new conversation."),
            media_type="text/event-stream"
        )

    history = _load_history(session_key, engine, req.session_id)

    async def generate():
        full_answer = ""

        # Get agent runner
        run_agent = _get_agent(req.agent_type)
        if run_agent is None:
            msg = f"{req.agent_type.replace('_', ' ').title()} agent not yet implemented."
            async for chunk in _stream_text(msg):
                yield chunk
            return

        tool_hint = ""
        if req.selected_tool == "pdf":
            tool_hint = " [INSTRUCTION: User clicked the Generate PDF button. Call generate_pdf tool IMMEDIATELY without asking for confirmation. Do not ask yes/no. Just generate it now.]"
        elif req.selected_tool == "email":
            tool_hint = " [User wants to email the results]"
        elif req.selected_tool == "find":
            tool_hint = " [User wants to find and extract sales tax invoice PDFs]"
        history.append(HumanMessage(content=req.message + tool_hint))

        
        # with this:
        collected_usage = {}
        try:
            async for chunk in run_agent(session_key, history):
                if chunk.startswith("\x00USAGE:"):
                    import json as _json
                    raw = _json.loads(chunk[7:])
                    # accumulate across multiple LLM calls (tool use = multiple calls)
                    collected_usage["input_tokens"] = collected_usage.get("input_tokens", 0) + raw.get("input_tokens", 0)
                    collected_usage["output_tokens"] = collected_usage.get("output_tokens", 0) + raw.get("output_tokens", 0)
                else:
                    full_answer += chunk
                    yield f"data: {json.dumps({'chunk': chunk})}\n\n"
        except Exception as e:
            full_answer = f"An error occurred: {str(e)}"
            yield f"data: {json.dumps({'chunk': full_answer})}\n\n"

        # Track token usage
        try:
            if collected_usage:
                input_tokens  = collected_usage.get("input_tokens", 0)
                output_tokens = collected_usage.get("output_tokens", 0)
                cost = (input_tokens * GPT4O_INPUT_RATE_PER_1K / 1000) + \
                    (output_tokens * GPT4O_OUTPUT_RATE_PER_1K / 1000)
                asyncio.create_task(asyncio.to_thread(
                    record_api_usage,
                    user_id, req.session_id, req.agent_type,
                    AZURE_DEPLOYMENT, input_tokens, output_tokens, cost
                ))
        except Exception as e:
            print(f"[usage tracking] failed: {e}")

        # Capture draft if agent produced one
        capture_draft_from_llm_output(full_answer, session_key)

        if get_draft(session_key):
            draft = get_draft(session_key)
            draft_block = (
                f"\n\n---\n[Email Draft]\n"
                f"To: {', '.join(draft.get('to_emails', []))}\n"
                f"CC: {', '.join(draft.get('cc_emails', []))}\n"
                f"Subject: {draft.get('subject', '')}\n"
                f"Body:\n{draft.get('body', '')}\n"
                f"Attachment: {draft.get('filename') or 'None'}\n---"
            )
            full_answer += draft_block
            yield f"data: {json.dumps({'chunk': draft_block})}\n\n"

        # Capture bulk draft if agent produced one
        if get_bulk_draft(session_key):
            bulk_block = "\n\n" + format_bulk_draft_display(session_key)
            full_answer += bulk_block
            yield f"data: {json.dumps({'chunk': bulk_block})}\n\n"

        yield f"data: {json.dumps({'done': True})}\n\n"

        # Update history
        history.append(AIMessage(content=full_answer))
        _histories[session_key] = history

        # Save to DB
        asyncio.create_task(asyncio.to_thread(
            _save_messages, engine, req.session_id, req.message, full_answer
        ))

    return StreamingResponse(generate(), media_type="text/event-stream")


# ── Draft send/cancel endpoints ──

@router.post("/chat/{session_id}/draft/send")
async def send_draft(session_id: str, current_user: dict = Depends(get_current_user)):
    session_key = _session_key(current_user["user_id"], session_id)
    result = send_email(session_key)
    return result

@router.post("/chat/{session_id}/bulk-draft/send")
async def send_bulk_draft(session_id: str, current_user: dict = Depends(get_current_user)):
    session_key = _session_key(current_user["user_id"], session_id)
    result = send_bulk_email(session_key)
    if result.get("success"):
        sent = result.get("sent", [])
        failed = result.get("failed", [])
        msg = f"Sent to {len(sent)} customer(s)."
        if failed:
            msg += f" Failed: {', '.join(f['name'] for f in failed)}"
        return {"status": "sent", "message": msg}
    return {"status": "error", "message": result.get("message")}


@router.post("/chat/{session_id}/bulk-draft/update")
async def update_bulk_draft(session_id: str, req: UpdateBulkDraftRequest, current_user: dict = Depends(get_current_user)):
    from tools.email import save_bulk_draft
    session_key = _session_key(current_user["user_id"], session_id)
    save_bulk_draft(
        session_key=session_key,
        customers=req.customers,
        subject=req.subject,
        body_template=req.body_template,
    )
    return {"success": True}

@router.post("/chat/{session_id}/bulk-draft/cancel")
async def cancel_bulk_draft(session_id: str, current_user: dict = Depends(get_current_user)):
    session_key = _session_key(current_user["user_id"], session_id)
    from tools.email import clear_bulk_draft
    clear_bulk_draft(session_key)
    return {"success": True, "message": "Bulk email cancelled."}

@router.post("/chat/{session_id}/draft/cancel")
async def cancel_draft(session_id: str, current_user: dict = Depends(get_current_user)):
    session_key = _session_key(current_user["user_id"], session_id)
    msg = cancel_email(session_key)
    return {"success": True, "message": msg}


@router.post("/chat/{session_id}/draft/update")
async def update_draft(session_id: str, req: UpdateDraftRequest, current_user: dict = Depends(get_current_user)):
    from tools.email import save_draft, get_draft
    session_key = _session_key(current_user["user_id"], session_id)
    existing = get_draft(session_key)
    save_draft(
        session_key=session_key,
        to_emails=req.to_emails,
        cc_emails=req.cc_emails,
        subject=req.subject,
        body=req.body,
        filepath=existing.get("filepath") if existing else None,
        filename=req.filename or (existing.get("filename") if existing else None),
    )
    return {"success": True}


@router.get("/last-updated")
async def last_updated():
    return {
        "receivable": _read_last_updated("last_updated.txt"),
        "payable":    _read_last_updated("last_updated_payables.txt"),
        "stock_p1":   _read_last_updated("last_updated_stock_p1.txt"),
        "stock_p3":   _read_last_updated("last_updated_stock_p3.txt"),
        "sale_order_p1": _read_last_updated("last_updated_sale_orders_p1.txt"),
        "sale_order_p3": _read_last_updated("last_updated_sale_orders_p3.txt"),
        "material_availability": _read_last_updated("last_updated_product_bom.txt"),
        "material_availability_pt3": _read_last_updated("last_updated_product_bom_pt3.txt"),
    }


# ── Conversation management ──

@router.get("/conversations")
async def get_conversations(current_user: dict = Depends(get_current_user)):
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT c.id, c.title, c.created_at, c.updated_at,
                   COUNT(m.id) FILTER (WHERE m.role = 'user') as user_message_count
            FROM conversations c
            LEFT JOIN messages m ON m.conversation_id = c.id
            WHERE c.user_id = :uid
            GROUP BY c.id, c.title, c.created_at, c.updated_at
            ORDER BY c.updated_at DESC
        """), {"uid": current_user["user_id"]}).fetchall()
    return {
        "conversations": [dict(r._mapping) for r in rows],
        "limit": MAX_CONVERSATIONS,
    }


@router.post("/conversations")
async def create_conversation(req: CreateConversationRequest, current_user: dict = Depends(get_current_user)):
    engine = get_engine()
    with engine.connect() as conn:
        count = conn.execute(
            text("SELECT COUNT(*) FROM conversations WHERE user_id = :uid"),
            {"uid": current_user["user_id"]}
        ).scalar()
        if count >= MAX_CONVERSATIONS:
            return {"error": f"Maximum {MAX_CONVERSATIONS} conversations reached. Delete one to continue."}
        conv_id = str(uuid.uuid4())
        conn.execute(
            text("INSERT INTO conversations (id, user_id, title) VALUES (:id, :uid, :title)"),
            {"id": conv_id, "uid": current_user["user_id"], "title": req.title}
        )
        conn.commit()
    return {"id": conv_id, "title": req.title}


@router.get("/conversations/{conv_id}/messages")
async def get_messages(conv_id: str, current_user: dict = Depends(get_current_user)):
    engine = get_engine()
    with engine.connect() as conn:
        conv = conn.execute(
            text("SELECT id FROM conversations WHERE id = :id AND user_id = :uid"),
            {"id": conv_id, "uid": current_user["user_id"]}
        ).fetchone()
        if not conv:
            return {"error": "Conversation not found"}
        rows = conn.execute(
            text("SELECT role, content, created_at FROM messages WHERE conversation_id = :cid ORDER BY created_at ASC"),
            {"cid": conv_id}
        ).fetchall()
    return {"messages": [dict(r._mapping) for r in rows]}


@router.patch("/conversations/{conv_id}")
async def rename_conversation(conv_id: str, req: RenameConversationRequest, current_user: dict = Depends(get_current_user)):
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(
            text("UPDATE conversations SET title = :title, updated_at = NOW() WHERE id = :id AND user_id = :uid"),
            {"title": req.title, "id": conv_id, "uid": current_user["user_id"]}
        )
        conn.commit()
    return {"status": "renamed"}


@router.delete("/conversations/{conv_id}")
async def delete_conversation(conv_id: str, current_user: dict = Depends(get_current_user)):
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(
            text("DELETE FROM conversations WHERE id = :id AND user_id = :uid"),
            {"id": conv_id, "uid": current_user["user_id"]}
        )
        conn.commit()
    session_key = _session_key(current_user["user_id"], conv_id)
    _histories.pop(session_key, None)
    return {"status": "deleted"}


@router.delete("/chat/{session_id}")
async def clear_session(session_id: str, current_user: dict = Depends(get_current_user)):
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("DELETE FROM messages WHERE conversation_id = :cid"), {"cid": session_id})
        conn.execute(
            text("UPDATE conversations SET updated_at = NOW(), title = 'New Conversation' WHERE id = :cid AND user_id = :uid"),
            {"cid": session_id, "uid": current_user["user_id"]}
        )
        conn.commit()
    session_key = _session_key(current_user["user_id"], session_id)
    _histories.pop(session_key, None)
    return {"status": "cleared"}


@router.get("/admin/usage")
async def get_usage_stats(current_user: dict = Depends(get_current_user)):
    # Admin-only check — reuse the role field set during admin token creation
    if current_user.get("role") != "admin":
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Admin access required.")

    engine = get_engine()
    with engine.connect() as conn:
        # Per-user totals
        users = conn.execute(text("""
            SELECT u.id, u.first_name, u.last_name, u.employee_id,
                   u.total_input_tokens, u.total_output_tokens,
                   COALESCE(u.total_cost_usd, 0) as total_cost_usd,
                   u.last_login
            FROM users u
            ORDER BY u.total_cost_usd DESC
        """)).fetchall()

        # Per-agent breakdown (all users combined)
        by_agent = conn.execute(text("""
            SELECT agent,
                   SUM(input_tokens) as input_tokens,
                   SUM(output_tokens) as output_tokens,
                   SUM(cost_usd) as cost_usd
            FROM api_usage
            GROUP BY agent
            ORDER BY cost_usd DESC
        """)).fetchall()

        # Daily cost trend (last 30 days)
        daily = conn.execute(text("""
            SELECT DATE(created_at) as date, SUM(cost_usd) as cost_usd
            FROM api_usage
            WHERE created_at >= NOW() - INTERVAL '30 days'
            GROUP BY DATE(created_at)
            ORDER BY date ASC
        """)).fetchall()

        # Per-user per-agent breakdown
        user_agent = conn.execute(text("""
            SELECT u.first_name, u.last_name, a.agent, 
                   SUM(a.cost_usd) as cost_usd,
                   SUM(a.input_tokens) as input_tokens,
                   SUM(a.output_tokens) as output_tokens
            FROM api_usage a
            JOIN users u ON u.id = a.user_id
            GROUP BY u.first_name, u.last_name, a.agent
            ORDER BY cost_usd DESC
        """)).fetchall()

    return {
        "users": [dict(r._mapping) for r in users],
        "by_agent": [dict(r._mapping) for r in by_agent],
        "daily": [{"date": str(r.date), "cost_usd": float(r.cost_usd)} for r in daily],
        "user_agent": [dict(r._mapping) for r in user_agent],
    }