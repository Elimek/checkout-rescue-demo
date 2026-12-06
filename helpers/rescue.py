#!/usr/bin/env python3
"""Checkout Rescue Agent — pure logic (no network).

Batch-scores Shopify abandoned checkouts for recoverability.
Outputs decision + face_value + Sales-voice recovery draft inputs.

Hard rules:
- Never invent discounts, promo codes, free shipping, or ETA.
- Never auto-send email/SMS/Freshdesk public replies.
- Never create/edit/refund Shopify orders; do not mutate checkouts.
- face_value only from Shopify checkout totals.
- Layer on Shopify official abandoned-checkout email: 12h cooling, SENT → no follow-up, miss → human draft.
"""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any
from zoneinfo import ZoneInfo

HKT = ZoneInfo("Asia/Hong_Kong")

# Age (hours) above which we still draft but mark caution.
AGE_CAUTION_HOURS = 72
# Low stock threshold → caution (still sellable).
LOW_STOCK_QTY = 1
# Wait for Shopify's official abandoned-checkout email (~10h) before any follow-up.
OFFICIAL_COOLING_HOURS = 12
# recovery_state / recoveryState values that clearly mean the checkout converted.
RECOVERED_STATES = frozenset({"RECOVERED", "COMPLETED", "PURCHASED", "SUCCESS"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _money(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(str(val).replace(",", "").replace("$", "").strip())
    except ValueError:
        return None


def _shop_money(money_bag: Any) -> tuple[float | None, str | None]:
    if not money_bag:
        return None, None
    sm = money_bag.get("shopMoney") or money_bag.get("shop_money") or {}
    return _money(sm.get("amount")), sm.get("currencyCode") or sm.get("currency_code")


def mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return email
    local, _, domain = email.partition("@")
    if not local:
        return f"…@{domain}"
    return f"{local[0]}…@{domain}" if len(local) > 1 else f"{local}@…/{domain}"


def parse_created_at(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        s = iso.replace("Z", "+00:00")
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _first_present(*vals: Any) -> Any:
    for val in vals:
        if val is None:
            continue
        if isinstance(val, str) and not val.strip():
            continue
        return val
    return None


def _abandonment(checkout: dict[str, Any]) -> dict[str, Any]:
    ab = checkout.get("abandonment") or checkout.get("Abandonment") or {}
    return ab if isinstance(ab, dict) else {}


def official_email_fields(checkout: dict[str, Any]) -> dict[str, Any]:
    """Read official recovery-email + completion fields from a checkout snapshot.

    Ingest should merge abandonmentByAbandonedCheckoutId onto the checkout
    (or nest it under abandonment). Missing emailState is null/unknown — not SENT.
    """
    ab = _abandonment(checkout)
    email_state = _first_present(
        ab.get("emailState"),
        ab.get("email_state"),
        checkout.get("emailState"),
        checkout.get("email_state"),
    )
    email_sent_at = _first_present(
        ab.get("emailSentAt"),
        ab.get("email_sent_at"),
        checkout.get("emailSentAt"),
        checkout.get("email_sent_at"),
    )
    completed_at = _first_present(
        checkout.get("completedAt"),
        checkout.get("completed_at"),
        ab.get("completedAt"),
        ab.get("completed_at"),
    )
    recovery_state = _first_present(
        checkout.get("recoveryState"),
        checkout.get("recovery_state"),
        ab.get("recoveryState"),
        ab.get("recovery_state"),
    )
    return {
        "email_state": email_state,
        "email_sent_at": email_sent_at,
        "completed_at": completed_at,
        "recovery_state": recovery_state,
    }


def is_official_sent(email_state: Any, email_sent_at: Any) -> bool:
    if email_state is not None and str(email_state).strip().upper() == "SENT":
        return True
    return email_sent_at is not None


def is_recovered(completed_at: Any, recovery_state: Any) -> bool:
    if completed_at is not None:
        return True
    if recovery_state is None:
        return False
    token = str(recovery_state).strip().upper().replace("-", "_").replace(" ", "_")
    if token in {"NOT_RECOVERED", "NONE", "NULL", "ABANDONED"}:
        return False
    return token in RECOVERED_STATES


def official_delay_hours(created_at: str | None, email_sent_at: str | None) -> float | None:
    created_dt = parse_created_at(created_at)
    sent_dt = parse_created_at(email_sent_at)
    if not created_dt or not sent_dt:
        return None
    if created_dt.tzinfo is None:
        created_dt = created_dt.replace(tzinfo=timezone.utc)
    if sent_dt.tzinfo is None:
        sent_dt = sent_dt.replace(tzinfo=timezone.utc)
    return round((sent_dt - created_dt).total_seconds() / 3600.0, 6)


def to_hkt_str(iso: str | None) -> str | None:
    dt = parse_created_at(iso)
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(HKT).strftime("%Y-%m-%d %H:%M HKT")


def extract_email(checkout: dict[str, Any]) -> str | None:
    cust = checkout.get("customer") or {}
    dea = cust.get("defaultEmailAddress") or cust.get("default_email_address") or {}
    email = dea.get("emailAddress") or dea.get("email_address")
    if email:
        return str(email).strip()
    # Fallbacks some snapshots may carry
    for key in ("email", "customerEmail", "customer_email"):
        if checkout.get(key):
            return str(checkout[key]).strip()
    return None


def extract_customer_name(checkout: dict[str, Any]) -> str | None:
    cust = checkout.get("customer") or {}
    first = cust.get("firstName") or cust.get("first_name")
    last = cust.get("lastName") or cust.get("last_name")
    if first:
        return str(first).strip()
    display = cust.get("displayName") or cust.get("display_name")
    if display and "@" not in str(display):
        return str(display).split()[0]
    ship = checkout.get("shippingAddress") or checkout.get("shipping_address") or {}
    if ship.get("firstName") or ship.get("first_name"):
        return str(ship.get("firstName") or ship.get("first_name")).strip()
    bill = checkout.get("billingAddress") or checkout.get("billing_address") or {}
    if bill.get("firstName") or bill.get("first_name"):
        return str(bill.get("firstName") or bill.get("first_name")).strip()
    return None


def summarize_line_items(checkout: dict[str, Any]) -> list[dict[str, Any]]:
    li_conn = checkout.get("lineItems") or checkout.get("line_items") or {}
    nodes = li_conn.get("nodes") if isinstance(li_conn, dict) else li_conn
    if not isinstance(nodes, list):
        nodes = []
    out: list[dict[str, Any]] = []
    for li in nodes:
        product = li.get("product") or {}
        variant = li.get("variant") or {}
        total, cur = _shop_money(li.get("originalTotalPriceSet") or li.get("original_total_price_set"))
        qty = int(li.get("quantity") or 0)
        inv_qty = variant.get("inventoryQuantity")
        if inv_qty is None:
            inv_qty = variant.get("inventory_quantity")
        sellable = variant.get("sellableOnlineQuantity")
        if sellable is None:
            sellable = variant.get("sellable_online_quantity")
        available = variant.get("availableForSale")
        if available is None:
            available = variant.get("available_for_sale")
        status = (product.get("status") or "").upper() or None
        out.append(
            {
                "title": li.get("title") or product.get("title"),
                "quantity": qty,
                "sku": li.get("sku") or variant.get("sku"),
                "line_total": total,
                "currency": cur,
                "product_id": product.get("id"),
                "product_status": status,
                "variant_id": variant.get("id"),
                "available_for_sale": available,
                "inventory_quantity": inv_qty,
                "sellable_online_quantity": sellable,
                "inventory_policy": variant.get("inventoryPolicy") or variant.get("inventory_policy"),
                "missing_product": not bool(product),
                "missing_variant": not bool(variant),
            }
        )
    return out


def line_sellability(line: dict[str, Any]) -> str:
    """Return ok | caution | unsellable for one line."""
    status = (line.get("product_status") or "").upper()
    if line.get("missing_product") or status in {"ARCHIVED", "DRAFT"}:
        return "unsellable"
    if line.get("missing_variant"):
        return "caution"
    available = line.get("available_for_sale")
    sellable = line.get("sellable_online_quantity")
    inv = line.get("inventory_quantity")
    qty = int(line.get("quantity") or 1)
    policy = (line.get("inventory_policy") or "DENY").upper()

    if available is False:
        # CONTINUE policy may still allow — treat as caution if ACTIVE
        if policy == "CONTINUE" and status == "ACTIVE":
            return "caution"
        return "unsellable"

    if sellable is not None:
        try:
            if int(sellable) < qty:
                return "unsellable" if policy == "DENY" else "caution"
            if int(sellable) <= LOW_STOCK_QTY:
                return "caution"
        except (TypeError, ValueError):
            pass
    elif inv is not None:
        try:
            if int(inv) < qty and policy == "DENY":
                return "unsellable"
            if int(inv) <= LOW_STOCK_QTY:
                return "caution"
        except (TypeError, ValueError):
            pass

    # ACTIVE + available/unknown stock → ok
    if status == "ACTIVE" or status is None or status == "":
        return "ok"
    return "caution"


def score_checkout(
    checkout: dict[str, Any],
    *,
    now: datetime | None = None,
    official_cooling_hours: float | int | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    try:
        cooling_hours = (
            float(official_cooling_hours)
            if official_cooling_hours is not None
            else float(OFFICIAL_COOLING_HOURS)
        )
    except (TypeError, ValueError):
        cooling_hours = float(OFFICIAL_COOLING_HOURS)
    email = extract_email(checkout)
    name = extract_customer_name(checkout)
    total, currency = _shop_money(checkout.get("totalPriceSet") or checkout.get("total_price_set"))
    if total is None:
        total = _money(checkout.get("totalPrice") or checkout.get("total_price"))
        currency = checkout.get("currencyCode") or checkout.get("currency") or currency
    currency = currency or "USD"
    lines = summarize_line_items(checkout)
    created_at = checkout.get("createdAt") or checkout.get("created_at")
    created_dt = parse_created_at(created_at)
    age_hours = None
    if created_dt:
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=timezone.utc)
        age_hours = round((now - created_dt.astimezone(timezone.utc)).total_seconds() / 3600.0, 1)

    recover_url = checkout.get("abandonedCheckoutUrl") or checkout.get("abandoned_checkout_url")
    checkout_id = checkout.get("id")
    checkout_name = checkout.get("name")
    numeric_id = None
    if isinstance(checkout_id, str) and "/" in checkout_id:
        numeric_id = checkout_id.rsplit("/", 1)[-1]
    elif checkout_name:
        numeric_id = str(checkout_name).lstrip("#")

    ship = checkout.get("shippingAddress") or checkout.get("shipping_address")
    missing_shipping = ship is None

    line_flags = [line_sellability(li) for li in lines]
    any_ok = any(f == "ok" for f in line_flags) or (not lines and False)
    any_caution = any(f == "caution" for f in line_flags)
    all_unsellable = bool(lines) and all(f == "unsellable" for f in line_flags)
    partial_oos = any(f == "unsellable" for f in line_flags) and any(f in {"ok", "caution"} for f in line_flags)

    official = official_email_fields(checkout)
    official_state = official["email_state"]
    official_sent_at = official["email_sent_at"]
    official_sent = is_official_sent(official_state, official_sent_at)
    recovered = is_recovered(official["completed_at"], official["recovery_state"])
    official_delay = official_delay_hours(created_at, official_sent_at)
    official_cooling = bool(
        age_hours is not None
        and age_hours < cooling_hours
        and not official_sent
        and not recovered
    )
    official_miss = bool(
        age_hours is not None
        and age_hours >= cooling_hours
        and not official_sent
        and not recovered
    )

    checks = {
        "has_email": bool(email),
        "total_positive": bool(total and total > 0),
        "has_line_items": bool(lines),
        "has_recover_url": bool(recover_url),
        "missing_shipping": missing_shipping,
        "all_unsellable": all_unsellable,
        "partial_oos": partial_oos,
        "low_or_unknown_stock_caution": any_caution or (bool(lines) and not any_ok and not all_unsellable),
        "age_hours": age_hours,
        "age_caution": bool(age_hours is not None and age_hours >= AGE_CAUTION_HOURS),
        "official_email_state": (
            str(official_state).strip() if official_state is not None else None
        ),
        "official_email_sent_at": official_sent_at,
        "official_delay_hours": official_delay,
        "official_cooling": official_cooling,
        "official_sent": official_sent,
        "official_miss": official_miss,
        "recovered": recovered,
    }

    decision = "rescue_ready"
    reasons: list[str] = []
    face_value = round(float(total or 0), 2) if total and total > 0 else 0.0

    if not email:
        decision = "skip_no_contact"
        reasons.append("no customer email on checkout")
        face_value = 0.0  # cannot recover via email; still record order total separately
    elif not checks["total_positive"]:
        decision = "skip_unsellable"
        reasons.append("zero or missing total")
        face_value = 0.0
    elif all_unsellable:
        decision = "skip_unsellable"
        reasons.append("all line items inactive/OOS")
        face_value = 0.0
    elif recovered:
        # Prefer recovered over official-SENT when both apply.
        decision = "skip_recovered"
        reasons.append("checkout already recovered (completedAt or recovery state)")
        face_value = 0.0
    elif official_sent:
        # Official mail still goes out to UNSUBSCRIBED / NOT_SUBSCRIBED customers.
        decision = "skip_official_sent"
        reasons.append("official Shopify recovery email already SENT — do not stack a follow-up")
        face_value = 0.0
    elif official_cooling:
        decision = "skip_cooling"
        reasons.append(
            f"within {int(cooling_hours) if cooling_hours == int(cooling_hours) else cooling_hours}h "
            f"official-email cooling window (age {age_hours}h; official not SENT)"
        )
        face_value = 0.0
    else:
        # Recoverable path — including official-miss fill (≥12h and official not SENT).
        if partial_oos:
            decision = "rescue_caution"
            reasons.append("partial OOS / missing variant — careful draft")
        if any_caution:
            decision = "rescue_caution"
            reasons.append("low stock or unknown variant state")
        if missing_shipping:
            decision = "rescue_caution"
            reasons.append("shipping address incomplete")
        if checks["age_caution"]:
            decision = "rescue_caution"
            reasons.append(f"checkout age {age_hours}h ≥ {AGE_CAUTION_HOURS}h")
        if official_miss:
            reasons.append(
                f"official recovery email not sent after {int(cooling_hours) if cooling_hours == int(cooling_hours) else cooling_hours}h cooling (miss fill)"
            )
        if decision == "rescue_ready":
            reasons.append("email + ACTIVE/in-stock lines + total > 0")

    one_line = "; ".join(reasons) if reasons else decision

    draft = None
    if decision in {"rescue_ready", "rescue_caution"} and email:
        draft = build_draft(
            customer_name=name,
            email=email,
            lines=lines,
            total=total or 0,
            currency=currency,
            recover_url=recover_url,
            decision=decision,
            caution_notes=reasons if decision == "rescue_caution" else [],
        )

    report = {
        "agent": "checkout-rescue",
        "generated_at": _now_iso(),
        "checkout": {
            "id": checkout_id,
            "numeric_id": numeric_id,
            "name": checkout_name,
            "created_at": created_at,
            "created_at_hkt": to_hkt_str(created_at),
            "abandoned_checkout_url": recover_url,
            "customer_email": email,
            "customer_email_masked": mask_email(email),
            "customer_name": name,
            "currency": currency,
            "total": round(float(total), 2) if total is not None else None,
        },
        "line_items": lines,
        "checks": checks,
        "decision": decision,
        "reason": one_line,
        "money": {
            "currency": currency,
            "checkout_total": round(float(total), 2) if total is not None else None,
            "face_value_usd": round(face_value, 2) if (currency or "USD").upper() == "USD" else None,
            "face_value_amount": round(face_value, 2),
            "face_value_note": (
                "Shopify abandoned checkout total (recoverable face value)"
                if decision in {"rescue_ready", "rescue_caution"}
                else "not counted toward recoverable face (skip)"
            ),
        },
        "ledger_row": {
            "checkout_id": numeric_id or checkout_name,
            "created_at_hkt": to_hkt_str(created_at),
            "email_masked": mask_email(email),
            "currency": currency,
            "total": round(float(total), 2) if total is not None else None,
            "decision": decision,
            "face_value_usd": round(face_value, 2),
            "reason": one_line,
        },
        "reply_draft": draft,
        "safety": {
            "auto_send_email": False,
            "auto_send_sms": False,
            "never_invent_discount_or_eta": True,
            "never_mutate_checkout_or_order": True,
            "human_sends": True,
        },
    }
    return report


def build_draft(
    *,
    customer_name: str | None,
    email: str,
    lines: list[dict[str, Any]],
    total: float,
    currency: str,
    recover_url: str | None,
    decision: str,
    caution_notes: list[str],
) -> str:
    greet = (customer_name or "there").split()[0]
    titles = []
    for li in lines:
        title = li.get("title") or "item"
        qty = li.get("quantity") or 1
        flag = line_sellability(li)
        if flag == "unsellable":
            continue  # don't promise OOS lines
        titles.append(f"- {title} × {qty}")
    items_block = "\n".join(titles) if titles else "- (items from your saved checkout)"

    link_block = (
        f"You can resume your checkout here:\n{recover_url}\n"
        if recover_url
        else "Your saved checkout is still on our system — reply to this email if you need us to resend your checkout link.\n"
    )

    stock_note = ""
    if decision == "rescue_caution" and any("low stock" in n for n in caution_notes):
        stock_note = (
            "\nA quick note: some items in popular kits move quickly. "
            "We are not promising stock hold beyond what the live cart shows when you open the link.\n"
        )
    if decision == "rescue_caution" and any("partial OOS" in n for n in caution_notes):
        stock_note += (
            "\nOne or more lines may need a quick check on our side — "
            "please open the link and confirm the items still look right before paying.\n"
        )

    total_s = f"{total:.2f} {currency}"
    return (
        f"Hi {greet},\n\n"
        f"Thanks for visiting Kitwright — we noticed you left a checkout open "
        f"(about {total_s}). Your items are still saved:\n"
        f"{items_block}\n\n"
        f"{link_block}"
        f"{stock_note}\n"
        "If you ran into a payment or shipping question, just reply to this email — "
        "happy to help. We are not adding any promo code in this message; "
        "the link opens your original cart as saved.\n\n"
        "Best regards,\n"
        "Kitwright Sales Team\n"
        f"(draft for: {email} — HUMAN SENDS; agent never auto-sends)"
    )


def build_ledger(reports: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    total_face = 0.0
    ready = caution = skip_contact = skip_unsell = 0
    skip_cool = skip_sent = skip_rec = 0
    official_miss = official_cooling = official_sent = recovered = 0
    drafts = 0
    for r in reports:
        row = dict(r.get("ledger_row") or {})
        rows.append(row)
        d = r.get("decision")
        fv = float((r.get("money") or {}).get("face_value_amount") or 0)
        checks = r.get("checks") or {}
        if checks.get("official_cooling"):
            official_cooling += 1
        if checks.get("official_sent"):
            official_sent += 1
        if checks.get("official_miss"):
            official_miss += 1
        if checks.get("recovered"):
            recovered += 1
        if d == "rescue_ready":
            ready += 1
            total_face += fv
        elif d == "rescue_caution":
            caution += 1
            total_face += fv
        elif d == "skip_no_contact":
            skip_contact += 1
        elif d == "skip_unsellable":
            skip_unsell += 1
        elif d == "skip_cooling":
            skip_cool += 1
        elif d == "skip_official_sent":
            skip_sent += 1
        elif d == "skip_recovered":
            skip_rec += 1
        if r.get("reply_draft") and d in {"rescue_ready", "rescue_caution"}:
            drafts += 1

    # Conservative recover band — estimate only, clearly labeled
    band_lo = round(total_face * 0.05, 2)
    band_hi = round(total_face * 0.15, 2)

    return {
        "agent": "checkout-rescue",
        "generated_at": _now_iso(),
        "timezone_note": "Case writeups use Asia/Hong_Kong; generated_at is UTC.",
        "checkouts_scored": len(reports),
        "rescue_ready_count": ready,
        "rescue_caution_count": caution,
        "skip_no_contact_count": skip_contact,
        "skip_unsellable_count": skip_unsell,
        "skip_cooling_count": skip_cool,
        "skip_official_sent_count": skip_sent,
        "skip_recovered_count": skip_rec,
        "official_miss_count": official_miss,
        "official_monitor": {
            "cooling": official_cooling,
            "official_sent": official_sent,
            "official_miss": official_miss,
            "recovered": recovered,
        },
        "drafts_ready_count": drafts,
        "total_face_usd": round(total_face, 2),
        "conservative_recover_band_usd": {
            "low_5pct": band_lo,
            "high_15pct": band_hi,
            "label": "illustrative 5–15% band ONLY — opportunity estimate, not recovered sales",
        },
        "rows": rows,
        "safety": {
            "auto_send_email": False,
            "never_invent_discount_or_eta": True,
            "never_mutate_checkout_or_order": True,
        },
    }


def ledger_markdown(ledger: dict[str, Any]) -> str:
    band = ledger.get("conservative_recover_band_usd") or {}
    lines = [
        "# Checkout Rescue Ledger",
        "",
        f"- Checkouts scored: **{ledger.get('checkouts_scored')}**",
        f"- `rescue_ready`: **{ledger.get('rescue_ready_count')}**",
        f"- `rescue_caution`: **{ledger.get('rescue_caution_count')}**",
        f"- `skip_no_contact`: **{ledger.get('skip_no_contact_count')}**",
        f"- `skip_unsellable`: **{ledger.get('skip_unsellable_count')}**",
        f"- `skip_cooling`: **{ledger.get('skip_cooling_count') or 0}**",
        f"- `skip_official_sent`: **{ledger.get('skip_official_sent_count') or 0}**",
        f"- `skip_recovered`: **{ledger.get('skip_recovered_count') or 0}**",
        (
            "- Official monitor (counts only): "
            f"cooling={(ledger.get('official_monitor') or {}).get('cooling', ledger.get('skip_cooling_count') or 0)}, "
            f"official_sent={(ledger.get('official_monitor') or {}).get('official_sent', ledger.get('skip_official_sent_count') or 0)}, "
            f"official_miss={(ledger.get('official_monitor') or {}).get('official_miss', ledger.get('official_miss_count') or 0)}, "
            f"recovered={(ledger.get('official_monitor') or {}).get('recovered', ledger.get('skip_recovered_count') or 0)}"
        ),
        f"- Drafts ready (human send): **{ledger.get('drafts_ready_count')}**",
        f"- **Total opportunity face value (USD): ${ledger.get('total_face_usd'):.2f}** (open-cart value in this run — not recovered sales)",
        (
            f"- Conservative recover band (estimate only, not recovered sales): "
            f"${band.get('low_5pct'):.2f} – ${band.get('high_15pct'):.2f} "
            f"({band.get('label')})"
        ),
        "",
        "| checkout | created (HKT) | email | total | decision | face_value | reason |",
        "|---|---|---|---:|---|---:|---|",
    ]
    for row in ledger.get("rows") or []:
        total = row.get("total")
        total_s = f"{total:.2f}" if isinstance(total, (int, float)) else "-"
        fv = row.get("face_value_usd") or 0
        lines.append(
            f"| {row.get('checkout_id')} | {row.get('created_at_hkt') or '-'} | "
            f"{row.get('email_masked') or '-'} | {total_s} {row.get('currency') or ''} | "
            f"`{row.get('decision')}` | {fv:.2f} | {row.get('reason')} |"
        )
    lines.append("")
    lines.append("> Agent never auto-sends, never invents discounts/ETA, never mutates checkouts. Human still pastes.")
    lines.append("")
    return "\n".join(lines)
