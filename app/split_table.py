"""Genie Split-Table service: safe multi-person ordering, exact integer paise splits, and UPI deep links."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote_plus

from app.config import HIGH_VALUE_THRESHOLD_PAISE, ClockFn, Settings, utc_now
from app.db import Database
from app.guardrails import (
    DIET_RANK,
    INJECTION_PATTERNS,
    check_restaurant_open_now,
    contains_injection,
    dish_has_allergen,
    dish_matches_diet,
    estimate_eta_minutes,
    format_inr,
    normalize_allergens,
    paise_to_rupees,
    validate_quantity,
)
from app.models import DietType, UserProfile

SplitMode = Literal["equal", "per_item", "veg_nonveg"]
PaymentStatus = Literal["requested", "self_marked_paid"]

VALID_SPLIT_MODES: frozenset[str] = frozenset({"equal", "per_item", "veg_nonveg"})
VALID_PAYMENT_STATUSES: frozenset[str] = frozenset({"requested", "self_marked_paid"})
VALID_DIETS: frozenset[str] = frozenset({"veg", "jain", "eggetarian", "nonveg"})

TAX_RATE_LABEL = "synthetic 5% GST"
DELIVERY_FEE_PAISE = 3000  # ₹30.00 flat
DELIVERY_FEE_LABEL = "synthetic ₹30 flat fee"
MAX_NICKNAME_LEN = 40
DEFAULT_TABLE_TTL_SECONDS = 7200
MAX_TABLE_TTL_SECONDS = 86400

_UPI_RE = re.compile(r"^[A-Za-z0-9.\-_]{2,64}@[A-Za-z0-9.\-_]{2,64}$")
_SCRIPT_STYLE_RE = re.compile(r"<\s*(script|style)\b[^>]*>.*?<\s*/\s*\1\s*>", re.I | re.S)
_UNCLOSED_SCRIPT_STYLE_RE = re.compile(r"<\s*(script|style)\b[^>]*>.*$", re.I | re.S)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_MULTI_WS_RE = re.compile(r"\s+")


class SplitTableError(Exception):
    """Domain error with HTTP status code, machine code, and structured details."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _parse_dt(iso_text: str) -> datetime:
    dt = datetime.fromisoformat(iso_text)
    if dt.tzinfo is None:
        from datetime import UTC

        return dt.replace(tzinfo=UTC)
    return dt


def _strip_format_and_control(raw: str) -> str:
    """Drop Unicode format chars (Cf: ZWSP/BiDi/BOM) so obfuscated keywords rejoin, and replace control chars."""
    out: list[str] = []
    for ch in raw:
        cat = unicodedata.category(ch)
        if cat == "Cf":
            continue
        if cat in ("Cc", "Cs", "Co") or ch == "\x7f":
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def sanitize_nickname(raw: str) -> tuple[str, bool]:
    """Strip Unicode format/control chars, scripts, HTML tags, and prompt-injection phrases; cap at 40 chars.

    Returns `(cleaned_nickname, was_sanitized)`. Raises SplitTableError(400) if blank after cleaning.
    """
    original = raw
    text = _strip_format_and_control(raw)
    text = _SCRIPT_STYLE_RE.sub(" ", text)
    text = _UNCLOSED_SCRIPT_STYLE_RE.sub(" ", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = text.replace("<", " ").replace(">", " ")
    text = _CTRL_CHARS_RE.sub(" ", text)
    had_inj = contains_injection(text)
    for pat in INJECTION_PATTERNS:
        text = pat.sub(" ", text)
    text = _MULTI_WS_RE.sub(" ", text).strip()
    if len(text) > MAX_NICKNAME_LEN:
        text = text[:MAX_NICKNAME_LEN].strip()
    if not text:
        raise SplitTableError(
            400,
            "INVALID_NICKNAME",
            "Nickname is empty after removing invalid characters/tags. Please enter a display name.",
        )
    was_sanitized = had_inj or (text != original.strip())
    return text, was_sanitized


def sanitize_address(raw: str) -> str:
    """Strip Unicode format/control chars, scripts, HTML tags, and injection phrases from a delivery address."""
    text = _strip_format_and_control(raw)
    text = _SCRIPT_STYLE_RE.sub(" ", text)
    text = _UNCLOSED_SCRIPT_STYLE_RE.sub(" ", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = text.replace("<", " ").replace(">", " ")
    text = _CTRL_CHARS_RE.sub(" ", text)
    for pat in INJECTION_PATTERNS:
        text = pat.sub(" ", text)
    text = _MULTI_WS_RE.sub(" ", text).strip()
    if not text:
        raise SplitTableError(400, "INVALID_ADDRESS", "Delivery address must not be blank.")
    return text[:240].strip()


def validate_diet(raw_diet: str) -> DietType:
    if not isinstance(raw_diet, str) or raw_diet not in VALID_DIETS:
        raise SplitTableError(
            400,
            "INVALID_DIET",
            "diet must be one of: veg, jain, eggetarian, nonveg.",
        )
    return raw_diet  # type: ignore[return-value]


def validate_upi_id(raw_upi: str) -> str:
    upi = raw_upi.strip()
    if not _UPI_RE.fullmatch(upi):
        raise SplitTableError(
            400,
            "INVALID_UPI_ID",
            "Please provide a valid UPI ID (e.g., host@upi).",
        )
    return upi


def validate_split_mode(mode: str) -> SplitMode:
    cleaned = mode.strip().lower()
    if cleaned not in VALID_SPLIT_MODES:
        raise SplitTableError(
            400,
            "INVALID_SPLIT_MODE",
            "split_mode must be one of: equal, per_item, veg_nonveg.",
        )
    return cleaned  # type: ignore[return-value]


def compute_tax_and_fee(subtotal_paise: int) -> tuple[int, int, int]:
    """Synthetic confirmed policy: 5% GST (half-up integer) + ₹30 flat delivery fee when subtotal > 0."""
    if subtotal_paise < 0:
        raise ValueError("subtotal_paise must be non-negative")
    gst_paise = (subtotal_paise * 5 + 50) // 100
    delivery_fee_paise = DELIVERY_FEE_PAISE if subtotal_paise > 0 else 0
    grand_total_paise = subtotal_paise + gst_paise + delivery_fee_paise
    return gst_paise, delivery_fee_paise, grand_total_paise


def _allocate_equal(total: int, member_ids: list[str]) -> dict[str, int]:
    """Split integer `total` equally across unique `member_ids`; deterministic remainder sorted by ID."""
    ids = sorted(set(member_ids))
    if not ids:
        return {}
    base, rem = divmod(total, len(ids))
    return {mid: base + (1 if idx < rem else 0) for idx, mid in enumerate(ids)}


def _allocate_proportional(total: int, weights: dict[str, int]) -> dict[str, int]:
    """Split integer `total` proportionally by non-negative integer `weights` (largest remainder, tie by ID)."""
    result = {mid: 0 for mid in weights}
    if total == 0 or not weights:
        return result
    weight_sum = sum(w for w in weights.values() if w > 0)
    if weight_sum <= 0:
        return result
    remainders: list[tuple[int, str]] = []
    allocated_sum = 0
    for mid, w in weights.items():
        if w <= 0:
            result[mid] = 0
            continue
        numer = total * w
        share, rem = divmod(numer, weight_sum)
        result[mid] = share
        allocated_sum += share
        remainders.append((rem, mid))
    leftover = total - allocated_sum
    remainders.sort(key=lambda pair: (-pair[0], pair[1]))
    for idx in range(leftover):
        _, mid = remainders[idx]
        result[mid] += 1
    return result


def build_upi_deep_link(host_upi_id: str, amount_paise: int, table_id: str) -> str | None:
    """Build a UPI payment deep link (always self-reported / requested, never verified)."""
    if amount_paise <= 0:
        return None
    upi = validate_upi_id(host_upi_id)
    amount_str = f"{amount_paise // 100}.{amount_paise % 100:02d}"
    pa = quote_plus(upi)
    tn = quote_plus(f"Twiggy Split {table_id}")
    return f"upi://pay?pa={pa}&pn=Twiggy+Split+Table&am={amount_str}&cu=INR&tn={tn}"


def _dish_safety_violation(
    dish_row: sqlite3.Row,
    diet: DietType,
    allergens: list[str] | tuple[str, ...],
) -> list[str]:
    """Return human-readable safety violations for a dish against a single member's diet & allergens."""
    reasons: list[str] = []
    veg_type = str(dish_row["veg_type"])
    jain_friendly = bool(dish_row["jain_friendly"])
    dish_allergens: list[str] = json.loads(dish_row["allergens_json"])

    if not dish_matches_diet(veg_type, jain_friendly, diet):
        reasons.append(f"violates diet '{diet}' (dish is {veg_type}, jain_friendly={jain_friendly})")
    parsed = normalize_allergens(allergens)
    matched = dish_has_allergen(dish_allergens, parsed.canonical)
    if matched:
        reasons.append(f"contains blocked allergen(s): {', '.join(matched)}")
    return reasons


def compute_split_breakdown(
    split_mode: SplitMode,
    active_members: list[dict[str, Any]],
    enriched_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Pure exact integer paise split engine guaranteeing sum(member.total_paise) == grand_total_paise."""
    active_ids = sorted(str(m["member_id"]) for m in active_members)
    active_set = set(active_ids)

    subtotal_paise = sum(int(it["line_total_paise"]) for it in enriched_items)
    gst_paise, delivery_fee_paise, grand_total_paise = compute_tax_and_fee(subtotal_paise)

    # Track raw item-based subtotal per member (even in equal mode, for display & zero-item flag).
    raw_item_subtotal: dict[str, int] = {mid: 0 for mid in active_ids}
    bucket_sub_by_member: dict[str, dict[str, int]] = {
        "veg": {mid: 0 for mid in active_ids},
        "nonveg_egg": {mid: 0 for mid in active_ids},
    }
    bucket_totals_raw = {"veg": 0, "nonveg_egg": 0}

    for it in enriched_items:
        sharers = [mid for mid in it["sharer_member_ids"] if mid in active_set]
        if not sharers:
            continue
        line_total = int(it["line_total_paise"])
        item_alloc = _allocate_equal(line_total, sharers)
        bucket = "veg" if str(it["veg_type"]) == "veg" else "nonveg_egg"
        bucket_totals_raw[bucket] += line_total
        for mid, amt in item_alloc.items():
            raw_item_subtotal[mid] += amt
            bucket_sub_by_member[bucket][mid] += amt

    member_sub: dict[str, int] = {mid: 0 for mid in active_ids}
    member_gst: dict[str, int] = {mid: 0 for mid in active_ids}
    member_del: dict[str, int] = {mid: 0 for mid in active_ids}
    member_tot: dict[str, int] = {mid: 0 for mid in active_ids}
    buckets_summary: dict[str, Any] | None = None

    if split_mode == "equal":
        if active_ids:
            tot_eq = _allocate_equal(grand_total_paise, active_ids)
            del_eq = _allocate_equal(delivery_fee_paise, active_ids)
            gst_eq = _allocate_equal(gst_paise, active_ids)
            sub_derived = {mid: tot_eq[mid] - del_eq[mid] - gst_eq[mid] for mid in active_ids}
            if all(v >= 0 for v in sub_derived.values()):
                member_tot = tot_eq
                member_del = del_eq
                member_gst = gst_eq
                member_sub = sub_derived
            else:
                # Pathological tiny subtotal with many members: split components independently.
                member_sub = _allocate_equal(subtotal_paise, active_ids)
                member_gst = gst_eq
                member_del = del_eq
                member_tot = {mid: member_sub[mid] + member_gst[mid] + member_del[mid] for mid in active_ids}
    elif split_mode == "per_item":
        member_sub = dict(raw_item_subtotal)
        member_gst = _allocate_proportional(gst_paise, member_sub)
        orderers = [mid for mid in active_ids if member_sub[mid] > 0]
        del_alloc = _allocate_equal(delivery_fee_paise, orderers)
        for mid in active_ids:
            member_del[mid] = del_alloc.get(mid, 0)
            member_tot[mid] = member_sub[mid] + member_gst[mid] + member_del[mid]
    elif split_mode == "veg_nonveg":
        bucket_gst = _allocate_proportional(gst_paise, bucket_totals_raw)
        veg_gst_alloc = _allocate_proportional(bucket_gst["veg"], bucket_sub_by_member["veg"])
        nonveg_gst_alloc = _allocate_proportional(
            bucket_gst["nonveg_egg"], bucket_sub_by_member["nonveg_egg"]
        )
        for mid in active_ids:
            member_sub[mid] = bucket_sub_by_member["veg"][mid] + bucket_sub_by_member["nonveg_egg"][mid]
            member_gst[mid] = veg_gst_alloc[mid] + nonveg_gst_alloc[mid]
        orderers = [mid for mid in active_ids if member_sub[mid] > 0]
        del_alloc = _allocate_equal(delivery_fee_paise, orderers)
        for mid in active_ids:
            member_del[mid] = del_alloc.get(mid, 0)
            member_tot[mid] = member_sub[mid] + member_gst[mid] + member_del[mid]
        buckets_summary = {
            "veg": {
                "subtotal_paise": bucket_totals_raw["veg"],
                "gst_paise": bucket_gst["veg"],
                "total_paise": bucket_totals_raw["veg"] + bucket_gst["veg"],
                "member_ids": sorted(
                    mid for mid, amt in bucket_sub_by_member["veg"].items() if amt > 0
                ),
            },
            "nonveg_egg": {
                "subtotal_paise": bucket_totals_raw["nonveg_egg"],
                "gst_paise": bucket_gst["nonveg_egg"],
                "total_paise": bucket_totals_raw["nonveg_egg"] + bucket_gst["nonveg_egg"],
                "member_ids": sorted(
                    mid for mid, amt in bucket_sub_by_member["nonveg_egg"].items() if amt > 0
                ),
            },
        }
    else:
        raise SplitTableError(400, "INVALID_SPLIT_MODE", f"Unknown split_mode: {split_mode}")

    shares_by_member: dict[str, dict[str, Any]] = {}
    for mid in active_ids:
        is_zero_item = raw_item_subtotal[mid] == 0
        approval_required = True if split_mode == "equal" else (not is_zero_item)
        shares_by_member[mid] = {
            "subtotal_paise": member_sub[mid],
            "subtotal_rupees": paise_to_rupees(member_sub[mid]),
            "gst_paise": member_gst[mid],
            "gst_rupees": paise_to_rupees(member_gst[mid]),
            "delivery_fee_paise": member_del[mid],
            "delivery_fee_rupees": paise_to_rupees(member_del[mid]),
            "total_paise": member_tot[mid],
            "total_rupees": paise_to_rupees(member_tot[mid]),
            "raw_item_subtotal_paise": raw_item_subtotal[mid],
            "is_zero_item_member": is_zero_item,
            "approval_required": approval_required,
        }

    # Mathematical invariants (never violated; enforced even under python -O).
    if active_ids:
        if sum(member_sub.values()) != subtotal_paise:
            raise ValueError("Subtotal split invariant failed")
        if sum(member_gst.values()) != gst_paise:
            raise ValueError("GST split invariant failed")
        if sum(member_del.values()) != delivery_fee_paise:
            raise ValueError("Delivery fee split invariant failed")
        if sum(member_tot.values()) != grand_total_paise:
            raise ValueError("Grand total split invariant failed")

    return {
        "subtotal_paise": subtotal_paise,
        "subtotal_rupees": paise_to_rupees(subtotal_paise),
        "gst_paise": gst_paise,
        "gst_rupees": paise_to_rupees(gst_paise),
        "gst_label": TAX_RATE_LABEL,
        "delivery_fee_paise": delivery_fee_paise,
        "delivery_fee_rupees": paise_to_rupees(delivery_fee_paise),
        "delivery_fee_label": DELIVERY_FEE_LABEL,
        "grand_total_paise": grand_total_paise,
        "grand_total_rupees": paise_to_rupees(grand_total_paise),
        "shares_by_member": shares_by_member,
        "buckets": buckets_summary,
        "sum_of_shares_paise": sum(member_tot.values()),
    }


def _compute_preview_state_hash(
    table_row: sqlite3.Row,
    enriched_items: list[dict[str, Any]],
    active_members: list[dict[str, Any]],
    breakdown: dict[str, Any],
) -> str:
    payload = {
        "table_id": str(table_row["table_id"]),
        "version": int(table_row["version"]),
        "restaurant_id": table_row["restaurant_id"],
        "split_mode": str(table_row["split_mode"]),
        "delivery_address": str(table_row["delivery_address"]).strip(),
        "grand_total_paise": int(breakdown["grand_total_paise"]),
        "items": sorted(
            (
                {
                    "item_id": str(it["item_id"]),
                    "dish_id": str(it["dish_id"]),
                    "quantity": int(it["quantity"]),
                    "unit_price_paise": int(it["unit_price_paise"]),
                    "is_shared": bool(it["is_shared"]),
                    "sharer_member_ids": sorted(it["sharer_member_ids"]),
                }
                for it in enriched_items
            ),
            key=lambda x: str(x["item_id"]),
        ),
        "members": sorted(
            (
                {
                    "member_id": str(m["member_id"]),
                    "diet": str(m["diet"]),
                    "allergens": sorted(m["allergens"]),
                    "total_paise": int(breakdown["shares_by_member"][str(m["member_id"])]["total_paise"]),
                }
                for m in active_members
            ),
            key=lambda x: str(x["member_id"]),
        ),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class SplitTableService:
    """Thread-safe SQLite-backed Genie Split-Table service."""

    def __init__(self, db: Database, settings: Settings, clock: ClockFn = utc_now) -> None:
        self.db = db
        self.settings = settings
        self.clock = clock

    # --- Internal helpers ---

    def _get_table_row(self, conn: sqlite3.Connection, table_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM split_tables WHERE table_id = ?", (table_id,)).fetchone()
        if row is None:
            raise SplitTableError(404, "TABLE_NOT_FOUND", "Split table not found.")
        return row

    def _check_not_expired(self, table_row: sqlite3.Row, now_utc: datetime) -> None:
        status = str(table_row["status"])
        if status == "EXPIRED" or (
            status in {"OPEN", "PREVIEWED"} and now_utc >= _parse_dt(str(table_row["expires_at"]))
        ):
            raise SplitTableError(410, "TABLE_EXPIRED", "This split-table share link has expired.")

    def _check_open_for_edit(self, table_row: sqlite3.Row, now_utc: datetime) -> None:
        self._check_not_expired(table_row, now_utc)
        status = str(table_row["status"])
        if status in {"PLACED", "CANCELLED"}:
            raise SplitTableError(
                409,
                "TABLE_CLOSED",
                f"Cannot modify a table in status '{status}'.",
            )

    def _check_expected_version(self, table_row: sqlite3.Row, expected_version: int | None) -> None:
        if expected_version is None:
            return
        if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
            raise SplitTableError(
                400,
                "INVALID_VERSION",
                "expected_version must be a positive integer.",
            )
        current = int(table_row["version"])
        if expected_version != current:
            raise SplitTableError(
                409,
                "VERSION_CONFLICT",
                f"Table version mismatch: expected {expected_version}, current is {current}. Refresh and try again.",
                details={"expected_version": expected_version, "current_version": current},
            )

    def _authenticate_member(
        self,
        conn: sqlite3.Connection,
        table_id: str,
        member_token: str,
        *,
        require_active: bool = True,
        require_host: bool = False,
    ) -> sqlite3.Row:
        if not member_token or not member_token.strip():
            raise SplitTableError(401, "MISSING_MEMBER_TOKEN", "X-Member-Token header is required.")
        t_hash = _hash_token(member_token.strip())
        row = conn.execute(
            "SELECT * FROM split_members WHERE table_id = ? AND member_token_hash = ?",
            (table_id, t_hash),
        ).fetchone()
        if row is None:
            raise SplitTableError(403, "INVALID_MEMBER_TOKEN", "Invalid member token for this table.")
        if require_active and row["left_at"] is not None:
            raise SplitTableError(403, "MEMBER_LEFT", "You have already left this table.")
        if require_host and int(row["is_host"]) != 1:
            raise SplitTableError(403, "HOST_REQUIRED", "Only the table host can perform this action.")
        return row

    def _bump_version_and_invalidate(
        self, conn: sqlite3.Connection, table_id: str, now_utc: datetime
    ) -> int:
        row = self._get_table_row(conn, table_id)
        new_version = int(row["version"]) + 1
        new_status = "OPEN" if str(row["status"]) == "PREVIEWED" else str(row["status"])
        conn.execute(
            """
            UPDATE split_tables
            SET version = ?,
                status = ?,
                pending_confirmation_id = NULL,
                preview_state_hash = NULL,
                preview_expires_at = NULL,
                requires_second_confirmation = 0,
                updated_at = ?
            WHERE table_id = ?
            """,
            (new_version, new_status, now_utc.isoformat(), table_id),
        )
        conn.execute(
            "UPDATE split_members SET approved_version = NULL, payment_status = 'requested' WHERE table_id = ? AND left_at IS NULL",
            (table_id,),
        )
        return new_version

    def _load_active_members(self, conn: sqlite3.Connection, table_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT * FROM split_members
            WHERE table_id = ? AND left_at IS NULL
            ORDER BY is_host DESC, joined_at ASC, member_id ASC
            """,
            (table_id,),
        ).fetchall()
        members: list[dict[str, Any]] = []
        for r in rows:
            members.append(
                {
                    "member_id": str(r["member_id"]),
                    "user_id": r["user_id"],
                    "nickname": str(r["nickname"]),
                    "is_host": bool(r["is_host"]),
                    "diet": str(r["diet"]),
                    "allergens": json.loads(r["allergens_json"]),
                    "approved_version": int(r["approved_version"]) if r["approved_version"] is not None else None,
                    "payment_status": str(r["payment_status"]),
                    "joined_at": str(r["joined_at"]),
                }
            )
        return members

    def _load_enriched_items(self, conn: sqlite3.Connection, table_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT si.*, d.name AS dish_name, d.veg_type, d.jain_friendly, d.spice_level,
                   d.allergens_json, d.price_paise, d.prep_minutes, d.restaurant_id AS dish_restaurant_id
            FROM split_items si
            JOIN dishes d ON d.id = si.dish_id
            WHERE si.table_id = ?
            ORDER BY si.created_at ASC, si.item_id ASC
            """,
            (table_id,),
        ).fetchall()
        items: list[dict[str, Any]] = []
        for r in rows:
            price_paise = int(r["price_paise"])
            qty = int(r["quantity"])
            line_total = price_paise * qty
            items.append(
                {
                    "item_id": str(r["item_id"]),
                    "dish_id": str(r["dish_id"]),
                    "dish_name": str(r["dish_name"]),
                    "dish_restaurant_id": str(r["dish_restaurant_id"]),
                    "added_by_member_id": str(r["added_by_member_id"]),
                    "quantity": qty,
                    "unit_price_paise": price_paise,
                    "unit_price_rupees": paise_to_rupees(price_paise),
                    "line_total_paise": line_total,
                    "line_total_rupees": paise_to_rupees(line_total),
                    "veg_type": str(r["veg_type"]),
                    "jain_friendly": bool(r["jain_friendly"]),
                    "spice_level": int(r["spice_level"]),
                    "allergens": json.loads(r["allergens_json"]),
                    "prep_minutes": int(r["prep_minutes"]),
                    "is_shared": bool(r["is_shared"]),
                    "sharer_member_ids": list(json.loads(r["sharer_member_ids_json"])),
                    "created_at": str(r["created_at"]),
                }
            )
        return items

    def _build_table_view(
        self,
        conn: sqlite3.Connection,
        table_row: sqlite3.Row,
        now_utc: datetime,
        *,
        viewer_member_id: str | None = None,
        include_private: bool = True,
    ) -> dict[str, Any]:
        table_id = str(table_row["table_id"])
        raw_status = str(table_row["status"])
        expires_at_dt = _parse_dt(str(table_row["expires_at"]))
        effective_status = (
            "EXPIRED" if raw_status in {"OPEN", "PREVIEWED"} and now_utc >= expires_at_dt else raw_status
        )
        version = int(table_row["version"])
        split_mode: SplitMode = table_row["split_mode"]
        host_upi_id = str(table_row["host_upi_id"])

        rest_info: dict[str, Any] | None = None
        if table_row["restaurant_id"]:
            rest = conn.execute(
                "SELECT id, name, city, cuisine, rating, open_hours, is_open, lat, lng FROM restaurants WHERE id = ?",
                (table_row["restaurant_id"],),
            ).fetchone()
            if rest is not None:
                open_now, reason = check_restaurant_open_now(
                    bool(rest["is_open"]), str(rest["open_hours"]), now_utc
                )
                rest_info = {
                    "id": str(rest["id"]),
                    "name": str(rest["name"]),
                    "city": str(rest["city"]),
                    "cuisine": str(rest["cuisine"]),
                    "rating": float(rest["rating"]),
                    "open_hours": str(rest["open_hours"]),
                    "is_open": bool(rest["is_open"]),
                    "is_open_now": open_now,
                    "open_status_reason": reason,
                }

        active_members = self._load_active_members(conn, table_id)
        enriched_items = self._load_enriched_items(conn, table_id)
        breakdown = compute_split_breakdown(split_mode, active_members, enriched_items)

        member_views: list[dict[str, Any]] = []
        missing_approvals: list[dict[str, str]] = []
        payment_requests: list[dict[str, Any]] = []
        show_upi = include_private and effective_status not in {"EXPIRED", "CANCELLED"}

        for m in active_members:
            mid = m["member_id"]
            share = breakdown["shares_by_member"][mid]
            approved = m["approved_version"] == version
            if share["approval_required"] and not approved:
                missing_approvals.append({"member_id": mid, "nickname": m["nickname"]})
            upi_link = (
                build_upi_deep_link(host_upi_id, int(share["total_paise"]), table_id)
                if show_upi
                else None
            )
            member_view: dict[str, Any] = {
                "member_id": mid,
                "nickname": m["nickname"],
                "is_host": m["is_host"],
                "diet": m["diet"],
                "allergens": m["allergens"],
                "approved_version": m["approved_version"],
                "has_approved_current_version": approved,
                "approval_required": share["approval_required"],
                "is_zero_item_member": share["is_zero_item_member"],
                "payment_status": m["payment_status"],
                "payment_status_note": "Self-reported only; never verified automatically.",
                "share": {
                    "subtotal_paise": share["subtotal_paise"],
                    "subtotal_rupees": share["subtotal_rupees"],
                    "gst_paise": share["gst_paise"],
                    "gst_rupees": share["gst_rupees"],
                    "delivery_fee_paise": share["delivery_fee_paise"],
                    "delivery_fee_rupees": share["delivery_fee_rupees"],
                    "total_paise": share["total_paise"],
                    "total_rupees": share["total_rupees"],
                    "raw_item_subtotal_paise": share["raw_item_subtotal_paise"],
                },
                "upi_deep_link": upi_link,
                "is_me": (mid == viewer_member_id) if viewer_member_id else False,
                "joined_at": m["joined_at"],
            }
            member_views.append(member_view)
            if show_upi and int(share["total_paise"]) > 0:
                payment_requests.append(
                    {
                        "member_id": mid,
                        "nickname": m["nickname"],
                        "is_host": m["is_host"],
                        "amount_paise": share["total_paise"],
                        "amount_rupees": share["total_rupees"],
                        "payment_status": m["payment_status"],
                        "upi_deep_link": upi_link,
                    }
                )

        all_required_approved = len(missing_approvals) == 0 and len(enriched_items) > 0
        grand_total_paise = int(breakdown["grand_total_paise"])

        return {
            "table_id": table_id,
            "title": str(table_row["title"]),
            "restaurant_id": table_row["restaurant_id"],
            "restaurant": rest_info,
            "split_mode": split_mode,
            "status": effective_status,
            "version": version,
            "delivery_address": str(table_row["delivery_address"]) if include_private else None,
            "host_upi_id": host_upi_id if show_upi else None,
            "is_read_only": not include_private,
            "requires_second_confirmation": grand_total_paise > HIGH_VALUE_THRESHOLD_PAISE,
            "all_required_approved": all_required_approved,
            "missing_approvals": missing_approvals,
            "pending_confirmation_id": table_row["pending_confirmation_id"] if include_private else None,
            "preview_expires_at": table_row["preview_expires_at"] if include_private else None,
            "placed_order_id": table_row["placed_order_id"] if include_private else None,
            "created_at": str(table_row["created_at"]),
            "expires_at": str(table_row["expires_at"]),
            "updated_at": str(table_row["updated_at"]),
            "members": member_views,
            "items": [
                {
                    "item_id": it["item_id"],
                    "dish_id": it["dish_id"],
                    "dish_name": it["dish_name"],
                    "added_by_member_id": it["added_by_member_id"],
                    "quantity": it["quantity"],
                    "unit_price_paise": it["unit_price_paise"],
                    "unit_price_rupees": it["unit_price_rupees"],
                    "line_total_paise": it["line_total_paise"],
                    "line_total_rupees": it["line_total_rupees"],
                    "veg_type": it["veg_type"],
                    "jain_friendly": it["jain_friendly"],
                    "spice_level": it["spice_level"],
                    "allergens": it["allergens"],
                    "is_shared": it["is_shared"],
                    "sharer_member_ids": it["sharer_member_ids"],
                }
                for it in enriched_items
            ],
            "totals": {
                "subtotal_paise": breakdown["subtotal_paise"],
                "subtotal_rupees": breakdown["subtotal_rupees"],
                "gst_paise": breakdown["gst_paise"],
                "gst_rupees": breakdown["gst_rupees"],
                "gst_label": breakdown["gst_label"],
                "delivery_fee_paise": breakdown["delivery_fee_paise"],
                "delivery_fee_rupees": breakdown["delivery_fee_rupees"],
                "delivery_fee_label": breakdown["delivery_fee_label"],
                "grand_total_paise": breakdown["grand_total_paise"],
                "grand_total_rupees": breakdown["grand_total_rupees"],
                "sum_of_shares_paise": breakdown["sum_of_shares_paise"],
                "buckets": breakdown["buckets"],
            },
            "payment_requests": payment_requests,
        }

    def _check_all_items_safe_for_members(
        self,
        conn: sqlite3.Connection,
        table_id: str,
    ) -> list[dict[str, Any]]:
        members_by_id = {
            m["member_id"]: m for m in self._load_active_members(conn, table_id)
        }
        item_rows = conn.execute(
            """
            SELECT si.item_id, si.dish_id, si.sharer_member_ids_json,
                   d.name AS dish_name, d.veg_type, d.jain_friendly, d.allergens_json
            FROM split_items si
            JOIN dishes d ON d.id = si.dish_id
            WHERE si.table_id = ?
            """,
            (table_id,),
        ).fetchall()
        conflicts: list[dict[str, Any]] = []
        for row in item_rows:
            sharers: list[str] = json.loads(row["sharer_member_ids_json"])
            for mid in sharers:
                member = members_by_id.get(mid)
                if member is None:
                    continue
                violations = _dish_safety_violation(
                    row,
                    member["diet"],
                    member["allergens"],
                )
                if violations:
                    conflicts.append(
                        {
                            "item_id": str(row["item_id"]),
                            "dish_id": str(row["dish_id"]),
                            "dish_name": str(row["dish_name"]),
                            "member_id": mid,
                            "nickname": member["nickname"],
                            "reasons": violations,
                        }
                    )
        return conflicts

    # --- Public operations ---

    def create_table(
        self,
        host_user: UserProfile,
        *,
        title: str,
        restaurant_id: str | None = None,
        split_mode: str = "per_item",
        host_upi_id: str,
        delivery_address: str | None = None,
        nickname: str | None = None,
        ttl_seconds: int = DEFAULT_TABLE_TTL_SECONDS,
    ) -> dict[str, Any]:
        mode = validate_split_mode(split_mode)
        upi_id = validate_upi_id(host_upi_id)
        clean_title, _ = sanitize_nickname(title)
        raw_nick = (host_user.display_name or "Host") if nickname is None else nickname
        host_nick, nick_sanitized = sanitize_nickname(raw_nick)
        if ttl_seconds < 60 or ttl_seconds > MAX_TABLE_TTL_SECONDS:
            raise SplitTableError(
                400,
                "INVALID_TTL",
                f"ttl_seconds must be between 60 and {MAX_TABLE_TTL_SECONDS}.",
            )

        raw_addr = (delivery_address if delivery_address is not None else (host_user.address or "City Center"))
        address = sanitize_address(raw_addr)

        now_utc = self.clock()
        expires_at = now_utc + timedelta(seconds=ttl_seconds)

        table_id = f"tbl_{uuid.uuid4().hex[:12]}"
        share_token = f"st_{secrets.token_urlsafe(24)}"
        host_member_id = f"mem_{uuid.uuid4().hex[:12]}"
        host_member_token = f"mt_{secrets.token_urlsafe(24)}"

        parsed_allergens = normalize_allergens(host_user.allergens)
        stored_allergens = sorted(set(parsed_allergens.canonical) | set(parsed_allergens.unknown))

        with self.db.transaction() as conn:
            if restaurant_id:
                rest = conn.execute(
                    "SELECT id, is_open, open_hours FROM restaurants WHERE id = ?",
                    (restaurant_id,),
                ).fetchone()
                if rest is None:
                    raise SplitTableError(404, "RESTAURANT_NOT_FOUND", "Restaurant not found.")
                open_now, reason = check_restaurant_open_now(
                    bool(rest["is_open"]), str(rest["open_hours"]), now_utc
                )
                if not open_now:
                    raise SplitTableError(
                        409,
                        "RESTAURANT_CLOSED",
                        reason or "Selected restaurant is closed right now.",
                    )

            conn.execute(
                """
                INSERT INTO split_tables (
                    table_id, share_token_hash, host_user_id, restaurant_id, title,
                    split_mode, host_upi_id, version, status, delivery_address,
                    pending_confirmation_id, preview_state_hash, preview_expires_at,
                    requires_second_confirmation, placed_order_id, created_at, expires_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'OPEN', ?, NULL, NULL, NULL, 0, NULL, ?, ?, ?)
                """,
                (
                    table_id,
                    _hash_token(share_token),
                    host_user.user_id,
                    restaurant_id,
                    clean_title,
                    mode,
                    upi_id,
                    address,
                    now_utc.isoformat(),
                    expires_at.isoformat(),
                    now_utc.isoformat(),
                ),
            )
            conn.execute(
                """
                INSERT INTO split_members (
                    member_id, table_id, user_id, member_token_hash, nickname,
                    is_host, diet, allergens_json, approved_version, payment_status, joined_at, left_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, NULL, 'requested', ?, NULL)
                """,
                (
                    host_member_id,
                    table_id,
                    host_user.user_id,
                    _hash_token(host_member_token),
                    host_nick,
                    host_user.diet,
                    json.dumps(stored_allergens),
                    now_utc.isoformat(),
                ),
            )
            table_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, table_row, now_utc, viewer_member_id=host_member_id, include_private=True
            )

        return {
            "table": view,
            "share_token": share_token,
            "share_url": f"/split?token={share_token}",
            "host_member_id": host_member_id,
            "host_member_token": host_member_token,
            "nickname_sanitized": nick_sanitized,
        }

    def get_table(
        self,
        table_id: str,
        *,
        member_token: str | None = None,
        host_user: UserProfile | None = None,
        share_token: str | None = None,
    ) -> dict[str, Any]:
        now_utc = self.clock()
        with self.db.read() as conn:
            table_row = self._get_table_row(conn, table_id)
            viewer_member_id: str | None = None
            include_private = False

            if member_token is not None:
                mem = self._authenticate_member(conn, table_id, member_token, require_active=True)
                viewer_member_id = str(mem["member_id"])
                include_private = True
            elif host_user and str(table_row["host_user_id"]) == host_user.user_id:
                host_row = conn.execute(
                    "SELECT member_id FROM split_members WHERE table_id = ? AND is_host = 1",
                    (table_id,),
                ).fetchone()
                viewer_member_id = str(host_row["member_id"]) if host_row else None
                include_private = True
            elif share_token:
                if _hash_token(share_token.strip()) != str(table_row["share_token_hash"]):
                    raise SplitTableError(404, "TABLE_NOT_FOUND", "Invalid share token.")
                self._check_not_expired(table_row, now_utc)
                include_private = False
            else:
                raise SplitTableError(
                    401,
                    "AUTH_REQUIRED",
                    "Provide X-Member-Token header, host Bearer token, or ?share_token=...",
                )

            return self._build_table_view(
                conn,
                table_row,
                now_utc,
                viewer_member_id=viewer_member_id,
                include_private=include_private,
            )

    def reissue_host_member_token(self, table_id: str, host_user: UserProfile) -> dict[str, Any]:
        """Rotate and reissue a fresh member token for the host (authenticated via host Bearer token)."""
        now_utc = self.clock()
        new_token = f"mt_{secrets.token_urlsafe(24)}"
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            if str(table_row["host_user_id"]) != host_user.user_id:
                raise SplitTableError(
                    403,
                    "HOST_REQUIRED",
                    "Only the table host can reissue the host member token.",
                )
            host_row = conn.execute(
                "SELECT member_id FROM split_members WHERE table_id = ? AND is_host = 1 AND left_at IS NULL",
                (table_id,),
            ).fetchone()
            if host_row is None:
                raise SplitTableError(404, "HOST_NOT_FOUND", "Active host member record not found.")
            host_member_id = str(host_row["member_id"])
            conn.execute(
                "UPDATE split_members SET member_token_hash = ? WHERE member_id = ?",
                (_hash_token(new_token), host_member_id),
            )
            view = self._build_table_view(
                conn, table_row, now_utc, viewer_member_id=host_member_id, include_private=True
            )
        return {
            "host_member_id": host_member_id,
            "host_member_token": new_token,
            "table": view,
        }

    def get_table_menu(
        self,
        table_id: str,
        *,
        member_token: str | None = None,
        host_user: UserProfile | None = None,
        restaurant_id: str | None = None,
    ) -> dict[str, Any]:
        """Return safe dishes for the table's restaurant (or a chosen restaurant if table has none yet)."""
        now_utc = self.clock()
        with self.db.read() as conn:
            table_row = self._get_table_row(conn, table_id)
            self._check_not_expired(table_row, now_utc)
            if str(table_row["status"]) == "CANCELLED":
                raise SplitTableError(409, "TABLE_CLOSED", "Cannot browse menu for a cancelled table.")
            member_diet: DietType = "nonveg"
            member_allergens: list[str] = []
            if member_token is not None:
                mem = self._authenticate_member(conn, table_id, member_token, require_active=True)
                member_diet = mem["diet"]
                member_allergens = json.loads(mem["allergens_json"])
            elif host_user and str(table_row["host_user_id"]) == host_user.user_id:
                host_row = conn.execute(
                    "SELECT diet, allergens_json FROM split_members WHERE table_id = ? AND is_host = 1 AND left_at IS NULL",
                    (table_id,),
                ).fetchone()
                if host_row is None:
                    raise SplitTableError(404, "HOST_NOT_FOUND", "Active host member record not found.")
                member_diet = host_row["diet"]
                member_allergens = json.loads(host_row["allergens_json"])
            else:
                raise SplitTableError(401, "AUTH_REQUIRED", "Provide X-Member-Token or host Bearer token.")

            target_rest_id = table_row["restaurant_id"] or restaurant_id
            if not target_rest_id:
                rows = conn.execute(
                    "SELECT id, name, city, cuisine, rating, open_hours, is_open FROM restaurants ORDER BY rating DESC, name ASC LIMIT 40"
                ).fetchall()
                restaurants = []
                for r in rows:
                    open_now, reason = check_restaurant_open_now(
                        bool(r["is_open"]), str(r["open_hours"]), now_utc
                    )
                    restaurants.append(
                        {
                            "id": str(r["id"]),
                            "name": str(r["name"]),
                            "city": str(r["city"]),
                            "cuisine": str(r["cuisine"]),
                            "rating": float(r["rating"]),
                            "open_hours": str(r["open_hours"]),
                            "is_open_now": open_now,
                            "open_status_reason": reason,
                        }
                    )
                return {"restaurant": None, "restaurants": restaurants, "dishes": []}

            rest = conn.execute(
                "SELECT id, name, city, cuisine, rating, open_hours, is_open FROM restaurants WHERE id = ?",
                (target_rest_id,),
            ).fetchone()
            if rest is None:
                raise SplitTableError(404, "RESTAURANT_NOT_FOUND", "Restaurant not found.")
            open_now, reason = check_restaurant_open_now(
                bool(rest["is_open"]), str(rest["open_hours"]), now_utc
            )
            dish_rows = conn.execute(
                "SELECT * FROM dishes WHERE restaurant_id = ? ORDER BY veg_type ASC, price_paise ASC",
                (target_rest_id,),
            ).fetchall()
            dishes = []
            for d in dish_rows:
                violations = _dish_safety_violation(d, member_diet, member_allergens)
                dishes.append(
                    {
                        "id": str(d["id"]),
                        "restaurant_id": str(d["restaurant_id"]),
                        "name": str(d["name"]),
                        "veg_type": str(d["veg_type"]),
                        "jain_friendly": bool(d["jain_friendly"]),
                        "spice_level": int(d["spice_level"]),
                        "allergens": json.loads(d["allergens_json"]),
                        "price_paise": int(d["price_paise"]),
                        "price_rupees": paise_to_rupees(int(d["price_paise"])),
                        "safe_for_me": len(violations) == 0,
                        "safety_reasons": violations,
                    }
                )
            return {
                "restaurant": {
                    "id": str(rest["id"]),
                    "name": str(rest["name"]),
                    "city": str(rest["city"]),
                    "cuisine": str(rest["cuisine"]),
                    "rating": float(rest["rating"]),
                    "open_hours": str(rest["open_hours"]),
                    "is_open_now": open_now,
                    "open_status_reason": reason,
                },
                "dishes": dishes,
            }

    def join_table(
        self,
        *,
        share_token: str,
        nickname: str,
        diet: DietType = "veg",
        allergens: list[str] | None = None,
    ) -> dict[str, Any]:
        if not share_token or not share_token.strip():
            raise SplitTableError(404, "TABLE_NOT_FOUND", "Invalid share token.")
        clean_nick, nick_sanitized = sanitize_nickname(nickname)
        validated_diet = validate_diet(diet)
        parsed = normalize_allergens(allergens or [])
        stored_allergens = sorted(set(parsed.canonical) | set(parsed.unknown))

        now_utc = self.clock()
        t_hash = _hash_token(share_token.strip())
        member_id = f"mem_{uuid.uuid4().hex[:12]}"
        member_token = f"mt_{secrets.token_urlsafe(24)}"

        with self.db.transaction() as conn:
            table_row = conn.execute(
                "SELECT * FROM split_tables WHERE share_token_hash = ?",
                (t_hash,),
            ).fetchone()
            if table_row is None:
                raise SplitTableError(404, "TABLE_NOT_FOUND", "Invalid or unknown share link.")
            self._check_open_for_edit(table_row, now_utc)
            table_id = str(table_row["table_id"])

            conn.execute(
                """
                INSERT INTO split_members (
                    member_id, table_id, user_id, member_token_hash, nickname,
                    is_host, diet, allergens_json, approved_version, payment_status, joined_at, left_at
                ) VALUES (?, ?, NULL, ?, ?, 0, ?, ?, NULL, 'requested', ?, NULL)
                """,
                (
                    member_id,
                    table_id,
                    _hash_token(member_token),
                    clean_nick,
                    validated_diet,
                    json.dumps(stored_allergens),
                    now_utc.isoformat(),
                ),
            )

            # For existing shared items: NEVER silently expose the joining member to an unsafe dish!
            shared_rows = conn.execute(
                """
                SELECT si.item_id, si.dish_id, si.sharer_member_ids_json,
                       d.name AS dish_name, d.veg_type, d.jain_friendly, d.allergens_json
                FROM split_items si
                JOIN dishes d ON d.id = si.dish_id
                WHERE si.table_id = ? AND si.is_shared = 1
                """,
                (table_id,),
            ).fetchall()

            unsafe_shared_items_excluded: list[dict[str, Any]] = []
            for srow in shared_rows:
                violations = _dish_safety_violation(srow, validated_diet, stored_allergens)
                if violations:
                    unsafe_shared_items_excluded.append(
                        {
                            "item_id": str(srow["item_id"]),
                            "dish_id": str(srow["dish_id"]),
                            "dish_name": str(srow["dish_name"]),
                            "reasons": violations,
                        }
                    )
                else:
                    sharers: list[str] = json.loads(srow["sharer_member_ids_json"])
                    if member_id not in sharers:
                        sharers.append(member_id)
                        conn.execute(
                            "UPDATE split_items SET sharer_member_ids_json = ? WHERE item_id = ?",
                            (json.dumps(sorted(sharers)), str(srow["item_id"])),
                        )

            self._bump_version_and_invalidate(conn, table_id, now_utc)
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, updated_row, now_utc, viewer_member_id=member_id, include_private=True
            )

        return {
            "member_id": member_id,
            "member_token": member_token,
            "nickname": clean_nick,
            "nickname_sanitized": nick_sanitized,
            "unsafe_shared_items_excluded": unsafe_shared_items_excluded,
            "uncheckable_allergens": list(parsed.unknown),
            "table": view,
        }

    def add_item(
        self,
        table_id: str,
        member_token: str,
        *,
        dish_id: str,
        quantity: int = 1,
        is_shared: bool = False,
        sharer_member_ids: list[str] | None = None,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        try:
            validate_quantity(quantity)
        except ValueError as exc:
            raise SplitTableError(400, "INVALID_QUANTITY", str(exc)) from exc

        now_utc = self.clock()
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            self._check_open_for_edit(table_row, now_utc)
            actor = self._authenticate_member(conn, table_id, member_token, require_active=True)
            self._check_expected_version(table_row, expected_version)
            actor_id = str(actor["member_id"])

            dish = conn.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
            if dish is None:
                raise SplitTableError(404, "DISH_NOT_FOUND", f"Dish '{dish_id}' not found.")

            dish_rest_id = str(dish["restaurant_id"])
            table_rest_id = table_row["restaurant_id"]
            if table_rest_id is not None and str(table_rest_id) != dish_rest_id:
                raise SplitTableError(
                    409,
                    "RESTAURANT_MISMATCH",
                    "A split table can only contain dishes from one restaurant.",
                    details={"table_restaurant_id": str(table_rest_id), "dish_restaurant_id": dish_rest_id},
                )

            rest = conn.execute(
                "SELECT id, is_open, open_hours FROM restaurants WHERE id = ?",
                (dish_rest_id,),
            ).fetchone()
            if rest is None:
                raise SplitTableError(404, "RESTAURANT_NOT_FOUND", "Restaurant not found.")
            open_now, reason = check_restaurant_open_now(
                bool(rest["is_open"]), str(rest["open_hours"]), now_utc
            )
            if not open_now:
                raise SplitTableError(409, "RESTAURANT_CLOSED", reason or "Restaurant is closed right now.")

            active_members = {m["member_id"]: m for m in self._load_active_members(conn, table_id)}

            if is_shared:
                if sharer_member_ids is not None:
                    chosen = sorted(set(sharer_member_ids))
                else:
                    chosen = sorted(active_members.keys())
                if not chosen:
                    raise SplitTableError(400, "INVALID_SHARERS", "Shared item must have at least one sharer.")
                missing = [mid for mid in chosen if mid not in active_members]
                if missing:
                    raise SplitTableError(
                        400,
                        "INVALID_SHARERS",
                        f"Unknown or inactive sharer member_id(s): {', '.join(missing)}.",
                    )
                if not bool(actor["is_host"]) and not (len(chosen) >= 2 or actor_id in chosen):
                    raise SplitTableError(
                        403,
                        "FORBIDDEN",
                        "Guests cannot assign a shared dish solely to another member.",
                    )
            else:
                if sharer_member_ids is not None:
                    chosen = sorted(set(sharer_member_ids))
                    if len(chosen) != 1 or chosen[0] not in active_members:
                        raise SplitTableError(
                            400,
                            "INVALID_SHARERS",
                            "Personal item must belong to exactly one active member.",
                        )
                    if chosen[0] != actor_id and not bool(actor["is_host"]):
                        raise SplitTableError(
                            403,
                            "FORBIDDEN",
                            "Only the host or the member themselves can add a personal item for another member.",
                        )
                else:
                    chosen = [actor_id]

            # Safety enforcement: shared item must pass EVERY sharer's diet & allergens!
            conflicts: list[dict[str, Any]] = []
            for mid in chosen:
                m = active_members[mid]
                violations = _dish_safety_violation(dish, m["diet"], m["allergens"])
                if violations:
                    conflicts.append(
                        {
                            "member_id": mid,
                            "nickname": m["nickname"],
                            "diet": m["diet"],
                            "allergens": m["allergens"],
                            "reasons": violations,
                        }
                    )
            if conflicts:
                code = "SHARED_DISH_SAFETY_CONFLICT" if is_shared else "DISH_SAFETY_CONFLICT"
                names = ", ".join(c["nickname"] for c in conflicts)
                raise SplitTableError(
                    422,
                    code,
                    f"'{dish['name']}' is unsafe for: {names}.",
                    details={"dish_id": dish_id, "dish_name": str(dish["name"]), "conflicts": conflicts},
                )

            item_id = f"itm_{uuid.uuid4().hex[:12]}"
            if table_rest_id is None:
                conn.execute(
                    "UPDATE split_tables SET restaurant_id = ? WHERE table_id = ?",
                    (dish_rest_id, table_id),
                )
            conn.execute(
                """
                INSERT INTO split_items (
                    item_id, table_id, dish_id, added_by_member_id, quantity,
                    is_shared, sharer_member_ids_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    table_id,
                    dish_id,
                    actor_id,
                    quantity,
                    1 if is_shared else 0,
                    json.dumps(chosen),
                    now_utc.isoformat(),
                ),
            )
            self._bump_version_and_invalidate(conn, table_id, now_utc)
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, updated_row, now_utc, viewer_member_id=actor_id, include_private=True
            )

        return {"item_id": item_id, "table": view}

    def remove_item(
        self,
        table_id: str,
        member_token: str,
        item_id: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        now_utc = self.clock()
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            self._check_open_for_edit(table_row, now_utc)
            actor = self._authenticate_member(conn, table_id, member_token, require_active=True)
            self._check_expected_version(table_row, expected_version)
            actor_id = str(actor["member_id"])

            item = conn.execute(
                "SELECT * FROM split_items WHERE item_id = ? AND table_id = ?",
                (item_id, table_id),
            ).fetchone()
            if item is None:
                raise SplitTableError(404, "ITEM_NOT_FOUND", "Item not found on this table.")
            if str(item["added_by_member_id"]) != actor_id and int(actor["is_host"]) != 1:
                raise SplitTableError(
                    403,
                    "FORBIDDEN",
                    "Only the member who added this item or the table host can remove it.",
                )

            conn.execute("DELETE FROM split_items WHERE item_id = ?", (item_id,))
            self._bump_version_and_invalidate(conn, table_id, now_utc)
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, updated_row, now_utc, viewer_member_id=actor_id, include_private=True
            )
        return {"removed_item_id": item_id, "table": view}

    def update_split_mode(
        self,
        table_id: str,
        member_token: str,
        split_mode: str,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        mode = validate_split_mode(split_mode)
        now_utc = self.clock()
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            self._check_open_for_edit(table_row, now_utc)
            actor = self._authenticate_member(
                conn, table_id, member_token, require_active=True, require_host=True
            )
            self._check_expected_version(table_row, expected_version)

            conn.execute(
                "UPDATE split_tables SET split_mode = ? WHERE table_id = ?",
                (mode, table_id),
            )
            self._bump_version_and_invalidate(conn, table_id, now_utc)
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, updated_row, now_utc, viewer_member_id=str(actor["member_id"]), include_private=True
            )
        return {"table": view}

    def update_member_diet(
        self,
        table_id: str,
        member_token: str,
        *,
        diet: DietType | None = None,
        allergens: list[str] | None = None,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        now_utc = self.clock()
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            self._check_open_for_edit(table_row, now_utc)
            actor = self._authenticate_member(conn, table_id, member_token, require_active=True)
            self._check_expected_version(table_row, expected_version)
            actor_id = str(actor["member_id"])

            cur_diet: DietType = actor["diet"]
            cur_allergens: list[str] = json.loads(actor["allergens_json"])

            new_diet: DietType = validate_diet(diet) if diet is not None else cur_diet
            if allergens is not None:
                parsed = normalize_allergens(allergens)
                new_allergens = sorted(set(parsed.canonical) | set(parsed.unknown))
            else:
                new_allergens = cur_allergens

            # Enforce safety monotonicity for ALL members including host (may tighten, never silently loosen).
            if DIET_RANK[new_diet] < DIET_RANK[cur_diet]:
                raise SplitTableError(
                    403,
                    "DIET_LOCKED",
                    f"Members can only tighten diet safety, not loosen from '{cur_diet}' to '{new_diet}'.",
                )
            if not set(cur_allergens).issubset(set(new_allergens)):
                raise SplitTableError(
                    403,
                    "ALLERGEN_LOCKED",
                    "Members can add allergens to tighten safety, not remove existing allergens.",
                )

            # Check existing items that include this member
            item_rows = conn.execute(
                """
                SELECT si.item_id, si.dish_id, si.is_shared, si.sharer_member_ids_json,
                       d.name AS dish_name, d.veg_type, d.jain_friendly, d.allergens_json
                FROM split_items si
                JOIN dishes d ON d.id = si.dish_id
                WHERE si.table_id = ?
                """,
                (table_id,),
            ).fetchall()

            personal_conflicts: list[dict[str, Any]] = []
            shared_to_remove_from: list[tuple[str, list[str], dict[str, Any]]] = []

            for irow in item_rows:
                sharers: list[str] = json.loads(irow["sharer_member_ids_json"])
                if actor_id not in sharers:
                    continue
                violations = _dish_safety_violation(irow, new_diet, new_allergens)
                if not violations:
                    continue
                if bool(irow["is_shared"]) and len(sharers) > 1:
                    remaining = [mid for mid in sharers if mid != actor_id]
                    shared_to_remove_from.append(
                        (
                            str(irow["item_id"]),
                            remaining,
                            {
                                "item_id": str(irow["item_id"]),
                                "dish_id": str(irow["dish_id"]),
                                "dish_name": str(irow["dish_name"]),
                                "reasons": violations,
                            },
                        )
                    )
                else:
                    personal_conflicts.append(
                        {
                            "item_id": str(irow["item_id"]),
                            "dish_id": str(irow["dish_id"]),
                            "dish_name": str(irow["dish_name"]),
                            "reasons": violations,
                        }
                    )

            if personal_conflicts:
                raise SplitTableError(
                    422,
                    "MEMBER_DISH_SAFETY_CONFLICT",
                    "Remove conflicting personal/sole-sharer item(s) before tightening your diet/allergens.",
                    details={"conflicts": personal_conflicts},
                )

            removed_from_shared: list[dict[str, Any]] = []
            for iid, remaining, info in shared_to_remove_from:
                conn.execute(
                    "UPDATE split_items SET sharer_member_ids_json = ? WHERE item_id = ?",
                    (json.dumps(sorted(remaining)), iid),
                )
                removed_from_shared.append(info)

            conn.execute(
                "UPDATE split_members SET diet = ?, allergens_json = ? WHERE member_id = ?",
                (new_diet, json.dumps(new_allergens), actor_id),
            )
            self._bump_version_and_invalidate(conn, table_id, now_utc)
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, updated_row, now_utc, viewer_member_id=actor_id, include_private=True
            )

        return {"removed_from_shared_items": removed_from_shared, "table": view}

    def leave_table(self, table_id: str, member_token: str) -> dict[str, Any]:
        now_utc = self.clock()
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            self._check_open_for_edit(table_row, now_utc)
            actor = self._authenticate_member(conn, table_id, member_token, require_active=True)
            actor_id = str(actor["member_id"])

            if int(actor["is_host"]) == 1:
                raise SplitTableError(
                    409,
                    "HOST_CANNOT_LEAVE",
                    "The table host cannot leave an open table. Cancel the table instead.",
                )

            item_rows = conn.execute(
                "SELECT item_id, is_shared, sharer_member_ids_json FROM split_items WHERE table_id = ?",
                (table_id,),
            ).fetchall()

            removed_item_ids: list[str] = []
            updated_item_ids: list[str] = []
            for irow in item_rows:
                iid = str(irow["item_id"])
                sharers: list[str] = json.loads(irow["sharer_member_ids_json"])
                if not bool(irow["is_shared"]):
                    if actor_id in sharers:
                        conn.execute("DELETE FROM split_items WHERE item_id = ?", (iid,))
                        removed_item_ids.append(iid)
                else:
                    if actor_id in sharers:
                        remaining = [mid for mid in sharers if mid != actor_id]
                        if not remaining:
                            conn.execute("DELETE FROM split_items WHERE item_id = ?", (iid,))
                            removed_item_ids.append(iid)
                        else:
                            conn.execute(
                                "UPDATE split_items SET sharer_member_ids_json = ? WHERE item_id = ?",
                                (json.dumps(sorted(remaining)), iid),
                            )
                            updated_item_ids.append(iid)

            conn.execute(
                "UPDATE split_members SET left_at = ?, approved_version = NULL WHERE member_id = ?",
                (now_utc.isoformat(), actor_id),
            )
            self._bump_version_and_invalidate(conn, table_id, now_utc)
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(conn, updated_row, now_utc, include_private=False)

        return {
            "left_member_id": actor_id,
            "removed_item_ids": removed_item_ids,
            "updated_shared_item_ids": updated_item_ids,
            "table": view,
        }

    def cancel_table(self, table_id: str, member_token: str) -> dict[str, Any]:
        now_utc = self.clock()
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            self._check_open_for_edit(table_row, now_utc)
            actor = self._authenticate_member(
                conn, table_id, member_token, require_active=True, require_host=True
            )
            conn.execute(
                """
                UPDATE split_tables
                SET status = 'CANCELLED',
                    version = version + 1,
                    pending_confirmation_id = NULL,
                    preview_state_hash = NULL,
                    preview_expires_at = NULL,
                    requires_second_confirmation = 0,
                    updated_at = ?
                WHERE table_id = ?
                """,
                (now_utc.isoformat(), table_id),
            )
            conn.execute(
                "UPDATE split_members SET approved_version = NULL WHERE table_id = ?",
                (table_id,),
            )
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, updated_row, now_utc, viewer_member_id=str(actor["member_id"]), include_private=True
            )
        return {"table": view}

    def approve_share(
        self,
        table_id: str,
        member_token: str,
        *,
        expected_version: int,
    ) -> dict[str, Any]:
        now_utc = self.clock()
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            self._check_open_for_edit(table_row, now_utc)
            actor = self._authenticate_member(conn, table_id, member_token, require_active=True)
            self._check_expected_version(table_row, expected_version)
            actor_id = str(actor["member_id"])

            conn.execute(
                "UPDATE split_members SET approved_version = ? WHERE member_id = ?",
                (int(table_row["version"]), actor_id),
            )
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, updated_row, now_utc, viewer_member_id=actor_id, include_private=True
            )
        return {"approved_version": int(table_row["version"]), "table": view}

    def mark_payment(
        self,
        table_id: str,
        member_token: str,
        *,
        status: str,
        target_member_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(status, str) or status not in VALID_PAYMENT_STATUSES:
            raise SplitTableError(
                400,
                "INVALID_PAYMENT_STATUS",
                "Payment status must be 'requested' or 'self_marked_paid'. Automatic 'verified' status is forbidden.",
            )
        cleaned = status
        now_utc = self.clock()
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            raw_status = str(table_row["status"])
            effective_status = (
                "EXPIRED"
                if raw_status in {"OPEN", "PREVIEWED"} and now_utc >= _parse_dt(str(table_row["expires_at"]))
                else raw_status
            )
            if effective_status == "CANCELLED":
                raise SplitTableError(409, "TABLE_CLOSED", "Cannot update payment status on a cancelled table.")
            if effective_status == "EXPIRED":
                raise SplitTableError(409, "TABLE_EXPIRED", "Cannot update payment status on an expired table.")

            actor = self._authenticate_member(conn, table_id, member_token, require_active=True)
            actor_id = str(actor["member_id"])

            target_id = target_member_id or actor_id
            if target_id != actor_id and int(actor["is_host"]) != 1:
                raise SplitTableError(
                    403,
                    "FORBIDDEN",
                    "Only the member themselves or the host can update payment status.",
                )
            target = conn.execute(
                "SELECT * FROM split_members WHERE table_id = ? AND member_id = ? AND left_at IS NULL",
                (table_id, target_id),
            ).fetchone()
            if target is None:
                raise SplitTableError(404, "MEMBER_NOT_FOUND", "Target active member not found.")

            active_members = self._load_active_members(conn, table_id)
            enriched_items = self._load_enriched_items(conn, table_id)
            breakdown = compute_split_breakdown(table_row["split_mode"], active_members, enriched_items)
            if int(breakdown["grand_total_paise"]) <= 0:
                raise SplitTableError(409, "EMPTY_TABLE", "Cannot update payment status on an empty table.")
            target_share = breakdown["shares_by_member"].get(target_id)
            if target_share is None or int(target_share["total_paise"]) <= 0:
                raise SplitTableError(409, "ZERO_SHARE", "Cannot mark payment for a member with a ₹0 share.")

            conn.execute(
                "UPDATE split_members SET payment_status = ? WHERE member_id = ?",
                (cleaned, target_id),
            )
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, updated_row, now_utc, viewer_member_id=actor_id, include_private=True
            )

        payment_entry = next(
            (pr for pr in view["payment_requests"] if pr["member_id"] == target_id), None
        )
        return {
            "member_id": target_id,
            "payment_status": cleaned,
            "payment_status_note": "Self-reported only; Twiggy never marks UPI payments as verified.",
            "upi_deep_link": payment_entry["upi_deep_link"] if payment_entry else None,
            "table": view,
        }

    def preview_table_order(
        self,
        table_id: str,
        member_token: str,
        *,
        address: str | None = None,
    ) -> dict[str, Any]:
        now_utc = self.clock()
        pending_error: SplitTableError | None = None
        result_payload: dict[str, Any] | None = None
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            self._check_open_for_edit(table_row, now_utc)
            actor = self._authenticate_member(
                conn, table_id, member_token, require_active=True, require_host=True
            )
            actor_id = str(actor["member_id"])

            items = self._load_enriched_items(conn, table_id)
            if not items or not table_row["restaurant_id"]:
                raise SplitTableError(400, "EMPTY_TABLE", "Add at least one dish before previewing the order.")

            rest = conn.execute(
                "SELECT * FROM restaurants WHERE id = ?",
                (table_row["restaurant_id"],),
            ).fetchone()
            if rest is None:
                raise SplitTableError(404, "RESTAURANT_NOT_FOUND", "Restaurant not found.")
            open_now, reason = check_restaurant_open_now(
                bool(rest["is_open"]), str(rest["open_hours"]), now_utc
            )
            if not open_now:
                raise SplitTableError(409, "RESTAURANT_CLOSED", reason or "Restaurant is closed right now.")

            conflicts = self._check_all_items_safe_for_members(conn, table_id)
            if conflicts:
                raise SplitTableError(
                    422,
                    "SHARED_DISH_SAFETY_CONFLICT",
                    "One or more dishes violate a member's diet or allergen profile.",
                    details={"conflicts": conflicts},
                )

            if address is not None:
                cleaned_addr = sanitize_address(address)
                if cleaned_addr != str(table_row["delivery_address"]).strip():
                    conn.execute(
                        "UPDATE split_tables SET delivery_address = ? WHERE table_id = ?",
                        (cleaned_addr, table_id),
                    )
                    new_version = self._bump_version_and_invalidate(conn, table_id, now_utc)
                    active_members = self._load_active_members(conn, table_id)
                    split_mode: SplitMode = table_row["split_mode"]
                    breakdown = compute_split_breakdown(split_mode, active_members, items)
                    missing = [
                        {"member_id": m["member_id"], "nickname": m["nickname"]}
                        for m in active_members
                        if breakdown["shares_by_member"][m["member_id"]]["approval_required"]
                    ]
                    names = ", ".join(x["nickname"] for x in missing)
                    pending_error = SplitTableError(
                        409,
                        "APPROVALS_REQUIRED",
                        f"Delivery address changed. Waiting for approval on version {new_version} from: {names}.",
                        details={
                            "version": new_version,
                            "address_changed": True,
                            "missing_approvals": missing,
                        },
                    )

            if pending_error is None:
                table_row = self._get_table_row(conn, table_id)
                active_members = self._load_active_members(conn, table_id)
                split_mode = table_row["split_mode"]
                breakdown = compute_split_breakdown(split_mode, active_members, items)
                version = int(table_row["version"])

                missing = [
                    {"member_id": m["member_id"], "nickname": m["nickname"]}
                    for m in active_members
                    if breakdown["shares_by_member"][m["member_id"]]["approval_required"]
                    and m["approved_version"] != version
                ]
                if missing:
                    names = ", ".join(x["nickname"] for x in missing)
                    raise SplitTableError(
                        409,
                        "APPROVALS_REQUIRED",
                        f"Waiting for approval on version {version} from: {names}.",
                        details={"version": version, "missing_approvals": missing},
                    )

                confirmation_id = f"scnf_{secrets.token_urlsafe(18)}"
                expires_at = now_utc + timedelta(seconds=self.settings.confirmation_ttl_seconds)
                state_hash = _compute_preview_state_hash(table_row, items, active_members, breakdown)
                grand_total = int(breakdown["grand_total_paise"])
                req_second = grand_total > HIGH_VALUE_THRESHOLD_PAISE

                conn.execute(
                    """
                    UPDATE split_tables
                    SET status = 'PREVIEWED',
                        pending_confirmation_id = ?,
                        preview_state_hash = ?,
                        preview_expires_at = ?,
                        requires_second_confirmation = ?,
                        updated_at = ?
                    WHERE table_id = ?
                    """,
                    (
                        confirmation_id,
                        state_hash,
                        expires_at.isoformat(),
                        1 if req_second else 0,
                        now_utc.isoformat(),
                        table_id,
                    ),
                )

                max_prep = max(int(it["prep_minutes"]) for it in items)
                eta_minutes = estimate_eta_minutes(
                    prep_minutes=max_prep,
                    rest_lat=float(rest["lat"]),
                    rest_lng=float(rest["lng"]),
                    city=str(rest["city"]),
                )
                updated_row = self._get_table_row(conn, table_id)
                view = self._build_table_view(
                    conn, updated_row, now_utc, viewer_member_id=actor_id, include_private=True
                )
                second_reasons = (
                    [f"Group order total ({format_inr(grand_total)}) exceeds the ₹2,000 high-value safety threshold."]
                    if req_second
                    else []
                )
                result_payload = {
                    "confirmation_id": confirmation_id,
                    "version": version,
                    "expires_at": expires_at.isoformat(),
                    "eta_minutes": eta_minutes,
                    "eta_is_estimate": True,
                    "requires_second_confirmation": req_second,
                    "second_confirmation_reasons": second_reasons,
                    "table": view,
                }

        if pending_error is not None:
            raise pending_error
        assert result_payload is not None
        return result_payload

    def place_table_order(
        self,
        table_id: str,
        member_token: str,
        *,
        confirmation_id: str,
        second_confirmation: bool = False,
    ) -> dict[str, Any]:
        now_utc = self.clock()
        with self.db.transaction() as conn:
            table_row = self._get_table_row(conn, table_id)
            actor = self._authenticate_member(
                conn, table_id, member_token, require_active=True, require_host=True
            )
            actor_id = str(actor["member_id"])

            # Idempotent retry for the exact confirmation_id that placed the order
            if (
                str(table_row["status"]) == "PLACED"
                and table_row["pending_confirmation_id"] == confirmation_id
                and table_row["placed_order_id"] is not None
            ):
                order_row = conn.execute(
                    "SELECT * FROM orders WHERE order_id = ?",
                    (table_row["placed_order_id"],),
                ).fetchone()
                view = self._build_table_view(
                    conn, table_row, now_utc, viewer_member_id=actor_id, include_private=True
                )
                replay_subtotal = int(order_row["subtotal_paise"]) if order_row else int(view["totals"]["subtotal_paise"])
                replay_total = int(order_row["total_paise"]) if order_row else int(view["totals"]["grand_total_paise"])
                replay_rest_name = view["restaurant"]["name"] if view.get("restaurant") else None
                if replay_rest_name is None and table_row["restaurant_id"]:
                    r_row = conn.execute(
                        "SELECT name FROM restaurants WHERE id = ?",
                        (table_row["restaurant_id"],),
                    ).fetchone()
                    replay_rest_name = str(r_row["name"]) if r_row else ""
                replay_warning = (
                    str(order_row["warning"])
                    if order_row and order_row["warning"] is not None
                    else (
                        f"Split-Table group order ({table_id}, mode={table_row['split_mode']}). "
                        f"Includes {TAX_RATE_LABEL} ({format_inr(view['totals']['gst_paise'])}) + "
                        f"{DELIVERY_FEE_LABEL} ({format_inr(view['totals']['delivery_fee_paise'])})."
                    )
                )
                return {
                    "idempotent_replay": True,
                    "order": {
                        "order_id": str(order_row["order_id"]) if order_row else str(table_row["placed_order_id"]),
                        "status": str(order_row["status"]) if order_row else "PLACED",
                        "restaurant_id": str(table_row["restaurant_id"]),
                        "restaurant_name": replay_rest_name or "",
                        "delivery_address": str(table_row["delivery_address"]),
                        "subtotal_paise": replay_subtotal,
                        "subtotal_rupees": paise_to_rupees(replay_subtotal),
                        "gst_paise": int(view["totals"]["gst_paise"]),
                        "delivery_fee_paise": int(view["totals"]["delivery_fee_paise"]),
                        "total_paise": replay_total,
                        "total_rupees": paise_to_rupees(replay_total),
                        "eta_minutes": int(order_row["eta_minutes"]) if order_row else 30,
                        "eta_is_estimate": True,
                        "placed_at": str(order_row["placed_at"]) if order_row else now_utc.isoformat(),
                        "warning": replay_warning,
                    },
                    "payment_requests": view["payment_requests"],
                    "table": view,
                }

            self._check_not_expired(table_row, now_utc)
            if str(table_row["status"]) == "CANCELLED":
                raise SplitTableError(409, "TABLE_CLOSED", "Cannot place a cancelled table order.")
            if str(table_row["status"]) == "PLACED":
                raise SplitTableError(409, "ALREADY_PLACED", "This table order has already been placed.")
            if (
                str(table_row["status"]) != "PREVIEWED"
                or not table_row["pending_confirmation_id"]
                or str(table_row["pending_confirmation_id"]) != confirmation_id
            ):
                raise SplitTableError(
                    409,
                    "TABLE_CHANGED_AFTER_PREVIEW",
                    "Table changed after preview or confirmation_id is invalid. Preview again.",
                )

            preview_exp = table_row["preview_expires_at"]
            if not preview_exp or now_utc >= _parse_dt(str(preview_exp)):
                raise SplitTableError(
                    409,
                    "CONFIRMATION_EXPIRED",
                    "Preview confirmation_id has expired. Please preview again.",
                )

            items = self._load_enriched_items(conn, table_id)
            if not items or not table_row["restaurant_id"]:
                raise SplitTableError(409, "TABLE_CHANGED_AFTER_PREVIEW", "Table cart is empty.")

            rest = conn.execute(
                "SELECT * FROM restaurants WHERE id = ?",
                (table_row["restaurant_id"],),
            ).fetchone()
            if rest is None:
                raise SplitTableError(404, "RESTAURANT_NOT_FOUND", "Restaurant not found.")
            open_now, reason = check_restaurant_open_now(
                bool(rest["is_open"]), str(rest["open_hours"]), now_utc
            )
            if not open_now:
                raise SplitTableError(409, "RESTAURANT_CLOSED", reason or "Restaurant is closed right now.")

            conflicts = self._check_all_items_safe_for_members(conn, table_id)
            if conflicts:
                raise SplitTableError(
                    422,
                    "SHARED_DISH_SAFETY_CONFLICT",
                    "Safety conflict detected at placement time.",
                    details={"conflicts": conflicts},
                )

            active_members = self._load_active_members(conn, table_id)
            split_mode: SplitMode = table_row["split_mode"]
            breakdown = compute_split_breakdown(split_mode, active_members, items)
            live_hash = _compute_preview_state_hash(table_row, items, active_members, breakdown)
            if live_hash != str(table_row["preview_state_hash"] or ""):
                raise SplitTableError(
                    409,
                    "TABLE_CHANGED_AFTER_PREVIEW",
                    "Table items, prices, or members changed after preview. Please preview again.",
                )

            version = int(table_row["version"])
            missing = [
                {"member_id": m["member_id"], "nickname": m["nickname"]}
                for m in active_members
                if breakdown["shares_by_member"][m["member_id"]]["approval_required"]
                and m["approved_version"] != version
            ]
            if missing:
                raise SplitTableError(
                    409,
                    "APPROVALS_REQUIRED",
                    "All required members must approve the current table version before placement.",
                    details={"missing_approvals": missing},
                )

            grand_total = int(breakdown["grand_total_paise"])
            subtotal_paise = int(breakdown["subtotal_paise"])
            if grand_total > HIGH_VALUE_THRESHOLD_PAISE and not second_confirmation:
                raise SplitTableError(
                    409,
                    "SECOND_CONFIRMATION_REQUIRED",
                    f"Group total ({format_inr(grand_total)}) exceeds ₹2,000. Explicit second host confirmation is required.",
                    details={"grand_total_paise": grand_total, "threshold_paise": HIGH_VALUE_THRESHOLD_PAISE},
                )

            # Aggregate split_items by dish_id into CartItemView-compatible JSON for `orders`.
            agg: dict[str, dict[str, Any]] = {}
            for it in items:
                did = it["dish_id"]
                if did not in agg:
                    agg[did] = {
                        "dish_id": did,
                        "dish_name": it["dish_name"],
                        "quantity": 0,
                        "unit_price_paise": it["unit_price_paise"],
                        "unit_price_rupees": it["unit_price_rupees"],
                        "line_total_paise": 0,
                        "line_total_rupees": 0.0,
                        "veg_type": it["veg_type"],
                        "jain_friendly": it["jain_friendly"],
                        "allergens": it["allergens"],
                        "spice_level": it["spice_level"],
                    }
                agg[did]["quantity"] += it["quantity"]
                agg[did]["line_total_paise"] += it["line_total_paise"]
                agg[did]["line_total_rupees"] = paise_to_rupees(agg[did]["line_total_paise"])

            max_prep = max(int(it["prep_minutes"]) for it in items)
            eta_minutes = estimate_eta_minutes(
                prep_minutes=max_prep,
                rest_lat=float(rest["lat"]),
                rest_lng=float(rest["lng"]),
                city=str(rest["city"]),
            )
            order_id = f"ord_{uuid.uuid4().hex[:14]}"
            warning_text = (
                f"Split-Table group order ({table_id}, mode={split_mode}). "
                f"Includes {TAX_RATE_LABEL} ({format_inr(breakdown['gst_paise'])}) + "
                f"{DELIVERY_FEE_LABEL} ({format_inr(breakdown['delivery_fee_paise'])})."
            )

            conn.execute(
                """
                INSERT INTO orders (
                    order_id, user_id, restaurant_id, confirmation_id, delivery_address,
                    items_json, subtotal_paise, total_paise, eta_minutes, status,
                    placed_at, status_updated_at, cancelled_at, warning
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PLACED', ?, ?, NULL, ?)
                """,
                (
                    order_id,
                    str(table_row["host_user_id"]),
                    str(table_row["restaurant_id"]),
                    confirmation_id,
                    str(table_row["delivery_address"]),
                    json.dumps(list(agg.values())),
                    subtotal_paise,
                    grand_total,
                    eta_minutes,
                    now_utc.isoformat(),
                    now_utc.isoformat(),
                    warning_text,
                ),
            )
            conn.execute(
                """
                UPDATE split_tables
                SET status = 'PLACED',
                    placed_order_id = ?,
                    updated_at = ?
                WHERE table_id = ?
                """,
                (order_id, now_utc.isoformat(), table_id),
            )
            updated_row = self._get_table_row(conn, table_id)
            view = self._build_table_view(
                conn, updated_row, now_utc, viewer_member_id=actor_id, include_private=True
            )

        return {
            "idempotent_replay": False,
            "order": {
                "order_id": order_id,
                "status": "PLACED",
                "restaurant_id": str(table_row["restaurant_id"]),
                "restaurant_name": str(rest["name"]),
                "delivery_address": str(table_row["delivery_address"]),
                "subtotal_paise": subtotal_paise,
                "subtotal_rupees": paise_to_rupees(subtotal_paise),
                "gst_paise": breakdown["gst_paise"],
                "delivery_fee_paise": breakdown["delivery_fee_paise"],
                "total_paise": grand_total,
                "total_rupees": paise_to_rupees(grand_total),
                "eta_minutes": eta_minutes,
                "eta_is_estimate": True,
                "placed_at": now_utc.isoformat(),
                "warning": warning_text,
            },
            "payment_requests": view["payment_requests"],
            "table": view,
        }
