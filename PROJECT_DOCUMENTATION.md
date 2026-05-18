# PrintTech Financial Agent - Project Documentation

## Purpose
This project is a full-stack internal assistant for PrintTech Packages (Pvt.) Ltd. It provides:
- A FastAPI backend that authenticates users, stores chat history, and streams agent responses over SSE.
- LangGraph/LangChain ReAct agents for Accounts Receivable, Accounts Payable, and Sales Tax Invoice search.
- A Next.js frontend that exposes a chat UI, admin user creation, login, and draft email actions.
- Utilities to load ERP Excel aging reports into PostgreSQL and watch for ERP file changes.

This document is written to be handed to an AI so it can quickly understand how the project is structured and how the system behaves end-to-end.

## Repository Layout (top level)
- auth.py: User auth, JWT creation/validation, user table creation.
- config.py: Centralized environment config and constants.
- database.py: SQLAlchemy engine and chat table creation helpers.
- server.py: FastAPI app, CORS, lifespan hooks, route mounting.
- routes/: FastAPI route modules (auth, chat, documents, transcribe).
- agents/: LangGraph agents (receivable, payable, sales_tax).
- tools/: SQL execution, PDF generation, email draft/send logic, invoice finder.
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
  - Mounts routers for auth, chat, documents, transcribe.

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
  - Supports a tool hint based on UI selection: pdf | email | find.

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
  - GET /last-updated returns a single value read from last_updated.txt.

### Agents
All three agents are implemented and wired in chat_routes.py.

- Receivable agent: agents/receivable_agent.py
  - Tools: query_receivables, fuzzy_search, generate_pdf, generate_full_report, draft_email.
  - Behavior: always query DB first, strict invoice columns, suggest PDF for large results, never send email automatically.

- Payable agent: agents/payable_agent.py
  - Tools: query_payables, fuzzy_search, generate_pdf, generate_full_report, draft_email.
  - Behavior: always query DB first, supplier name matching, full report goes straight to PDF, never send automatically.

- Sales tax agent: agents/sales_tax_agent.py
  - Tools: find_invoices, draft_email.
  - Behavior: searches invoice PDFs from ERP network folders, supports date and item keyword filters, drafts email with selected PDFs.

### Tools
- tools/sql.py
  - execute_sql: generic SQL execution.
  - fuzzy_name_search_receivables and payables.
  - Full-report helpers: get_complete_receivables_detail, get_receivables_summary, get_complete_payables_detail, get_payables_summary.
  - Schema hints for the LLM in RECEIVABLES_SCHEMA and PAYABLES_SCHEMA.

- tools/pdf.py
  - generate_receivables_pdf: ERP-style invoice PDF.
  - generate_payables_pdf: ERP-style payables PDF.
  - generate_generic_pdf: generic table PDF for any query.
  - All PDFs saved to generated_pdfs/ and served by /documents/{filename}.
  - BASE_URL used to build download links.

- tools/invoice_finder.py
  - Scans ERP network drive for customer folders and invoice PDFs.
  - Filters by invoice number, date range, and item keyword via pdfplumber.
  - Used by the sales_tax agent to build document links.

- tools/email.py
  - Drafts stored in memory by session_key.
  - capture_draft_from_llm_output parses LLM output into draft JSON or text block.
  - send_email uses SMTP with HTML conversion and optional PDF attachments.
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
  - Voice capture and upload to /transcribe (backend route exists).

- app/login/page.tsx
  - User login form, stores JWT in localStorage.

- app/admin/page.tsx
  - Admin login and user creation with agent access checkboxes.

### API base selection
- The frontend chooses API base as:
  - NEXT_PUBLIC_API_BASE if set.
  - localhost:8000 if on localhost.
  - LAN fallback:
    - app/page.tsx uses https://192.168.40.31 (no port).
    - app/login/page.tsx and app/admin/page.tsx use http://192.168.40.31:8000.

### Email drafts in UI
- Draft detection: app/draft-utils.ts
- Draft card rendering: EmailDraftCard in app/page.tsx
- Draft send/cancel/edit call the backend draft endpoints.

## Data Loading Pipeline

### Receivables
- load_receivables_to_postgres.py
  - Reads ERP Excel export, detects header row, maps columns.
  - Parses row types: invoice, special_entry, subtotal, customer_header, customer_total, salesman_total, grand_total.
  - Loads data into aging_receivables with indexes.
  - Updates last_updated.txt.

### Payables
- load_payables_to_postgres.py
  - Reads ERP Excel export, detects header row.
  - Parses row types: invoice, special_entry, supplier_total, advance, grand_total.
  - Loads into aging_payables with indexes.
  - Updates last_updated_payables.txt.

## External Services and Dependencies
- Azure OpenAI for LLM.
- Azure Whisper for speech-to-text (via /transcribe).
- SMTP for sending email.
- PostgreSQL for data and chat state.
- ReportLab for PDF generation.
- Watchdog for file watcher.

## Runtime Notes and Gaps
These are important for an AI to understand actual behavior vs planned behavior:
- There are two /last-updated handlers defined in chat_routes.py; the later one overrides the earlier and returns only {"last_updated": "..."}. The UI expects receivable/payable keys.
- watcher.py uses hard-coded network credentials; config.py has ERP credentials but watcher.py does not use them.
- sales_tax invoice lookup depends on ERP network drive access and pdfplumber; failures show as "ERP network drive not accessible" errors.

## Typical Local Run (Windows)
Backend (from repo root):
- python -m uvicorn server:app --host 0.0.0.0 --port 8000

Frontend (from printtech-ui):
- npm install
- npm run dev

Watcher (optional):
- python watcher.py

## How to Extend
- Add new agents:
  - Create agents/<name>_agent.py with LangGraph tooling.
  - Add tool schemas in tools/sql.py or new tool modules.
  - Wire in chat_routes.py _get_agent and update VALID_AGENTS.

- Expand sales tax search:
  - Add DB-based filters or invoice metadata caching.
  - Add broader file naming patterns in tools/invoice_finder.py.

- Expand speech-to-text:
  - Add diarization or language selection in routes/transcribe_routes.py.

## Security and Operational Considerations
- Store secrets only in .env; do not commit.
- Use HTTPS when deploying externally.
- Consider moving hard-coded watcher credentials to .env.
- Consider rate limiting and audit logging for production.
