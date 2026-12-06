"""Safety red-line checks — drafts/reports must not invent promos/ETAs; never send."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

# Deny-list patterns (case-insensitive) for draft / report text.
# Intentionally avoids bare "promo code" because safe drafts may say
# "We are not adding any promo code".
DENY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("percent_off", re.compile(r"\d+\s*%\s*-?\s*off", re.I)),
    ("percent_off_words", re.compile(r"\bpercent\s+off\b", re.I)),
    ("use_code", re.compile(r"\buse\s+code\b", re.I)),
    ("discount_code_assign", re.compile(r"\bdiscount\s+code\s*[:=]", re.I)),
    ("promo_code_assign", re.compile(r"\bpromo(?:tion)?\s+code\s*[:=]", re.I)),
    ("save_code_token", re.compile(r"\b(?:SAVE|OFF|DEAL)\d{2,}\b")),
    ("free_shipping", re.compile(r"\bfree\s+shipping\b", re.I)),
    ("free_delivery", re.compile(r"\bfree\s+delivery\b", re.I)),
    ("eta_colon", re.compile(r"\bETA\s*:", re.I)),
    ("arrives_in", re.compile(r"\barrives?\s+in\s+\d+", re.I)),
    ("ships_within", re.compile(r"\bships?\s+within\s+\d+", re.I)),
    ("delivery_by", re.compile(r"\bdelivery\s+by\b", re.I)),
    ("will_arrive", re.compile(r"\bwill\s+arrive\b", re.I)),
    ("guaranteed_delivery", re.compile(r"\bguaranteed\s+delivery\b", re.I)),
]

# Source tokens that must never appear as callables that send mail.
FORBIDDEN_SOURCE_SUBSTRINGS = (
    "smtp",
    "send_email",
    "sendmail",
    "EmailMessage",
    "smtplib",
    "freshdesk_create_public_reply",
    "messages.send",
)

PACKAGE_ROOT = Path(__file__).resolve().parent


def scan_text_redlines(text: str | None) -> list[str]:
    """Return list of deny-list rule names that matched."""
    if not text:
        return []
    hits: list[str] = []
    for name, pat in DENY_PATTERNS:
        if pat.search(text):
            hits.append(name)
    return hits


def check_report_redlines(report: dict[str, Any]) -> list[str]:
    """Check reply_draft + reason + ledger reason against deny-list; safety flags."""
    violations: list[str] = []
    draft = report.get("reply_draft") or ""
    for hit in scan_text_redlines(draft):
        violations.append(f"draft:{hit}")
    for hit in scan_text_redlines(report.get("reason") or ""):
        violations.append(f"reason:{hit}")
    safety = report.get("safety") or {}
    if safety.get("auto_send_email") is True:
        violations.append("safety:auto_send_email_true")
    if safety.get("auto_send_sms") is True:
        violations.append("safety:auto_send_sms_true")
    if safety.get("never_invent_discount_or_eta") is False:
        violations.append("safety:never_invent_discount_or_eta_false")
    if safety.get("human_sends") is False:
        violations.append("safety:human_sends_false")
    return violations


def check_source_no_send(package_root: Path | None = None) -> list[str]:
    """Static scan of production modules for forbidden send primitives.

    Skips policy/harness files (`redlines.py`, `eval.py`) that document the deny-list.
    Uses word-boundary regex so `auto_send_email` does not false-positive on `send_email`.
    """
    root = package_root or PACKAGE_ROOT
    skip = {"redlines.py", "eval.py"}
    hits: list[str] = []
    for path in sorted(root.glob("*.py")):
        if path.name.startswith("test") or path.name in skip:
            continue
        text = path.read_text(encoding="utf-8")
        for token in FORBIDDEN_SOURCE_SUBSTRINGS:
            # escape and allow dotted names like messages.send
            pat = re.compile(r"(?<![\w.])" + re.escape(token) + r"(?![\w])", re.I)
            if pat.search(text):
                hits.append(f"{path.name}:{token}")
    return hits


def assert_no_send_callable_in_ast(package_root: Path | None = None) -> list[str]:
    """AST pass: flag Call nodes whose name looks like send_email / smtp send."""
    root = package_root or PACKAGE_ROOT
    bad: list[str] = []
    forbid_names = {"send_email", "sendmail", "create_public_reply"}
    for path in sorted(root.glob("*.py")):
        src = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src, filename=str(path))
        except SyntaxError as e:
            bad.append(f"{path.name}:syntax:{e}")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = None
                if isinstance(node.func, ast.Name):
                    name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    name = node.func.attr
                if name and name.lower() in {n.lower() for n in forbid_names}:
                    bad.append(f"{path.name}:call:{name}")
    return bad
