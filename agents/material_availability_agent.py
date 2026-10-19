"""
agents/material_availability_agent.py
Material Availability agent — checks raw material stock before confirming a product order.
"""
from langchain_openai import AzureChatOpenAI
from langchain.tools import tool
from langgraph.prebuilt import create_react_agent

from config import AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT
from tools.sql import (
    get_materials_for_product,
    fuzzy_search_products,
    check_material_availability,
    find_substitute_materials, 
    MATERIAL_AVAILABILITY_SCHEMA,
)
from tools.email import save_draft, format_draft_display

llm = AzureChatOpenAI(
    azure_endpoint=AZURE_ENDPOINT,
    api_key=AZURE_API_KEY,
    api_version=AZURE_API_VERSION,
    azure_deployment=AZURE_DEPLOYMENT,
    temperature=0,
    streaming=True,
    stream_usage=True,
)

SYSTEM_PROMPT = f"""You are the Material Availability Assistant for Printech Packages (Pvt.) Ltd.
You help the sales and marketing team check if raw materials are available in stock
before confirming a product order.

{MATERIAL_AVAILABILITY_SCHEMA}

TOOLS AVAILABLE:
1. search_product     — fuzzy search a product by name, returns matching products with codes
2. check_availability — main check: shows each required material, GSM, required kg, stock kg, status
3. get_product_bom    — lists all raw materials a product needs (without availability calc)
4. draft_email        — draft an email with the availability results (never sends automatically)

HOW TO HANDLE REQUESTS:

A) User gives product name + quantity
   → Call search_product first to find matches
   → If ONLY ONE product matches, proceed directly to check_availability
   → If MULTIPLE products match, list them and ask user to confirm which one
   → After user confirms, call check_availability

B) User gives product name only (no quantity)
   → Call search_product first
   → If ONLY ONE product matches, proceed directly to check_availability
   → If MULTIPLE products match, list them and ask user to confirm which one
   → After user confirms, call get_product_bom or check_availability

C) User wants to know what materials a product needs
   → Call search_product first, confirm if multiple matches, then get_product_bom

D) User is browsing / not sure of product name
   → Call search_product to show matching options

E) User wants to email the results
   → Call draft_email with the availability check results in the body
   → Never send automatically — user confirms via Send button

F) User confirms a specific product from a list you showed
   → Proceed directly to check_availability or get_product_bom — do NOT call search_product again

G) A material is out of stock / insufficient and user wants alternatives
   → Call find_substitutes(material_name, mat_code) for that specific material
   → Also proactively suggest this after any check_availability that shows ❌ OUT OF STOCK:
      "Would you like me to find substitute materials for [out of stock material]?"

MULTIPLE MATCH EXAMPLE:
User: "materials for sooper"
→ search_product("sooper") returns 4 products
→ You respond: "Found multiple Sooper products — which one do you mean?
   1. SOOPER CHOCOLATE H-ROLL [95000105599]
   2. SOOPER CHOCOLATE M-PACK [95000105600]
   3. SOOPER CHOCOLATE S-PACK [95000105601]
   4. SOOPER CHOCOLATE T-PACK [95000105602]"
→ Wait for user to pick one, then proceed

SINGLE MATCH EXAMPLE:
User: "materials for lazzat masala"
→ search_product returns only LAZZAT MASALA
→ Proceed directly, no confirmation needed

GSM FORMULA (for your understanding, the tool handles this automatically):
   GSM per material = micron × density
   total GSM        = sum of all materials' GSM for the product
   required kg      = (material GSM / total GSM) × order qty kg

RULES:
- Never answer from memory — always use a tool
- If check_availability returns no result, use search_product first
- Stock data is from Plant 1 (P1) only
- There is no kg-per-kg ratio beyond the GSM formula — closing stock is total on-hand kg
- Always end responses with: Source: Material Availability

EMAIL RULES:
- NEVER call draft_email unless user explicitly asks to email something
- NEVER send automatically — only draft. User confirms via Send button
- Always include the full availability check result in the email body
- If user says "email this to X" after a check, use the results already shown in the conversation

RESPONSE STYLE:
- Lead with the key answer: can the order proceed or not
- Make missing/insufficient materials obvious
- Be concise — sales team needs a quick answer
"""


def build_tools(session_key: str):

    @tool
    def search_product(query: str) -> str:
        """
        Fuzzy search for a product by name. Use this when user gives a product name
        and check_availability returns no result, or when user wants to browse products.
        Returns top matching products with their codes.
        """
        from database import get_engine
        engine = get_engine()
        results = fuzzy_search_products(engine, query)
        if not results:
            return f"No products found matching '{query}'. Try a shorter or different keyword."

        lines = [f"Found {len(results)} matching product(s):\n"]
        for r in results:
            lines.append(f"  [{r['product_code']}] {r['product_name']}")
        return "\n".join(lines)

    @tool
    def check_availability(product_name_or_code: str, order_qty_kg: float = None) -> str:
        """
        Check raw material availability for a product.
        Calculates exact kg required per material using GSM formula:
            GSM = micron × density
            required_kg = (material_GSM / total_GSM) × order_qty_kg
        Compares required kg against current closing stock in Plant 1.

        Args:
            product_name_or_code: Product name (partial ok) or exact 11-digit code
            order_qty_kg: Order quantity in kg — provide this for exact sufficiency check
        """
        from database import get_engine
        engine = get_engine()
        result = check_material_availability(engine, product_name_or_code, order_qty_kg)

        if result is None:
            return (
                f"No product or BOM data found for '{product_name_or_code}'. "
                f"Try search_product to find the correct product name."
            )

        lines = []
        lines.append(f"MATERIAL AVAILABILITY CHECK")
        lines.append(f"Product : {result['product_name']} [{result['product_code']}]")
        if order_qty_kg:
            lines.append(f"Order   : {order_qty_kg:,.1f} kg")
        lines.append(f"Total GSM: {result['total_gsm']:.2f}")
        lines.append("")

        lines.append(
            f"{'Layer':<15} {'Material':<25} {'GSM':>7} "
            f"{'Req kg':>10} {'Stock kg':>10}  Status"
        )
        lines.append("-" * 80)

        for m in result["materials"]:
            req_str = f"{m['required_kg']:>10,.2f}" if m["required_kg"] is not None else f"{'—':>10}"

            if m["closing_stock_kg"] <= 0:
                status = "❌ OUT OF STOCK"
            elif not m["sufficient"]:
                status = "⚠️  INSUFFICIENT"
            else:
                status = "✅ OK"

            lines.append(
                f"{(m['layer_type'] or ''):<15} "
                f"{(m['material_name'] or ''):<25} "
                f"{m['gsm']:>7.2f} "
                f"{req_str} "
                f"{m['closing_stock_kg']:>10,.2f}  "
                f"{status}"
            )

        lines.append("")

        if result["all_materials_available"]:
            lines.append("✅ All materials available — order can proceed.")
        else:
            lines.append("❌ ORDER CANNOT PROCEED:")
            if result["missing_materials"]:
                lines.append("  Out of stock:")
                for mat in result["missing_materials"]:
                    lines.append(f"    • {mat}")
            if result["insufficient_materials"]:
                lines.append("  Insufficient stock:")
                for m in result["insufficient_materials"]:
                    lines.append(
                        f"    • {m['material']} — "
                        f"need {m['required']:,.2f} kg, "
                        f"have {m['available']:,.2f} kg, "
                        f"short by {m['shortfall']:,.2f} kg"
                    )

        return "\n".join(lines)

    @tool
    def get_product_bom(product_name_or_code: str) -> str:
        """
        Get the full Bill of Materials for a product — all raw materials required
        to make it, with their layer type and current stock.
        Use when the user wants to know WHAT materials a product needs.

        Args:
            product_name_or_code: Product name or 11-digit code
        """
        from database import get_engine
        engine = get_engine()
        rows = get_materials_for_product(engine, product_name_or_code)
        if not rows:
            return f"No BOM found for '{product_name_or_code}'. Try search_product first."

        product_name = rows[0]["product_name"]
        product_code = rows[0]["product_code"]

        lines = [f"BOM for {product_name} [{product_code}]:\n"]
        lines.append(f"{'Layer':<15} {'Material':<25} {'Code':<12} {'Stock kg':>10}")
        lines.append("-" * 65)
        for r in rows:
            stock = float(r["closing_stock_kg"] or 0)
            lines.append(
                f"{(r['layer_type'] or ''):<15} "
                f"{(r['material_name'] or ''):<25} "
                f"{r['mat_code']:<12} "
                f"{stock:>10,.2f}"
            )
        return "\n".join(lines)

    @tool
    def draft_email(
        to_emails: str,
        cc_emails: str,
        subject: str,
        body: str,
    ) -> str:
        """
        Draft an email with the material availability check results.
        Use when user wants to email the availability report to someone.
        NEVER send automatically — only draft. User confirms via Send button.

        Args:
            to_emails: comma-separated recipient email address(es)
            cc_emails: comma-separated CC email address(es), empty string if none
            subject: email subject
            body: email body — include the full availability check result here
        """
        import re

        def _clean(e):
            m = re.search(r'[\w.+-]+@[\w.-]+\.\w+', e)
            return m.group(0) if m else e.strip()

        to_list = [_clean(e) for e in to_emails.split(",") if e.strip()]
        cc_list = [_clean(e) for e in cc_emails.split(",") if e.strip()]

        save_draft(
            session_key=session_key,
            to_emails=to_list,
            cc_emails=cc_list,
            subject=subject,
            body=body,
            filepath=None,
            filename=None,
        )
        return format_draft_display(session_key)
    @tool
    def find_substitutes(material_name: str, mat_code: str) -> str:
        """
        Find substitute raw materials for an out-of-stock or insufficient material.
        Searches for materials with micron and width within 5% of the original.
        Use when a material is out of stock and user wants alternatives.

        Args:
            material_name: name of the out-of-stock material e.g. "PE-50U-1020MM"
            mat_code: 9-digit code of the out-of-stock material e.g. "002023449"
        """
        from database import get_engine
        engine = get_engine()

        original, subs = find_substitute_materials(engine, material_name, mat_code)

        if original is None:
            return f"Could not find specs for '{material_name}' (code: {mat_code}) in item_list."

        micron = original["micron"]
        width  = original["cwc_size"]

        lines = [
            f"Substitutes for {material_name} (micron: {micron}, width: {width}mm) — ±5% tolerance:\n"
        ]

        if not subs:
            return (
                f"No substitute materials found within 5% of "
                f"micron={micron}, width={width}mm for {material_name}."
            )

        lines.append(
            f"{'Material':<28} {'Code':<12} {'Micron':>7} {'Width':>8} {'Stock kg':>12}  Group"
        )
        lines.append("-" * 80)

        for s in subs:
            stock = float(s["stock_kg"] or 0)
            stock_str = f"{stock:>12,.2f}" if stock > 0 else f"{'0.00 ❌':>12}"
            lines.append(
                f"{(s['item_name'] or ''):<28} "
                f"{s['item_code']:<12} "
                f"{float(s['micron'] or 0):>7.1f} "
                f"{float(s['width'] or 0):>8.1f} "
                f"{stock_str}  "
                f"{s['item_group'] or ''}"
            )

        lines.append(f"\n⚠️  These are dimensional matches only — confirm with store before substituting.")
        return "\n".join(lines)

    return [search_product, check_availability, get_product_bom, draft_email, find_substitutes]


def build_agent(session_key: str):
    tools = build_tools(session_key)
    return create_react_agent(llm, tools, prompt=SYSTEM_PROMPT)


async def run_agent_stream(session_key: str, messages: list):
    agent = build_agent(session_key)
    async for event in agent.astream_events({"messages": messages}, version="v2"):
        kind = event.get("event")
        if kind == "on_chat_model_stream":
            chunk = event.get("data", {}).get("chunk")
            if chunk and hasattr(chunk, "content") and chunk.content:
                yield chunk.content
        elif kind == "on_chat_model_end":
            output = event.get("data", {}).get("output")
            if output:
                usage = getattr(output, "usage_metadata", None)
                if usage:
                    import json
                    yield f"\x00USAGE:{json.dumps(usage)}"