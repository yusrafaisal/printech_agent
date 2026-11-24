# PrintTech Financial Agent - Project Documentation

## Purpose
This project is a full-stack internal assistant for PrintTech Packages (Pvt.) Ltd. It provides:
- A FastAPI backend that authenticates users, stores chat history, and streams agent responses over SSE.
- LangGraph/LangChain ReAct agents for Accounts Receivable, Accounts Payable, Sales Tax invoice PDF search, Stock P1 (Item Trial Balance - Plant 1), Stock P3 (Item Trial Balance - Plant 3 / PT-3), Sale Orders P1 (Sale Order Listing - Plant 1), Sale Orders P3 (Sale Order Listing - Plant 3 / PT-3), Material Availability P1, and Material Availability PT-3.
- A Next.js frontend that exposes the chat UI, admin user creation, login, and draft email actions.
- Utilities to load ERP Excel aging reports into PostgreSQL and watch for ERP file changes.

This document is meant to be handed to an AI so it can quickly understand current behavior, current gaps, and what to do next.

## Repository Layout (top level)
- auth.py: User auth, JWT creation/validation, user table creation.
- config.py: Centralized environment config and constants.
- database.py: SQLAlchemy engine and chat table creation helpers.
- server.py: FastAPI app, CORS, lifespan hooks, route mounting.
- routes/: FastAPI route modules (auth, chat, documents, transcribe).
- agents/: LangGraph agents (receivable, payable, sales_tax, stock_p1, stock_p3, sale_order_p1, sale_order_p3, material_availability, material_availability_pt3).
- tools/: SQL execution, PDF generation, email draft/send logic, invoice finder.
- jobs/: Scheduled and event-triggered background jobs (weekly_receivables.py, weekly_stock_p3.py, daily_complaints.py, weekly_stock_p1_qc_reject.py, unapproved_po_alerts.py).
- load_receivables_to_postgres.py: Parse ERP receivables Excel into PostgreSQL.
- load_payables_to_postgres.py: Parse ERP payables Excel into PostgreSQL.
- load_stock_p1_to_postgres.py: Parse ERP Item Trial Balance Excel (Plant 1) into PostgreSQL.
- load_stock_p3_to_postgres.py: Parse ERP Item Trial Balance Excel (Plant 3 / PT-3) into PostgreSQL.
- load_sale_orders_p1_to_postgres.py: Parse ERP Sale Order Log Excel (fin_saleorderlog.xls) into PostgreSQL.
- load_sale_orders_p3_to_postgres.py: Parse ERP Sale Order Log Excel (fin_saleorderlog_pt3.xls) into PostgreSQL.
- load_product_bom_to_postgres.py: Parse ERP Product Listing Excel (fin_item_list_1_cw.xls) into PostgreSQL for material availability checks.
- load_product_bom_pt3_to_postgres.py: Parse ERP PT-3 Product Listing Excel (fin_item_list_3_cw.xlsx) into PostgreSQL for PT-3 material availability checks.
- watcher.py: Watches network drive and auto-loads receivables/payables/stock on change.
- printtech-ui/: Next.js frontend.
- generated_pdfs/: PDF output directory (served over /documents).

## Backend Architecture

### Entry point
server.py builds the FastAPI app and in lifespan:
- Sets ThreadPoolExecutor for blocking tasks.
- Creates users table and chat tables.
- Registers and starts AsyncIOScheduler with scheduled email jobs (see Scheduled Jobs section).
- Mounts routers for auth, chat, documents, transcribe.

### Configuration
config.py loads .env and exposes:
- Azure OpenAI settings: AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT, AZURE_DEPLOYMENT_MINI.
- Azure Whisper: WHISPER_ENDPOINT, WHISPER_API_KEY, WHISPER_DEPLOYMENT.
- PostgreSQL: DB_USER, DB_PASSWORD, DB_HOST, DB_PORT, DB_NAME, DB_URI.
- JWT: SECRET_KEY.
- Limits: MAX_CONVERSATIONS, MAX_MESSAGES_PER_CONVERSATION.
- Email: EMAIL_ADDRESS, EMAIL_PASSWORD, EMAIL_SMTP_HOST, EMAIL_SMTP_PORT.
- BASE_URL for PDF download links.
- ERP network drive path: ERP_REPORTS_BASE_PATH.

### Database
PostgreSQL is used for:
- users table (auth.py).
- conversations and messages tables (database.py).
- aging_receivables and aging_payables tables populated by loader scripts.
- sale_orders_p1 table populated by load_sale_orders_p1_to_postgres.py.
- sale_orders_p3 table populated by load_sale_orders_p3_to_postgres.py.
- salesman_emails table: manually maintained lookup of salesman_name → email, used by receivable, sale_order_p1, and sale_order_p3 agents to resolve salesman emails by name.
- api_usage table: stores LLM token usage and estimated cost per chat request. It supports the admin usage dashboard.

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

- api_usage
  - id, user_id (FK to users), conversation_id, agent, model,
  - input_tokens, output_tokens, cost_usd, created_at
  - Indexed by user_id and created_at.

### Auth flow
- Admin login:
  - POST /auth/admin/login with ADMIN_EMPLOYEE_ID and ADMIN_PASSWORD from .env.
  - Returns an admin token valid for ~8 hours.
- User signup (admin only):
  - POST /auth/signup with Bearer admin token.
  - Requires agent list (receivable, payable, sales_tax, stock_p1, stock_p3, sale_order_p1, sale_order_p3, material_availability, material_availability_pt3).
  - VALID_AGENTS in auth.py controls which agent names are accepted.
- User login:
  - POST /auth/login with employee_id and password.
  - Returns JWT containing user identity and allowed agents list.

### Chat flow
- POST /chat/stream
  - Validates JWT.
  - Checks agent access in JWT.
  - Loads last 20 messages from DB (per conversation).
  - Streams LangGraph agent output as Server-Sent Events (SSE).
  - Saves user and assistant messages to DB asynchronously.
  - Supports tool hint based on UI selection: pdf | email | find.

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
  - GET /health
  - GET /last-updated (see Runtime Notes and Gaps section for behavior)

### Agents
All nine agents are implemented and wired in chat_routes.py.

- Receivable agent: agents/receivable_agent.py
  - Tools: query_receivables, fuzzy_search, generate_pdf, generate_full_report, draft_email, lookup_salesman_email.
  - Behavior: always query DB first, strict invoice columns, suggest PDF for large results, never send email automatically.
  - lookup_salesman_email: resolves a salesman's email from the salesman_emails table using pg_trgm similarity on name. Called before draft_email when user wants to email a salesman by name.

- Payable agent: agents/payable_agent.py
  - Tools: query_payables, fuzzy_search, generate_pdf, generate_full_report, draft_email.
  - Behavior: always query DB first, supplier name matching, full report goes straight to PDF, never send automatically.

- Sales tax agent: agents/sales_tax_agent.py
  - Tools: find_invoices, draft_email.
  - Behavior: searches invoice PDFs directly on ERP network folders using file names and optional pdfplumber text search.

- Stock P1 agent: agents/stock_p1_agent.py
  - Tools: query_stock_p1, fuzzy_search_stock_p1, generate_pdf, generate_structured_report, draft_email.
  - Behavior: always query DB first for questions, full/complete reports go straight to PDF, uses area/item_group/sub_category grouping and summary report types, never sends email automatically.

- Stock P3 agent: agents/stock_p3_agent.py
  - Tools: query_stock_p3, fuzzy_search_stock_p3, generate_pdf, generate_structured_report, draft_email.
  - Behavior: same as Stock P1 except no area-based grouping (area column is partially populated and unreliable). Complete report returns flat rows in DB order. Grouping only by item_group or sub_category. Table: stock_p3. Timestamp: last_updated_stock_p3.txt.

- Sale Order P1 agent: agents/sale_order_p1_agent.py
  - Tools: query_sale_orders, fuzzy_search, generate_pdf, generate_full_report, draft_email, lookup_salesman_email.
  - Behavior: always query DB first, classifies intent into 6 types (specific customer, salesman detail, salesman summary, full detailed report, full summary, custom filter), full/complete reports go straight to PDF via generate_full_report, never sends email automatically.
  - Pending orders defined as balance_kg >= 1 (not > 0 — values between 0 and 1 are rounding noise).
  - order_channel field derived from Cus.PO No. column: verbal/email/whatsapp stored as channel, actual PO numbers stored separately.
  - Row types: order, order_continuation, customer_header, customer_total, salesman_total, grand_total.
  - registration_type (Registered / Un-Registered) tracked per row.
  - overdue_days: negative = overdue by N days, positive = N days remaining before delivery.

- Sale Order P3 agent: agents/sale_order_p3_agent.py
  - Tools: query_sale_orders, fuzzy_search, generate_pdf, generate_full_report, draft_email, lookup_salesman_email.
  - Behavior: same as Sale Order P1 except targets sale_orders_p3 table and PT-3 column set.
  - Columns differ from P1: no pcs_qty/disp_pcs/bal_pcs/client_code/prod_line; has file_num and area instead.
  - area column is reliable for PT-3 — safe to filter and group by area (unlike stock_p3).
  - PDF generated via generate_sale_order_p1_pdf with variant="p3"; renders "SALE ORDER LISTING (PT-3)" as header title.
  - Filename prefix: sale_order_p3_. Timestamp: last_updated_sale_orders_p3.txt.
  - lookup_salesman_email: same salesman_emails table used as P1.

- Material Availability agent: agents/material_availability_agent.py
  - Tools: search_product, check_availability, get_product_bom, find_substitutes, draft_email.
  - Behavior: searches the product BOM, checks raw material requirements against Stock P1, reports available/insufficient materials, and suggests substitutes for unavailable materials; never sends email automatically.

- Material Availability PT-3 agent: agents/material_availability_pt3_agent.py
  - Tools: search_product_pt3, get_product_bom_pt3, check_availability_pt3, find_stock_material, find_stock_groups_pt3, match_material_in_group, find_substitutes_pt3, draft_email.
  - Behavior: searches the PT-3 product BOM, checks requirements against the stock_p3 table, and uses tiered name/keyword/category matching because the PT-3 BOM stores category labels rather than exact stock material codes.
  - Stock browsing supports a group-first flow: resolve the BOM material category, present stock item groups/brands, then rank items in the selected group by width/height/GSM closeness.
  - Match tiers are Tier 1 (reliable fuzzy name), Tier 2 (keyword match, verify with store), and Tier 3 (category fallback, verify with store).
  - GSM is read directly from the PT-3 BOM; no PT-1 micron × density conversion is used.
  - Every response identifies its source as "Material Availability (PT-3)" and never sends email automatically.

### Tools
- tools/sql.py
  - execute_sql: generic SQL execution.
  - fuzzy_name_search_receivables and fuzzy_name_search_payables.
  - fuzzy_name_search_stock_p1.
  - Full-report helpers: get_complete_receivables_detail, get_receivables_summary, get_salesman_summary,
    get_salesman_detailed_aging, get_complete_payables_detail, get_payables_summary,
    get_stock_p1_detailed_by_area, get_stock_p1_detailed_by_item_group, get_stock_p1_detailed_by_sub_category,
    get_stock_p1_summary_by_area, get_stock_p1_summary_by_item_group, get_stock_p1_summary_by_sub_category,
    get_stock_p1_grand_total.
  - Stock P3 helpers: fuzzy_name_search_stock_p3, get_stock_p3_all_items_flat,
    get_stock_p3_detailed_by_item_group, get_stock_p3_detailed_by_sub_category,
    get_stock_p3_summary_by_item_group, get_stock_p3_summary_by_sub_category,
    get_stock_p3_grand_total, get_stock_p3_by_sub_category_days_over(min_days, filter_sub).
  - get_stock_p3_by_sub_category_days_over: filters stock_p3 items where days > min_days,
    optionally filtered by sub_category (ILIKE). Used by weekly_stock_p3 job.
  - Schema hints for the LLM in RECEIVABLES_SCHEMA, PAYABLES_SCHEMA, STOCK_P1_SCHEMA, STOCK_P3_SCHEMA, SALE_ORDERS_P1_SCHEMA, SALE_ORDERS_P3_SCHEMA.
  - Sale Orders P1 helpers: fuzzy_name_search_sale_orders_p1, get_sale_orders_p1_complete_detail,
    get_sale_orders_p1_summary, get_sale_orders_p1_by_salesman_detail, get_sale_orders_p1_by_salesman_summary,
    get_sale_orders_p1_by_customer, get_sale_orders_p1_grand_total.
  - Sale Orders P3 helpers: fuzzy_name_search_sale_orders_p3, get_sale_orders_p3_complete_detail,
    get_sale_orders_p3_summary, get_sale_orders_p3_by_salesman_detail, get_sale_orders_p3_by_salesman_summary,
    get_sale_orders_p3_by_customer, get_sale_orders_p3_grand_total.
  - get_salesman_email(name): fuzzy lookup (pg_trgm similarity > 0.3) on salesman_emails table, returns top 3 matches of salesman_name + email. Used by receivable, sale_order_p1, and sale_order_p3 agents via lookup_salesman_email tool.

- tools/pdf.py
  - generate_receivables_pdf: ERP-style invoice PDF for aging rows.
  - generate_payables_pdf: ERP-style payables PDF for aging rows.
  - generate_generic_pdf: generic table PDF for any query.
  - generate_stock_p1_pdf: ERP-style Item Trial Balance PDF for Stock P1 and Stock P3 (reused via prefix="stock_p3" and report_title parameters).
  - generate_sale_order_p1_pdf: ERP-style Sale Order Listing PDF used for both P1 and P3 via variant param.
    - variant="p1" (default): P1 columns (pcs_qty, disp_pcs, bal_pcs, client_code, prod_line), header "SALE ORDER LISTING", filename prefix sale_order_p1_.
    - variant="p3": PT-3 columns (file_num, area; no pcs cols), header "SALE ORDER LISTING (PT-3)", filename prefix sale_order_p3_.
    - report_title param overrides header text if provided.
    - Salesman name in maroon+underline, Registered/Un-Registered in green+underline, customer name in dark blue+underline, overdue days in red, customer/salesman/grand total boxes with dark borders.
  - All PDFs saved to generated_pdfs/ and served by /documents/{filename}.
  - BASE_URL used to build download links.

- tools/invoice_finder.py
  - Scans ERP network drive for customer folders and invoice PDFs.
  - Filters by invoice number, date range, and item keyword via pdfplumber.
  - No DB dependency. Uses folder and PDF text only.

- tools/email.py
  - Drafts stored in memory by session_key.
  - capture_draft_from_llm_output parses LLM output into draft JSON or text block.
  - send_email uses SMTP with HTML conversion and optional PDF attachments.
  - cancel_email clears draft.
  - _body_to_html: converts plain text / markdown to HTML. Also used by weekly_receivables and weekly_stock_p3 jobs for automated emails.
  - send_bulk_email: sends one email per customer in a bulk draft session.

  - API usage tracking:
    - create_api_usage_table() creates api_usage and usage indexes; chat_stream accumulates streamed LLM token usage and calls record_api_usage asynchronously.
    - api_usage stores user, conversation, agent, model, input/output tokens, cost, and timestamp.
    - users also stores running input/output token and cost totals.
    - Estimated cost is calculated from GPT4O_INPUT_RATE_PER_1K and GPT4O_OUTPUT_RATE_PER_1K in config.py.
    - GET /admin/usage returns per-user totals, per-agent totals, a 30-day daily cost trend, and per-user/per-agent breakdowns.

### Scheduled Jobs
Registered in server.py lifespan via APScheduler's AsyncIOScheduler.

- jobs/weekly_receivables.py: send_weekly_receivables_emails
  - Trigger: every Monday and Thursday at 11:30 AM PKT (06:30 UTC).
  - misfire_grace_time=3600: fires even if server was down at scheduled time, as long as it restarts within 1 hour.
  - Three recipient categories:
    1. TEST_RECIPIENTS: hardcoded list, always sent full company-wide aging PDF. Currently contains Yusra Faisal. Empty this list after testing.
    2. TEAM_HEADS: hardcoded list of managers (Babar Rehman, Raghib Ali, Basit Shakeel) with their emails. Always sent full company-wide aging PDF. These are not present as salesmen in aging_receivables so must be hardcoded.
    3. Regular salesmen: pulled from get_all_salesman_names() (distinct salesman_name from aging_receivables). Each gets their own per-salesman PDF via get_salesman_detailed_aging(). Email resolved via get_salesman_email() using pg_trgm fuzzy match on salesman_emails table. Salesmen with no email entry are skipped with a warning log.
  - Full company report (get_complete_receivables_detail → generate_receivables_pdf) is generated once and cached in memory, reused for all team heads and test recipients.
  - Salesman names in aging_receivables are ALL CAPS; TEAM_HEAD_NAMES set uses .upper() comparison to skip team heads from the regular salesman loop.
  - Email body: plain text with salesman name and as-on date, converted to HTML via _body_to_html.
  - PDF attached directly via SMTP — no draft store, no session, no user interaction required.
  - Logs: sent / skipped (no email or no data) / failed logged via Python logging module.

- jobs/weekly_stock_p3.py: send_weekly_stock_p3_email
  - Trigger: every Tuesday and Friday at 11:30 AM PKT (06:30 UTC), configured in server.py.
  - misfire_grace_time=3600: fires even if server was down, as long as it restarts within 1 hour.
  - Fetches Stock P3 items via get_stock_p3_by_sub_category_days_over(min_days=60, filter_sub="board").
  - Generates one PDF (generate_stock_p1_pdf with group_by="sub_category", prefix="stock_p3").
  - Sends personalized email with PDF attached to all recipients in STOCK_P3_RECIPIENTS list.
  - Current recipients: Asad Sultan, Shahroz Ansari, Aliza Intekhab, Muhammad Waseem, Murtaza Rizvi, ERP Support, Abdul Razzaq.
  - PDF generated once, reused for all recipients — each gets their own personalized email body.
  - Config constants in jobs/weekly_stock_p3.py: STOCK_P3_RECIPIENTS (list of name+email dicts), STOCK_P3_MIN_DAYS (default 60).
  - Email subject: "Stock P3 – Board Sub Category (Days > 60) – {as_on}".
  - Logs: sent/failed per recipient logged via Python logging module.

- jobs/weekly_stock_p1_qc_reject.py: send_weekly_stock_p1_qc_reject_email
  - Trigger: every Monday, Wednesday, and Friday at 4:00 PM PKT (11:00 UTC).
  - Fetches Stock P1 rows from areas matching "QC REJECT".
  - Generates and emails both a QC Reject PDF report and an Excel file to configured recipients.
  - Email subject: "Stock P1 – QC Reject (NC Area) Hub – {as_on}".
  - Logs: sent/failed per recipient logged via Python logging module.

- jobs/daily_complaints.py: send_new_complaints_email
  - Trigger: event-driven from watcher.py when fgl_customercomplaintlist.xls changes; polling fallback also checks for changes.
  - Reads complaints newer than the last processed transaction number and emails them separately for PT-1 and PT-3.
  - Tracks the last processed transaction number in last_updated_complaints.txt.
  - Logs: parsing, skipped, sent, and failed email activity via Python logging module.

- jobs/unapproved_po_alerts.py: send_unapproved_po_alerts
  - Reads fin_tlog_po_sf_1.xls for stale "Un-Approved" PO lines and fin_tlog_receipt_sf_nm_1.xls for matching MRN receipt rows.
  - A PO is stale when its PO date is at least APPROVAL_LAG_DAYS (default 3 days) before the run date.
  - PO value is calculated as the sum of PO quantity × rate. POs below PKR 2.5 million are sent to WAQAS_RECIPIENTS; POs at or above PKR 2.5 million are sent to DIRECTOR_RECIPIENTS.
  - Each alert lists the PO, supplier, PO date, pending days, item details, balance quantities, and all matching MRN lines.
  - The job currently has a one-time DateTrigger entry in server.py for 2026-11-18; its Mon/Wed CronTrigger registration is present but commented out. Re-enable or replace the DateTrigger when recurring scheduling is required.
  - Testing recipients and TODO placeholder recipients in WAQAS_RECIPIENTS and DIRECTOR_RECIPIENTS must be reviewed before production use.

- Logging configuration (server.py):
  - server.py currently configures a RotatingFileHandler at C:\Users\Administrator\Desktop\printech_agent\logs\printtech.log.
  - A dynamic os.path.dirname(__file__) implementation exists but is commented out.
  - Max 5MB per file, 2 backups (3 files total, ~15MB max).
  - All scheduled-job, API, and uvicorn/application logs should be checked in this log location.

### Background processes
- watcher.py
  - Mounts ERP network share and watches for file changes.
  - On file change, triggers loaders:
    - load_receivables_to_postgres.py
    - load_payables_to_postgres.py
    - load_stock_p1_to_postgres.py (fin_itemtrialbalance_52.xls)
    - load_stock_p3_to_postgres.py (fin_itemtrialbalance_pt3.xls)
    - load_sale_orders_p1_to_postgres.py (fin_saleorderlog.xls)
    - load_sale_orders_p3_to_postgres.py (fin_saleorderlog_pt3.xls)
    - load_product_bom_to_postgres.py (fin_item_list_1_cw.xls)
    - load_product_bom_pt3_to_postgres.py (fin_item_list_3_cw.xlsx)
    - load_item_list_to_postgres.py and load_product_list_to_postgres.py
    - daily_complaints.py (fgl_customercomplaintlist.xls)
  - Backs up changed files to C:\printech-reports\processed.
  - Polling fallback every 5 minutes + daily PDF cleanup.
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
  - Voice capture and upload to /transcribe.

- app/login/page.tsx
  - User login form, stores JWT in localStorage.

- app/admin/page.tsx
  - Admin login and user creation with agent access checkboxes.
  - Provides a link to the API usage dashboard.

- app/admin/usage/page.tsx
  - Displays all-time total cost, input/output token totals, 30-day cost trend, per-user totals, per-agent totals, and per-user/per-agent cost breakdown.

### API base selection
The frontend chooses API base as:
- NEXT_PUBLIC_API_BASE if set.
- If running on localhost: http://localhost:8000
- Otherwise: current browser origin (protocol + host)

### Email drafts in UI
- Draft detection: app/draft-utils.ts
- Draft card rendering: EmailDraftCard in app/page.tsx
- Draft send/cancel/edit call the backend draft endpoints.

## Data Loading Pipeline

### Receivables
- load_receivables_to_postgres.py
  - Reads ERP Excel export, detects header row, maps columns.
  - Parses row types: invoice, special_entry, subtotal, customer_header, customer_total, salesman_total, grand_total.
  - Loads data into aging_receivables.
  - Updates last_updated.txt (used by the API).

### Payables
- load_payables_to_postgres.py
  - Reads ERP Excel export, detects header row.
  - Parses row types: invoice, special_entry, supplier_total, advance, grand_total.
  - Loads into aging_payables.
  - Updates last_updated_payables.txt (used by the API).

### Stock P1
- load_stock_p1_to_postgres.py
  - Reads ERP Excel export (fin_itemtrialbalance_52.xls), detects header row, maps columns.
  - Parses row types: item, area_total, grand_total.
  - Area headers (e.g. "00 - TRANSIT") tracked via regex to assign area to item rows.
  - Loads into stock_p1 table.
  - Updates last_updated_stock_p1.txt.

### Stock P3
- load_stock_p3_to_postgres.py
  - Reads ERP Excel export (fin_itemtrialbalance_pt3.xls), detects header row, maps columns.
  - Parses row types: item, grand_total. No area header rows — area comes directly from row's area column (may be NULL).
  - Loads into stock_p3 table.
  - Updates last_updated_stock_p3.txt.

### Sale Orders P1
- load_sale_orders_p1_to_postgres.py
  - Reads ERP Excel export (fin_saleorderlog.xls), detects header row by looking for "o.c", "product", "status".
  - Parses row types: order, order_continuation, customer_header, customer_total, salesman_total, grand_total.
  - Salesman headers detected as all-caps single-cell rows. Registration type (Registered/Un-Registered) tracked per block.
  - Customer headers matched via pattern e.g. "AC030324 - BECKITT BENCKISER PAKISTAN LIMITED".
  - order_channel derived from Cus.PO No.: verbal/email/whatsapp → channel field, actual PO number kept separately.
  - Quantities: pcs_qty/disp_pcs/bal_pcs in pieces; order_qty_kg/dispatch_kg/balance_kg in kg.
  - overdue_days stored as-is (negative = overdue).
  - Loads into sale_orders_p1 table.
  - Updates last_updated_sale_orders_p1.txt.

### Sale Orders P3
- load_sale_orders_p3_to_postgres.py
  - Reads ERP Excel export (fin_saleorderlog_pt3.xls), detects header row by looking for "o.c", "product", "status".
  - Parses row types: order, order_continuation, customer_header, customer_total, salesman_total, grand_total.
  - Same row detection logic as P1 (salesman headers, registration type, customer headers, order channel).
  - Columns differ from P1: no pcs_qty/disp_pcs/bal_pcs/client_code/prod_line; has file_num and area instead.
  - Quantities: order_qty_kg/dispatch_kg/balance_kg in kg only (no pieces columns).
  - overdue_days stored as-is (negative = overdue).
  - area column read directly from row data — reliable and populated for PT-3.
  - Loads into sale_orders_p3 table.
  - Updates last_updated_sale_orders_p3.txt.

### Material Availability
- load_product_bom_to_postgres.py
  - Reads the ERP Product Listing Excel export (fin_item_list_1_cw.xls).
  - Loads finished-product BOM mappings and raw material specifications into the product_bom table.
  - Stores material code, material name, micron, width, density, and related product details used by the Material Availability agent.
  - Updates last_updated_product_bom.txt.
  - watcher.py reloads the BOM automatically when fin_item_list_1_cw.xls changes.

### Material Availability PT-3
- load_product_bom_pt3_to_postgres.py
  - Reads the PT-3 Product Listing Excel export (fin_item_list_3_cw.xlsx).
  - Loads PT-3 finished-product BOM mappings and raw material dimensions/specifications into the product_bom_pt3 table.
  - The PT-3 agent matches BOM material categories against stock_p3 using tiered fuzzy matching; no material-code join is required.
  - Updates last_updated_product_bom_pt3.txt.
  - watcher.py reloads the PT-3 BOM automatically when fin_item_list_3_cw.xlsx changes.

## External Services and Dependencies
- Azure OpenAI for LLM.
- Azure Whisper for speech-to-text (via /transcribe).
- SMTP for sending email.
- PostgreSQL for data and chat state.
- ReportLab for PDF generation.
- Watchdog for file watcher.
- ffmpeg for audio conversion in /transcribe.

## Runtime Notes and Gaps
Important for an AI to understand actual behavior vs planned behavior:
- watcher.py uses hard-coded network credentials and does not use ERP_USER/ERP_PASSWORD from config.py.
- sales_tax invoice lookup depends on ERP network drive access and pdfplumber; failures show as
  "ERP network drive not accessible" errors.
- /chat/{session_id}/draft/send ignores the request body and sends whatever draft is currently stored in memory.
- stock_p3 area column is partially populated; agent system prompt explicitly warns against grouping by area and redirects to item_group or sub_category.
- generate_sale_order_p1_pdf is reused for Sale Order P3 PDFs via variant="p3" parameter. report_title param overrides the PDF header text if provided; defaults are "SALE ORDER LISTING" for P1 and "SALE ORDER LISTING (PT-3)" for P3.
- normalizePdfLinks in page.tsx must include all PDF filename prefixes: inv_, receivables_, payables_, generic_, stock_p1_, stock_p3_, sale_order_p1_, sale_order_p3_. Missing prefixes cause broken download links in chat.
- Generate PDF button in UI passes selected_tool="pdf" which appends a direct instruction to bypass agent confirmation and call generate_pdf immediately.
- The PT-3 material availability agent requires PT-3 BOM and stock_p3 data to be loaded; tier 2/3 matches remain provisional until confirmed by the store.
- The unapproved PO alert job's recurring CronTrigger is currently commented out in server.py and replaced by a one-time DateTrigger. Restore a recurring trigger after the deployment date if alerts are intended to continue.
- The usage dashboard currently fetches /admin/usage-data, while chat_routes.py exposes GET /admin/usage; this route mismatch needs to be corrected or an alias added before the dashboard will load usage data.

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
  - Wire in chat_routes.py _get_agent and update VALID_AGENTS in auth.py.
  - Add loader script load_<name>_to_postgres.py and wire into watcher.py.
  - Add access checkbox in printtech-ui/app/admin/page.tsx.
  - Add agent label in dropdown and data status tooltip in printtech-ui/app/page.tsx.
  - Update /last-updated endpoint in chat_routes.py.

- Expand sales tax search:
  - Add DB-based caching or invoice metadata indexing for faster search.
  - Add broader file naming patterns in tools/invoice_finder.py.

- Expand speech-to-text:
  - Add diarization or language selection in routes/transcribe_routes.py.

## Security and Operational Considerations
- Store secrets only in .env; do not commit.
- Use HTTPS when deploying externally.
- Consider moving hard-coded watcher credentials to .env.
- Consider rate limiting and audit logging for production.