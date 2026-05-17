# PrintTech Financial Agent - Project Documentation

## Purpose
This project is a full-stack internal assistant for PrintTech Packages (Pvt.) Ltd. It provides:
- A FastAPI backend that authenticates users, stores chat history, and streams agent responses.
- A LangGraph/LangChain ReAct agent for Accounts Receivable with SQL, PDF, and email tools.
- A Next.js frontend that exposes a chat UI, admin user creation, and login.
- Utilities to load ERP Excel aging reports into PostgreSQL and watch for ERP file changes.

This document is written to be handed to an AI so it can quickly understand how the project is structured and how the system behaves end-to-end.

## Repository Layout (top level)
- auth.py: User auth, JWT creation/validation, user table creation.
- config.py: Centralized environment config and constants.
- database.py: SQLAlchemy engine and chat table creation helpers.
- server.py: FastAPI app, CORS, lifespan hooks, route mounting.
- routes/: FastAPI route modules (auth, chat, documents).
- agents/: LangGraph agents (receivable only implemented).
- tools/: SQL execution, PDF generation, email draft/send logic.
- load_receivables_to_postgres.py: Parse ERP receivables Excel into PostgreSQL.
- load_payables_to_postgres.py: Parse ERP payables Excel into PostgreSQL.
- watcher.py: Watches network drive and auto-loads receivables/payables on change.
- printtech-ui/: Next.js frontend.
- generated_pdfs/: PDF output directory.

## Backend Architecture

### Entry point
- server.py constructs the FastAPI app and starts on app lifespan:
  - Sets ThreadPoolExecutor for blocking tasks.
  - Creates users table and chat tables.
  - Starts AsyncIOScheduler (currently no jobs scheduled).
  - Mounts routers for auth, chat, documents.

### Configuration
- config.py loads .env and exposes:
  - Azure OpenAI settings: AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT, AZURE_DEPLOYMENT_MINI.
  - Azure Whisper: WHISPER_ENDPOINT, WHISPER_API_KEY, WHISPER_DEPLOYMENT.
  - PostgreSQL: DB_USER, DB_PASSWORD, DB_HOST, DB_PORT, DB_NAME, DB_URI.
  - JWT: SECRET_KEY.
  - Limits: MAX_CONVERSATIONS, MAX_MESSAGES_PER_CONVERSATION.
  - Email: EMAIL_ADDRESS, EMAIL_PASSWORD, EMAIL_SMTP_HOST, EMAIL_SMTP_PORT.
  - BASE_URL for PDF download links.
  - ERP network drive variables: ERP_REPORTS_BASE_PATH, ERP_USER, ERP_PASSWORD.

### Database
- PostgreSQL is used for:
  - users table (in auth.py).
  - conversations and messages tables (in database.py).
  - aging_receivables and aging_payables tables populated by loader scripts.

Tables created:
- users
  - id (serial primary key)
  - employee_id, first_name, last_name, password_hash
  - access_scope (comma-separated list of agent scopes)
  - created_at, last_login

- conversations
  - id (uuid string)
  - user_id (FK to users)
  - title, created_at, updated_at

- messages
  - id, conversation_id, role, content, created_at

### Auth flow
- Admin login:
  - POST /auth/admin/login with ADMIN_EMPLOYEE_ID and ADMIN_PASSWORD from .env.
  - Returns a short-lived admin JWT.
- User signup (admin only):
  - POST /auth/signup with Bearer admin token.
  - Requires agent list (receivable, payable, sales_tax).
- User login:
  - POST /auth/login with employee_id and password.
  - Returns JWT containing user identity and allowed agents.

### Chat flow
- POST /chat/stream
  - Validates JWT.
  - Checks agent access in JWT.
  - Loads last 20 messages from DB.
  - Streams LangGraph agent output as Server-Sent Events (SSE).
  - Saves user and assistant messages to DB asynchronously.

- Conversation management:
  - GET /conversations
  - POST /conversations
  - GET /conversations/{id}/messages
  - PATCH /conversations/{id} (rename)
  - DELETE /conversations/{id}
  - DELETE /chat/{session_id} (clear conversation)

- Draft management:
  - POST /chat/{session_id}/draft/send
  - POST /chat/{session_id}/draft/cancel
  - POST /chat/{session_id}/draft/update

- Misc:
  - GET /last-updated reads last_updated.txt and returns last_updated only.

### Agents
Only receivable agent is wired.
- Agent entry: agents/receivable_agent.py
- Tooling:
  - query_receivables: Execute SQL with tools/sql.py.
  - fuzzy_search: pg_trgm similarity fallback.
  - generate_pdf: creates PDF from last query results.
  - draft_email: saves draft in memory but does not send.

Important behavior encoded in the receivable agent system prompt:
- Always query the DB first for data questions.
- Use row_type filters and a strict invoice column list.
- Suggest PDF for large results.
- Never send email automatically.

Payable and sales_tax agents are placeholders:
- chat_routes.py returns "not yet implemented" for those types.

### Tools
- tools/sql.py
  - execute_sql: generic SQL execution.
  - fuzzy_name_search_receivables and payables.
  - Schema hints for the LLM in RECEIVABLES_SCHEMA and PAYABLES_SCHEMA.

- tools/pdf.py
  - generate_receivables_pdf: ERP-style invoice PDF.
  - generate_generic_pdf: generic table PDF for any query.
  - All PDFs saved to generated_pdfs/ and served by /documents/{filename}.
  - BASE_URL used to build download links.

- tools/email.py
  - Drafts stored in memory by session_key.
  - capture_draft_from_llm_output parses LLM output into draft JSON.
  - send_email uses SMTP with HTML conversion.
  - cancel_email clears draft.

### Background processes
- watcher.py
  - Mounts ERP network share and watches for file changes.
  - On file change, triggers loader:
    - load_receivables_to_postgres.py
    - load_payables_to_postgres.py
  - Backs up changed files to C:\printech-reports\processed.
  - Note: watcher.py currently contains hard-coded network credentials.

## Frontend Architecture (printtech-ui)

### Stack
- Next.js (App Router) in printtech-ui/app.
- Tailwind CSS with globals in app/globals.css.
- React Markdown rendering for agent output.

### Key pages
- app/page.tsx
  - Main chat UI with conversation list, agent selector, and tool selector.
  - Streams SSE output from /chat/stream.
  - Allows message editing and re-run from edited point.
  - Draft email cards with send, edit, cancel actions.
  - Voice capture and upload to /transcribe (backend route currently missing).

- app/login/page.tsx
  - User login form, stores JWT in localStorage.

- app/admin/page.tsx
  - Admin login and user creation with agent access checkboxes.

### API base selection
- The frontend chooses API base as:
  - NEXT_PUBLIC_API_BASE if set.
  - localhost:8000 if on localhost.
  - LAN fallback (192.168.40.31:8000 for admin/login; page.tsx uses 192.168.40.31 without port for PDF links).

### Email drafts in UI
- Draft detection: app/draft-utils.ts
- Draft card rendering: EmailDraftCard in app/page.tsx
- Draft send/cancel/edit call the backend draft endpoints.

## Data Loading Pipeline

### Receivables
- load_receivables_to_postgres.py
  - Reads ERP Excel export, detects header row, maps columns.
  - Parses row types: invoice, special_entry, subtotal, customer_total, salesman_total, grand_total.
  - Loads data into aging_receivables with indexes.
  - Updates last_updated.txt.

### Payables
- load_payables_to_postgres.py
  - Reads ERP Excel export, detects header row.
  - Parses row types: invoice, special_entry, supplier_total, advance, grand_total.
  - Loads into aging_payables with indexes.

## External Services and Dependencies
- Azure OpenAI for LLM.
- SMTP for sending email.
- PostgreSQL for data and chat state.
- ReportLab for PDF generation.
- Watchdog for file watcher.

## Runtime Notes and Gaps
These are important for an AI to understand actual behavior vs planned behavior:
- Only the receivable agent is implemented; payable and sales_tax are placeholders.
- There is no /transcribe endpoint in the backend even though the UI calls it.
- GET /last-updated returns only last_updated, but the UI expects receivables, payables, timestamp fields.
- watcher.py uses hard-coded network credentials; config.py has ERP credentials but watcher.py does not use them.

## Typical Local Run (Windows)
Backend (from repo root):
- python -m uvicorn server:app --host 0.0.0.0 --port 8000

Frontend (from printtech-ui):
- npm install
- npm run dev

Watcher (optional):
- python watcher.py

## How to Extend
- Add payable agent:
  - Create agents/payable_agent.py similar to receivable agent.
  - Use PAYABLES_SCHEMA and new payable SQL tools.
  - Wire into chat_routes.py _get_agent.

- Add sales tax agent:
  - Implement ERP PDF search tool and wiring.
  - Add routes and UI visibility.

- Add speech-to-text:
  - Create /transcribe route using Azure Whisper in backend.

## Security and Operational Considerations
- Store secrets only in .env; do not commit.
- Use HTTPS when deploying externally.
- Consider moving hard-coded watcher credentials to .env.
- Consider rate limiting and audit logging for production.
