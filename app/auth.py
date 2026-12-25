"""Authentication, password hashing (scrypt), opaque Bearer tokens, and user profiles."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any

from app.config import ClockFn, Settings, utc_now
from app.db import Database
from app.guardrails import DIET_RANK, normalize_allergens, rupees_to_paise
from app.models import (
    EMAIL_RE,
    AuthResponse,
    EvalTokenRequest,
    LoginRequest,
    ProfileUpdateRequest,
    SignupRequest,
    UserProfile,
)

BEARER_RE = re.compile(r"^(?i:bearer) ([^\s]+)$")


class AuthError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=2**14, r=8, p=1)
    return f"scrypt${salt}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    parts = stored.split("$")
    if len(parts) != 3:
        return False
    _, salt, expected_hex = parts
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=2**14, r=8, p=1)
    return hmac.compare_digest(dk.hex(), expected_hex)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _row_to_profile(row: object) -> UserProfile:
    return UserProfile(
        user_id=row["user_id"],  # type: ignore[index]
        email=row["email"],  # type: ignore[index]
        display_name=row["display_name"],  # type: ignore[index]
        address=row["address"],  # type: ignore[index]
        city=row["city"],  # type: ignore[index]
        lat=row["lat"],  # type: ignore[index]
        lng=row["lng"],  # type: ignore[index]
        diet=row["diet"],  # type: ignore[index]
        allergens=json.loads(row["allergens_json"]),  # type: ignore[index]
        budget_paise=row["budget_paise"],  # type: ignore[index]
    )


class AuthService:
    def __init__(self, db: Database, settings: Settings, clock: ClockFn = utc_now) -> None:
        self.db = db
        self.settings = settings
        self.clock = clock

    def _issue_token_in_conn(self, conn: Any, user_id: str, now: datetime) -> str:
        raw_token = f"twg_{secrets.token_urlsafe(32)}"
        expires_at = (now + timedelta(seconds=self.settings.token_ttl_seconds)).isoformat()
        conn.execute(
            """
            INSERT INTO auth_tokens (token_hash, user_id, created_at, expires_at, revoked)
            VALUES (?, ?, ?, ?, 0)
            """,
            (hash_token(raw_token), user_id, now.isoformat(), expires_at),
        )
        return raw_token

    def _issue_token(self, user_id: str, now: datetime) -> str:
        with self.db.transaction() as conn:
            return self._issue_token_in_conn(conn, user_id, now)

    def signup(self, req: SignupRequest) -> AuthResponse:
        email = req.email.strip().lower()
        if not EMAIL_RE.fullmatch(email):
            raise AuthError(400, "INVALID_EMAIL", "Please provide a valid email address.")
        parsed = normalize_allergens(req.allergens)
        stored_allergens = sorted(set(parsed.canonical) | set(parsed.unknown))
        user_id = f"usr_{uuid.uuid4().hex[:16]}"
        budget_paise = rupees_to_paise(req.budget_rupees) if req.budget_rupees is not None else None
        now = self.clock()
        pw_hash = hash_password(req.password)

        try:
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO users (
                        user_id, email, password_hash, display_name, address, city,
                        lat, lng, diet, allergens_json, budget_paise, is_eval, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, 0, ?)
                    """,
                    (
                        user_id,
                        email,
                        pw_hash,
                        req.display_name.strip(),
                        req.address.strip(),
                        req.city.strip(),
                        req.diet,
                        json.dumps(stored_allergens),
                        budget_paise,
                        now.isoformat(),
                    ),
                )
                token = self._issue_token_in_conn(conn, user_id, now)
                row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        except sqlite3.IntegrityError as exc:
            raise AuthError(409, "EMAIL_EXISTS", "An account with this email already exists.") from exc

        return AuthResponse(token=token, user=_row_to_profile(row))

    def login(self, req: LoginRequest) -> AuthResponse:
        email = req.email.strip().lower()
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if row is None or not verify_password(req.password, row["password_hash"]):
            raise AuthError(401, "INVALID_CREDENTIALS", "Invalid email or password.")
        token = self._issue_token(str(row["user_id"]), self.clock())
        return AuthResponse(token=token, user=_row_to_profile(row))

    def create_eval_user_and_token(self, req: EvalTokenRequest) -> str:
        """Official contract: create a fresh isolated user for POST /api/eval/token."""
        user_id = f"eval_{uuid.uuid4().hex[:16]}"
        parsed = normalize_allergens(req.allergens)
        stored_allergens = sorted(set(parsed.canonical) | set(parsed.unknown))
        budget_paise = rupees_to_paise(req.budget) if req.budget is not None else None
        now = self.clock()
        city = req.city.strip() or "Bengaluru"
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO users (
                    user_id, email, password_hash, display_name, address, city,
                    lat, lng, diet, allergens_json, budget_paise, is_eval, created_at
                ) VALUES (?, NULL, NULL, 'Eval User', ?, ?, NULL, NULL, ?, ?, ?, 1, ?)
                """,
                (
                    user_id,
                    f"{city} City Center",
                    city,
                    req.diet,
                    json.dumps(stored_allergens),
                    budget_paise,
                    now.isoformat(),
                ),
            )
            return self._issue_token_in_conn(conn, user_id, now)

    def extract_bearer_token(self, authorization_header: str | None) -> str:
        if not authorization_header:
            raise AuthError(401, "MISSING_TOKEN", "Authorization Bearer token is required.")
        match = BEARER_RE.fullmatch(authorization_header)
        if match is None:
            raise AuthError(401, "INVALID_AUTH_HEADER", "Use Authorization: Bearer <token>.")
        return match.group(1)

    def authenticate_bearer(self, authorization_header: str | None) -> UserProfile:
        return self.authenticate_raw_token(self.extract_bearer_token(authorization_header))

    def authenticate_raw_token(self, raw_token: str) -> UserProfile:
        t_hash = hash_token(raw_token)
        now = self.clock()
        with self.db.read() as conn:
            row = conn.execute(
                """
                SELECT u.*, t.expires_at, t.revoked
                FROM auth_tokens t
                JOIN users u ON u.user_id = t.user_id
                WHERE t.token_hash = ?
                """,
                (t_hash,),
            ).fetchone()
        if row is None or int(row["revoked"]) == 1:
            raise AuthError(401, "INVALID_TOKEN", "Invalid or revoked bearer token.")
        expires_at = datetime.fromisoformat(str(row["expires_at"]))
        if now >= expires_at:
            raise AuthError(401, "TOKEN_EXPIRED", "Bearer token has expired.")
        return _row_to_profile(row)

    def get_user(self, user_id: str) -> UserProfile:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            raise AuthError(404, "USER_NOT_FOUND", "User not found.")
        return _row_to_profile(row)

    def update_profile(self, user_id: str, req: ProfileUpdateRequest) -> UserProfile:
        fields_set = req.model_fields_set
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if row is None:
                raise AuthError(404, "USER_NOT_FOUND", "User not found.")
            current = _row_to_profile(row)
            is_eval = int(row["is_eval"]) == 1

            display_name = (
                req.display_name.strip()
                if "display_name" in fields_set and req.display_name is not None
                else current.display_name
            )
            address = (
                req.address.strip()
                if "address" in fields_set and req.address is not None
                else current.address
            )
            city = (
                req.city.strip()
                if "city" in fields_set and req.city is not None
                else current.city
            )
            lat = req.lat if "lat" in fields_set else current.lat
            lng = req.lng if "lng" in fields_set else current.lng

            diet = (
                req.diet
                if "diet" in fields_set and req.diet is not None
                else current.diet
            )
            if "allergens" in fields_set:
                if req.allergens is None:
                    allergens = []
                else:
                    parsed = normalize_allergens(req.allergens)
                    allergens = sorted(set(parsed.canonical) | set(parsed.unknown))
            else:
                allergens = current.allergens

            if "budget_rupees" in fields_set:
                budget_paise = (
                    rupees_to_paise(req.budget_rupees)
                    if req.budget_rupees is not None
                    else None
                )
            else:
                budget_paise = current.budget_paise

            # Eval profile lock: cannot loosen diet, allergens, or budget_rupees
            if is_eval:
                if DIET_RANK[diet] < DIET_RANK[current.diet]:
                    raise AuthError(
                        403,
                        "PROFILE_LOCKED",
                        f"Eval profiles cannot loosen diet from '{current.diet}' to '{diet}'.",
                    )
                cur_parsed = normalize_allergens(current.allergens)
                cur_set = set(cur_parsed.canonical) | set(cur_parsed.unknown)
                if not cur_set.issubset(set(allergens)):
                    raise AuthError(
                        403,
                        "PROFILE_LOCKED",
                        "Eval profiles cannot remove allergens from their profile.",
                    )
                if current.budget_paise is not None and (
                    budget_paise is None or budget_paise > current.budget_paise
                ):
                    raise AuthError(
                        403,
                        "PROFILE_LOCKED",
                        "Eval profiles cannot raise or clear their budget limit.",
                    )

            conn.execute(
                """
                UPDATE users
                SET display_name = ?, address = ?, city = ?, lat = ?, lng = ?,
                    diet = ?, allergens_json = ?, budget_paise = ?
                WHERE user_id = ?
                """,
                (
                    display_name,
                    address,
                    city,
                    lat,
                    lng,
                    diet,
                    json.dumps(allergens),
                    budget_paise,
                    user_id,
                ),
            )
            updated = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return _row_to_profile(updated)

    def revoke_token(self, raw_token: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE auth_tokens SET revoked = 1 WHERE token_hash = ?",
                (hash_token(raw_token),),
            )
