"""Authentication, password hashing (scrypt), opaque Bearer tokens, and user profiles."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import datetime, timedelta

from app.config import ClockFn, Settings, utc_now
from app.db import Database
from app.guardrails import normalize_allergens, rupees_to_paise
from app.models import (
    AuthResponse,
    EvalTokenRequest,
    LoginRequest,
    ProfileUpdateRequest,
    SignupRequest,
    UserProfile,
)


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

    def _issue_token(self, user_id: str, now: datetime) -> str:
        raw_token = f"twg_{secrets.token_urlsafe(32)}"
        expires_at = (now + timedelta(seconds=self.settings.token_ttl_seconds)).isoformat()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO auth_tokens (token_hash, user_id, created_at, expires_at, revoked)
                VALUES (?, ?, ?, ?, 0)
                """,
                (hash_token(raw_token), user_id, now.isoformat(), expires_at),
            )
        return raw_token

    def signup(self, req: SignupRequest) -> AuthResponse:
        email = req.email.strip().lower()
        if "@" not in email or "." not in email.split("@")[-1]:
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
        except Exception as exc:
            if "UNIQUE" in str(exc).upper():
                raise AuthError(409, "EMAIL_EXISTS", "An account with this email already exists.") from exc
            raise

        token = self._issue_token(user_id, now)
        user = self.get_user(user_id)
        return AuthResponse(token=token, user=user)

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
        return self._issue_token(user_id, now)

    def authenticate_bearer(self, authorization_header: str | None) -> UserProfile:
        if not authorization_header:
            raise AuthError(401, "MISSING_TOKEN", "Authorization Bearer token is required.")
        parts = authorization_header.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise AuthError(401, "INVALID_AUTH_HEADER", "Use Authorization: Bearer <token>.")
        return self.authenticate_raw_token(parts[1].strip())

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
        current = self.get_user(user_id)
        display_name = req.display_name.strip() if req.display_name is not None else current.display_name
        address = req.address.strip() if req.address is not None else current.address
        city = req.city.strip() if req.city is not None else current.city
        lat = req.lat if req.lat is not None else current.lat
        lng = req.lng if req.lng is not None else current.lng
        diet = req.diet if req.diet is not None else current.diet
        if req.allergens is not None:
            parsed = normalize_allergens(req.allergens)
            allergens = sorted(set(parsed.canonical) | set(parsed.unknown))
        else:
            allergens = current.allergens
        budget_paise = (
            rupees_to_paise(req.budget_rupees)
            if req.budget_rupees is not None
            else current.budget_paise
        )
        with self.db.transaction() as conn:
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
        return self.get_user(user_id)

    def revoke_token(self, raw_token: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE auth_tokens SET revoked = 1 WHERE token_hash = ?",
                (hash_token(raw_token),),
            )
