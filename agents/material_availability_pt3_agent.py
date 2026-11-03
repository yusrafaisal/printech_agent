"""
agents/material_availability_pt3_agent.py
Material Availability agent for PT-3 — checks raw material stock (stock_p3)
against the PT-3 product BOM (product_bom_pt3) before confirming an order.

Key differences from PT-1 agent:
- BOM table  : product_bom_pt3 (no mat_code — matched to stock by name/category)
- Stock table : stock_p3
- GSM stored directly in BOM (no micron×density formula)
- Matching is tiered fuzzy (Tier 1: name, Tier 2: keyword, Tier 3: category)
- SQL logic lives in tools/sql.py — imported below
"""

from langchain_openai import AzureChatOpenAI
from langchain.tools import tool
from langgraph.prebuilt import create_react_agent

from config import AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT
from tools.sql import (
    fuzzy_search_products_pt3,
    get_materials_for_product_pt3,
    check_material_availability_pt3,
    search_stock_p3_direct,
    find_substitute_materials_pt3,
    get_item_groups_for_material_pt3,
    match_stock_p3_by_group_dimension,
    MATERIAL_AVAILABILITY_PT3_SCHEMA,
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

SYSTEM_PROMPT = f"""You are the Material Availability Assistant for Printech Packages (Pvt.) Ltd. — PT-3 Plant.
You help the sales and production team check if raw materials are available in PT-3 stock
before confirming a product order.

{MATERIAL_AVAILABILITY_PT3_SCHEMA}

TOOLS AVAILABLE:
1. search_product_pt3     — fuzzy search a finished product by name in product_bom_pt3
2. get_product_bom_pt3    — get raw material specs for a product (material, width, height, gsm)
3. check_availability_pt3 — main check: matches stock_p3 material, calculates required kg, reports status
4. find_stock_material     — directly search stock_p3 by a specific name/keyword the user typed
5. find_stock_groups_pt3   — list item_group brands stocked in a material's category (step 1 of group-first matching)
6. match_material_in_group — rank stock items within ONE chosen brand by dimension closeness (step 2)
7. find_substitutes_pt3   — find alternative materials in stock_p3 when something is unavailable
8. draft_email            — draft an email with results (never sends automatically)

HOW TO HANDLE REQUESTS:

A) User gives a product name (+ optional order qty):
   → Call search_product_pt3 first
   → If ONLY ONE match: proceed directly to check_availability_pt3
   → If MULTIPLE matches: list them and ask user to confirm
   → After confirmation: call check_availability_pt3

B) User wants to know what material a product uses:
   → search_product_pt3, confirm if multiple, then get_product_bom_pt3

C) User asks "show stock" / wants to check stock for a BOM material you already
   identified (from get_product_bom_pt3 or check_availability_pt3) — this is
   the GROUP-FIRST FLOW, not a direct keyword search:
   → Call find_stock_groups_pt3(material_name, width, height, gsm) — ALWAYS
     pass the width/height/gsm you already retrieved from get_product_bom_pt3,
     so stock totals shown per brand reflect only that brand's near-size
     items, not its entire inventory
   → Ask the user which group/brand they want to match against
   → Once the user picks a group: call match_material_in_group(item_group,
     width, height, gsm) using the width/height/gsm you already have from
     get_product_bom_pt3 for that material — do NOT ask the user for these,
     you already retrieved them
   → Present the ranked results (nearest/exact dimension match first within
     that brand)

D) User asks about a specific raw material/brand directly by name, NOT tied to
   a BOM lookup (e.g. "show polo stock", "search for X in stock"):
   → Call find_stock_material directly — this is a plain keyword search, no
     group selection needed. No dims to pass here since there's no BOM
     context driving the search.

D2) find_stock_groups_pt3 says it couldn't resolve a category for a BOM
    material (material name doesn't map to a known category, e.g. "CMP",
    "WTL"):
   → Call find_stock_material(query, width, height, gsm) as the fallback —
     ALWAYS pass the width/height/gsm you already have from
     get_product_bom_pt3, so results are still ranked by dimension
     closeness even though there's no category to group by

E) A material is out of stock / insufficient:
   → Call find_substitutes_pt3(material_name, width, height, gsm) — ALWAYS
     pass the width/height/gsm you already have from get_product_bom_pt3 for
     that material, so substitutes are ranked by actual size closeness, not
     just raw stock quantity
   → Proactively suggest this after any check_availability_pt3 that shows ❌:
     "Would you like me to find substitute materials for [material]?"

F) User wants to email results:
   → Call draft_email — NEVER send automatically

G) User confirms a product from a list you showed:
   → Proceed directly to check_availability_pt3 — do NOT search again

STOCK MATCHING NOTES:
- material_name in product_bom_pt3 is a category label (e.g. "Bleach BOARD"), not an exact stock name
- width/height in product_bom_pt3 are in INCHES — same unit as stock_p3 dimensions, no conversion needed
- stock_p3 item names look like "Board One 14.75x27.25 - 300" — dimensions encoded in name
- check_availability_pt3 handles tiered matching automatically and reports which tier was used
- Tier 1 (T1) = reliable fuzzy name match
- Tier 2 (T2⚠) = keyword match — verify with store
- Tier 3 (T3⚠) = category fallback — must verify with store
- When the user wants to browse stock for a material (not run a full
  availability check), prefer the group-first flow (C) over find_stock_material
  so they narrow by brand before seeing dimension-ranked options, rather than
  one long flat list across every brand in the category
- Always show matched stock item name so user can confirm it's correct

RULES:
- Never answer from memory — always use a tool
- Stock is from PT-3 (stock_p3) only — never reference PT-1 stock
- Always end responses with: Source: Material Availability (PT-3)

EMAIL RULES:
- NEVER call draft_email unless user explicitly asks to email
- NEVER send automatically — only draft. User confirms via Send button
- Include full availability result in email body

RESPONSE STYLE:
- Lead with a clear yes/no: can the order proceed?
- Show matched stock item name alongside BOM material name so user can verify
- Flag T2/T3 matches prominently — user must confirm with store
- Be concise — production team needs quick answers
"""


def build_tools(session_key: str):

    @tool
    def search_product_pt3(query: str) -> str:
        """
        Fuzzy search for a PT-3 finished product by name.
        Returns matching products with their codes from product_bom_pt3.
        Use this first when the user gives a product name.

        Args:
            query: product name or partial name to search
        """
        from database import get_engine
        results = fuzzy_search_products_pt3(get_engine(), query)
        if not results:
            return f"No PT-3 products found matching '{query}'. Try a shorter or different keyword."
        lines = [f"Found {len(results)} matching PT-3 product(s):\n"]
        for r in results:
            lines.append(f"  [{r['product_code']}] {r['product_name']}")
        return "\n".join(lines)

    @tool
    def get_product_bom_pt3(product_name_or_code: str) -> str:
        """
        Get the raw material specification for a PT-3 finished product.
        Shows material name, width, height, GSM, ups.
        Use when the user wants to know WHAT material a product needs.

        Args:
            product_name_or_code: product name (partial ok) or exact 11-digit code
        """
        from database import get_engine
        rows = get_materials_for_product_pt3(get_engine(), product_name_or_code)
        if not rows:
            return f"No PT-3 BOM found for '{product_name_or_code}'. Try search_product_pt3 first."

        product_name = rows[0]["product_name"]
        product_code = rows[0]["product_code"]

        lines = [f"PT-3 BOM for: {product_name} [{product_code}]\n"]
        lines.append(f"{'Material':<28} {'Width':>8} {'Height':>8} {'GSM':>8} {'Ups':>6} {'Active':>7}")
        lines.append("-" * 70)
        for r in rows:
            w   = f"{r['width']:.1f}"  if r['width']  else '—'
            h   = f"{r['height']:.1f}" if r['height'] else '—'
            g   = f"{r['gsm']:.0f}"    if r['gsm']    else '—'
            u   = f"{r['ups']:.0f}"    if r['ups']    else '—'
            act = 'Yes' if r['is_active'] else 'No'
            lines.append(
                f"{(r['material_name'] or ''):<28} "
                f"{w:>8} {h:>8} {g:>8} {u:>6} {act:>7}"
            )
        lines.append(f"\nFile No: {rows[0].get('file_no', '—')}")
        return "\n".join(lines)

    @tool
    def check_availability_pt3(product_name_or_code: str, order_qty_kg: float = None) -> str:
        """
        Check raw material availability in PT-3 stock for a finished product.
        Matches each BOM material to stock_p3 using tiered fuzzy matching,
        then compares required kg (from GSM formula) vs closing stock.

        Args:
            product_name_or_code: product name (partial ok) or exact 11-digit code
            order_qty_kg: order quantity in kg (optional — for exact sufficiency check)
        """
        from database import get_engine
        result = check_material_availability_pt3(get_engine(), product_name_or_code, order_qty_kg)

        if result is None:
            return (
                f"No PT-3 BOM found for '{product_name_or_code}'. "
                f"Try search_product_pt3 to find the correct product name."
            )

        lines = ["PT-3 MATERIAL AVAILABILITY CHECK"]
        lines.append(f"Product : {result['product_name']} [{result['product_code']}]")
        if order_qty_kg:
            lines.append(f"Order   : {order_qty_kg:,.1f} kg")
        if result["total_gsm"] > 0:
            lines.append(f"Total GSM: {result['total_gsm']:.1f}")
        lines.append("")

        header = (
            f"{'Material (BOM)':<28} {'GSM':>6} "
            f"{'Matched Stock Item':<32} {'Tier':>4} {'Dim%':>6} "
            f"{'Req kg':>10} {'Stock kg':>10}  Status"
        )
        lines.append(header)
        lines.append("-" * 100)

        for m in result["materials"]:
            is_nearest_only = m["match_tier"] == 2 and m.get("dim_score", 0) == 0.0
            tier_label   = (
                "T2~" if is_nearest_only else
                f"T{m['match_tier']}" + ("⚠" if m["match_tier"] > 1 else "")
            )
            matched_name = (m["matched_item_name"] or "❌ No match found")[:30]
            req_str      = f"{m['required_kg']:>10,.2f}" if m["required_kg"] is not None else f"{'—':>10}"
            stock_kg     = m["closing_stock_kg"]
            dim_str      = f"{m['dim_score']:.0%}" if m.get("dim_score") else "—"

            if not m["matched_item_name"]:
                status = "❌ NO MATCH"
            elif stock_kg <= 0:
                status = "❌ OUT OF STOCK"
            elif not m["sufficient"]:
                status = "⚠️  INSUFFICIENT"
            else:
                status = "✅ OK"

            lines.append(
                f"{(m['material_name'] or ''):<28} {(m['gsm'] or 0):>6.0f} "
                f"{matched_name:<32} {tier_label:>4} {dim_str:>6} "
                f"{req_str} {stock_kg:>10,.2f}  {status}"
            )

            # Always show all ranked options (best → worst)
            all_alts = m.get("alt_matches") or []
            if all_alts:
                lines.append("  ↳ Other options (ranked best → worst):")
                for i, alt in enumerate(all_alts, 2):
                    alt_dim   = f"{alt['dim_score']:.0%}" if alt.get("dim_score") else "—"
                    alt_stock = float(alt.get("total_closing_kg") or 0)
                    alt_name  = (alt.get("item_name") or "")[:40]
                    lines.append(
                        f"     {i}. {alt_name:<40} | Dim: {alt_dim:>4} | Stock: {alt_stock:>10,.2f} kg"
                    )

        lines.append("")
        if result["all_materials_available"]:
            lines.append("✅ All materials available — order can proceed.")
        else:
            lines.append("❌ ORDER CANNOT PROCEED:")
            if result["missing_materials"]:
                lines.append("  No stock / no match:")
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

        uncertain    = [mat for mat in result["materials"] if mat["match_tier"] > 1 and mat["matched_item_name"]]
        nearest_only = [mat for mat in result["materials"] if mat["match_tier"] == 2 and mat.get("dim_score", 0) == 0.0 and mat["matched_item_name"]]
        if nearest_only:
            lines.append("")
            lines.append(
                "⚠️  T2~ = nearest available dimensions (outside tolerance) — "
                "no exact match found. Must verify with store before use."
            )
        elif uncertain:
            lines.append("")
            lines.append(
                "⚠️  T2⚠/T3⚠ = matched by keyword/category. "
                "Please verify matched stock items with the store before confirming."
            )

        return "\n".join(lines)

    @tool
    def find_stock_material(
        query: str,
        width: float = None,
        height: float = None,
        gsm: float = None,
    ) -> str:
        """
        Directly search stock_p3 for a raw material by name or keyword.
        Use when the user asks about a specific material in PT-3 stock,
        or to verify what stock exists for a material type — including the
        fallback case where find_stock_groups_pt3 couldn't resolve a category
        for a BOM material name (e.g. "WTL", "CMP") and you still have
        width/height/gsm from get_product_bom_pt3 to rank against. ALWAYS
        pass those dims when you have them, even for this direct-search
        tool — without them results are ordered by text match/stock quantity
        only, not by how close the item actually is to the needed size.

        Args:
            query: material name or keyword to search
            width: BOM material width in inches (from get_product_bom_pt3), if known
            height: BOM material height in inches (from get_product_bom_pt3), if known
            gsm: BOM material GSM (from get_product_bom_pt3), if known
        """
        from database import get_engine
        results = search_stock_p3_direct(get_engine(), query, width, height, gsm)
        if not results:
            return f"No PT-3 stock items found matching '{query}'."

        has_dims = any([width, height, gsm])
        dim_note = f" (ranked by closeness to {width}x{height} inches, GSM {gsm})" if has_dims else ""
        lines = [f"PT-3 Stock search for '{query}'{dim_note}:\n"]
        lines.append(f"{'Item Name':<40} {'Code':<12} {'Dim%':>6} {'Stock kg':>12} {'Group':<20}")
        lines.append("-" * 96)
        for r in results:
            dim_str = f"{r['dim_score']:.0%}" if r.get("dim_score") is not None else "—"
            lines.append(
                f"{(r['item_name'] or ''):<40} "
                f"{r['item_code']:<12} "
                f"{dim_str:>6} "
                f"{float(r['total_closing_kg'] or 0):>12,.2f} "
                f"{(r['item_group'] or ''):<20}"
            )
        lines.append("\nSource: stock_p3 (PT-3 Item Trial Balance)")
        return "\n".join(lines)

    @tool
    def find_stock_groups_pt3(
        material_name: str,
        width: float = None,
        height: float = None,
        gsm: float = None,
    ) -> str:
        """
        Step 1 of the group-first stock lookup. Resolves a BOM material's
        category and lists the distinct brands/item_groups stocked in that
        category (e.g. BOHI, BULLEHSHAH, POLO for "Board"). ALWAYS pass the
        width/height/gsm you already have from get_product_bom_pt3 for this
        material — the stock total shown per brand then reflects ONLY that
        brand's items near this size, not the brand's entire inventory
        (a brand with huge stock in an unrelated size should not look like
        the best option). If dims are omitted, totals fall back to every item
        in the brand regardless of size.

        Args:
            material_name: the BOM material label e.g. "DUPLEX BOARD IMPORTED"
            width: BOM material width in inches (from get_product_bom_pt3), if known
            height: BOM material height in inches (from get_product_bom_pt3), if known
            gsm: BOM material GSM (from get_product_bom_pt3), if known
        """
        from database import get_engine
        sub_cat, rows = get_item_groups_for_material_pt3(
            get_engine(), material_name, width, height, gsm
        )

        if not sub_cat:
            return (
                f"Could not resolve a stock category for '{material_name}'. "
                f"Try find_stock_material for a direct keyword search instead."
            )
        if not rows:
            dim_note = f" near {width}x{height} in, GSM {gsm}" if any([width, height, gsm]) else ""
            return f"No PT-3 stock found in the '{sub_cat}' category for '{material_name}'{dim_note}."

        dim_note = f" (showing stock near {width}x{height} inches, GSM {gsm} only)" if any([width, height, gsm]) else ""
        lines = [f"'{material_name}' → PT-3 category '{sub_cat}'{dim_note}. Brands with matching-size stock:\n"]
        lines.append(f"{'Group':<26} {'Items':>6} {'Stock kg':>12}")
        lines.append("-" * 46)
        for r in rows:
            lines.append(
                f"{(r['item_group'] or '(none)'):<26} "
                f"{r['n_items']:>6} "
                f"{float(r['total_closing_kg'] or 0):>12,.2f}"
            )
        lines.append("\nAsk the user which brand/group to match against, then call match_material_in_group "
                      "with the SAME width/height/gsm.")
        return "\n".join(lines)

    @tool
    def match_material_in_group(
        item_group: str,
        width: float = None,
        height: float = None,
        gsm: float = None,
    ) -> str:
        """
        Step 2 of the group-first stock lookup. Within ONE chosen item_group
        (brand) the user picked from find_stock_groups_pt3, ranks stock_p3
        items by closeness to the BOM material's dimensions. Returns
        near-exact matches first if any exist, otherwise the nearest
        available items in that brand — never empty just because nothing hit
        tolerance.

        Args:
            item_group: the brand the user selected, e.g. "BOHI"
            width: BOM material width in inches (from get_product_bom_pt3), if known
            height: BOM material height in inches (from get_product_bom_pt3), if known
            gsm: BOM material GSM (from get_product_bom_pt3), if known
        """
        from database import get_engine
        results = match_stock_p3_by_group_dimension(get_engine(), item_group, width, height, gsm)

        if not results:
            return f"No PT-3 stock items found for group '{item_group}'."

        lines = [f"PT-3 stock in '{item_group}', ranked by dimension match:\n"]
        lines.append(f"{'Item Name':<34} {'Code':<12} {'Dim%':>6} {'Stock kg':>12}")
        lines.append("-" * 70)
        for r in results:
            dim_str = f"{r['dim_score']:.0%}" if r.get("dim_score") else "—"
            lines.append(
                f"{(r['item_name'] or ''):<34} "
                f"{r['item_code']:<12} "
                f"{dim_str:>6} "
                f"{float(r['total_closing_kg'] or 0):>12,.2f}"
            )
        lines.append("\nSource: stock_p3 (PT-3 Item Trial Balance)")
        return "\n".join(lines)

    @tool
    def find_substitutes_pt3(
        material_name: str,
        width: float = None,
        height: float = None,
        gsm: float = None,
    ) -> str:
        """
        Find substitute raw materials in stock_p3 for an out-of-stock or
        insufficient PT-3 material, within the same sub_category. ALWAYS pass
        the width/height/gsm you already retrieved from get_product_bom_pt3
        for this material — without dims, results fall back to a plain
        stock-quantity sort with no size awareness, which can surface wildly
        oversized/undersized items as "substitutes". With dims given,
        near-size matches are ranked first.

        Args:
            material_name: the out-of-stock BOM material label e.g. "Bleach BOARD"
            width: BOM material width in inches (from get_product_bom_pt3), if known
            height: BOM material height in inches (from get_product_bom_pt3), if known
            gsm: BOM material GSM (from get_product_bom_pt3), if known
        """
        from database import get_engine
        original, subs = find_substitute_materials_pt3(get_engine(), material_name, width, height, gsm)

        if not subs:
            dim_note = f" near {width}x{height} in, GSM {gsm}" if any([width, height, gsm]) else ""
            return (
                f"No substitute materials found in PT-3 stock for '{material_name}'{dim_note}. "
                f"No similar items with available stock exist in stock_p3."
            )

        dim_note = f" (ranked by closeness to {width}x{height} inches, GSM {gsm})" if any([width, height, gsm]) else " (sorted by stock quantity — no dimensions given)"
        lines = [f"PT-3 substitutes for '{material_name}'{dim_note}:\n"]
        lines.append(f"{'Item Name':<40} {'Code':<12} {'Dim%':>6} {'Stock kg':>12} {'Category':<20}")
        lines.append("-" * 96)
        for s in subs:
            dim_str = f"{s['dim_score']:.0%}" if s.get("dim_score") is not None else "—"
            lines.append(
                f"{(s['item_name'] or ''):<40} "
                f"{s['item_code']:<12} "
                f"{dim_str:>6} "
                f"{float(s['total_closing_kg'] or 0):>12,.2f} "
                f"{(s.get('sub_category') or s.get('item_group') or ''):<20}"
            )
        lines.append("\n⚠️  Category matches only — confirm suitability with store before substituting.")
        return "\n".join(lines)

    @tool
    def draft_email(
        to_emails: str,
        cc_emails: str,
        subject: str,
        body: str,
    ) -> str:
        """
        Draft an email with PT-3 material availability results.
        NEVER send automatically — user confirms via Send button.

        Args:
            to_emails: comma-separated recipient email(s)
            cc_emails: comma-separated CC email(s), empty string if none
            subject: email subject
            body: email body — include the full availability check result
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

    return [
        search_product_pt3,
        get_product_bom_pt3,
        check_availability_pt3,
        find_stock_material,
        find_stock_groups_pt3,
        match_material_in_group,
        find_substitutes_pt3,
        draft_email,
    ]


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