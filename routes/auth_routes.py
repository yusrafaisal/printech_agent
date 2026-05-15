"""
Authentication routes — signup (admin only), login, get current user.
"""
from fastapi import APIRouter, Header
from pydantic import BaseModel
from typing import Optional, List
from auth import (
    get_user_by_employee_id, create_user,
    update_last_login, verify_password,
    create_access_token, get_current_user,
    verify_admin, create_admin_token, verify_admin_token,
    parse_access_scope, VALID_AGENTS
)

router = APIRouter(prefix="/auth", tags=["auth"])


class SignupRequest(BaseModel):
    employee_id: str
    first_name: str
    last_name: str
    password: str
    agents: List[str]  # e.g. ["receivable", "payable", "sales_tax"]


class LoginRequest(BaseModel):
    employee_id: str
    password: str


class AdminLoginRequest(BaseModel):
    employee_id: str
    password: str


@router.post("/admin/login")
async def admin_login(req: AdminLoginRequest):
    if not verify_admin(req.employee_id, req.password):
        return {"error": "Invalid admin credentials."}
    return {"token": create_admin_token()}


@router.post("/signup")
async def signup(req: SignupRequest, authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        return {"error": "Admin authentication required."}
    if not verify_admin_token(authorization.split(" ")[1]):
        return {"error": "Invalid or expired admin session."}

    if not req.employee_id.strip():
        return {"error": "Employee ID is required."}
    if not req.first_name.strip():
        return {"error": "First name is required."}
    if not req.last_name.strip():
        return {"error": "Last name is required."}
    if len(req.password) < 6:
        return {"error": "Password must be at least 6 characters."}
    if len(req.password) > 72:
        return {"error": "Password too long (max 72 characters)."}

    # Validate agents list
    invalid = [a for a in req.agents if a not in VALID_AGENTS]
    if invalid or not req.agents:
        return {"error": f"Invalid agents. Choose from: {', '.join(VALID_AGENTS)}"}

    existing = get_user_by_employee_id(req.employee_id.strip().upper())
    if existing:
        return {"error": "An account with this Employee ID already exists."}

    access_scope = ",".join(req.agents)

    try:
        user = create_user(
            employee_id=req.employee_id.strip().upper(),
            first_name=req.first_name.strip(),
            last_name=req.last_name.strip(),
            password=req.password,
            access_scope=access_scope
        )
        return {
            "success": True,
            "message": f"Account created for {user['first_name']} {user['last_name']}.",
            "agents": req.agents
        }
    except Exception as e:
        return {"error": f"Could not create account: {str(e)}"}


@router.post("/login")
async def login(req: LoginRequest):
    user = get_user_by_employee_id(req.employee_id.strip().upper())
    if not user:
        return {"error": "No account found with this Employee ID."}
    if not verify_password(req.password, user["password_hash"]):
        return {"error": "Incorrect password."}

    update_last_login(user["employee_id"])
    agents = parse_access_scope(user.get("access_scope", "receivable,payable,sales_tax"))

    token = create_access_token({
        "employee_id": user["employee_id"],
        "first_name": user["first_name"],
        "last_name": user["last_name"],
        "user_id": user["id"],
        "agents": agents  # list in JWT so frontend can read it directly
    })
    return {
        "token": token,
        "user": {
            "employee_id": user["employee_id"],
            "first_name": user["first_name"],
            "last_name": user["last_name"],
            "agents": agents
        }
    }


@router.get("/me")
async def get_me(authorization: Optional[str] = Header(None)):
    from auth import decode_token
    if not authorization or not authorization.startswith("Bearer "):
        return {"error": "Not authenticated."}
    payload = decode_token(authorization.split(" ")[1])
    if not payload:
        return {"error": "Invalid token."}
    user = get_user_by_employee_id(payload["employee_id"])
    if not user:
        return {"error": "User not found."}
    agents = parse_access_scope(user.get("access_scope", "receivable,payable,sales_tax"))
    return {
        "user": {
            "employee_id": user["employee_id"],
            "first_name": user["first_name"],
            "last_name": user["last_name"],
            "agents": agents
        }
    }