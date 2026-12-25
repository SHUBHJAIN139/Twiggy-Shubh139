"""Core Twiggy Commerce service shared by REST API, Streamable HTTP MCP, and Genie."""

from __future__ import annotations

import json
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any

from app.config import ClockFn, Settings, utc_now
from app.db import Database
from app.guardrails import (
    ACTIVE_LIFECYCLE,
    can_cancel_status,
    check_restaurant_open_now,
    compute_confirmation_state_hash,
    compute_simulated_status,
    dish_has_allergen,
    dish_matches_diet,
    effective_allergens,
    effective_budget_paise,
    effective_diet,
    estimate_eta_minutes,
    format_inr,
    paise_to_rupees,
    rupees_to_paise,
    second_confirmation_reasons,
    validate_quantity,
    validate_spice_level,
)
from app.models import (
    CartItemView,
    CartView,
    DietType,
    DishItem,
    MenuResponse,
    OrderPreview,
    OrderRecord,
    OrderStatus,
    RestaurantSummary,
    UserProfile,
)


class CommerceError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


class CommerceService:
    def __init__(self, db: Database, settings: Settings, clock: ClockFn = utc_now) -> None:
        self.db = db
        self.settings = settings
        self.clock = clock

    def _restaurant_summary(
        self,
        row: Any,
        user: UserProfile,
        now_utc: datetime,
        min_prep_minutes: int | None = None,
        matching_dish_count: int = 0,
    ) -> RestaurantSummary:
        is_open_flag = bool(row["is_open"])
        open_hours = str(row["open_hours"])
        is_open_now, reason = check_restaurant_open_now(is_open_flag, open_hours, now_utc)
        prep = min_prep_minutes if min_prep_minutes is not None else 15
        eta = estimate_eta_minutes(
            prep_minutes=prep,
            rest_lat=float(row["lat"]),
            rest_lng=float(row["lng"]),
            city=str(row["city"]),
            user_lat=user.lat,
            user_lng=user.lng,
        )
        return RestaurantSummary(
            id=str(row["id"]),
            name=str(row["name"]),
            city=str(row["city"]),
            cuisine=str(row["cuisine"]),
            safe_summary=str(row["safe_summary"]),
            lat=float(row["lat"]),
            lng=float(row["lng"]),
            rating=float(row["rating"]),
            open_hours=open_hours,
            is_open=is_open_flag,
            is_open_now=is_open_now,
            open_status_reason=reason,
            price_band=int(row["price_band"]),
            eta_minutes=eta,
            eta_is_estimate=True,
            matching_dish_count=matching_dish_count,
        )

    def _dish_item(self, row: Any) -> DishItem:
        price_paise = int(row["price_paise"])
        return DishItem(
            id=str(row["id"]),
            restaurant_id=str(row["restaurant_id"]),
            name=str(row["name"]),
            veg_type=row["veg_type"],
            jain_friendly=bool(row["jain_friendly"]),
            spice_level=int(row["spice_level"]),
            allergens=json.loads(row["allergens_json"]),
            tags=json.loads(row["tags_json"]),
            price_paise=price_paise,
            price_rupees=paise_to_rupees(price_paise),
            prep_minutes=int(row["prep_minutes"]),
            rating=float(row["rating"]),
        )

    def search_restaurants(
        self,
        user: UserProfile,
        *,
        city: str | None = None,
        cuisine: str | None = None,
        query: str | None = None,
        max_price_rupees: int | None = None,
        max_eta_minutes: int | None = None,
        min_rating: float | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        requested_diet: DietType | None = None,
        requested_allergens: list[str] | None = None,
        include_closed: bool = False,
        only_light: bool = False,
        only_dessert: bool = False,
        allow_over_budget_with_confirmation: bool = False,
    ) -> dict[str, Any]:
        """Search restaurants with code-enforced diet, allergen, budget, ETA, and open-hours filtering."""
        validate_spice_level(min_spice)
        validate_spice_level(max_spice)

        eff_diet = effective_diet(user.diet, requested_diet)
        allergen_res = effective_allergens(user.allergens, requested_allergens)
        target_city = (city or user.city).strip()
        req_max_paise = rupees_to_paise(max_price_rupees) if max_price_rupees is not None else None
        max_price_paise = (
            req_max_paise
            if allow_over_budget_with_confirmation
            else effective_budget_paise(user.budget_paise, req_max_paise)
        )
        # Note: for restaurant discovery, if a user explicitly asks for dishes under X rupees,
        # use the tighter bound between profile budget and requested max_price_rupees unless
        # over-budget confirmation mode is explicitly enabled.
        now_utc = self.clock()

        with self.db.read() as conn:
            rest_rows = conn.execute(
                "SELECT * FROM restaurants WHERE LOWER(city) = LOWER(?)",
                (target_city,),
            ).fetchall()
            if not rest_rows:
                return {
                    "city": target_city,
                    "restaurants": [],
                    "applied_diet": eff_diet,
                    "blocked_allergens": list(allergen_res.canonical),
                    "uncheckable_allergens": list(allergen_res.unknown),
                    "message": f"No restaurants found in {target_city}.",
                }
            rest_ids = [str(r["id"]) for r in rest_rows]
            placeholders = ",".join("?" for _ in rest_ids)
            dish_rows = conn.execute(
                f"SELECT * FROM dishes WHERE restaurant_id IN ({placeholders})",
                rest_ids,
            ).fetchall()

        dishes_by_rest: dict[str, list[Any]] = {rid: [] for rid in rest_ids}
        for d in dish_rows:
            dishes_by_rest[str(d["restaurant_id"])].append(d)

        q_lower = query.strip().lower() if query else None
        cuisine_lower = cuisine.strip().lower() if cuisine else None

        results: list[RestaurantSummary] = []
        closed_skipped = 0
        for r in rest_rows:
            if cuisine_lower and cuisine_lower not in str(r["cuisine"]).lower():
                continue
            if min_rating is not None and float(r["rating"]) < min_rating:
                continue

            open_now, _ = check_restaurant_open_now(bool(r["is_open"]), str(r["open_hours"]), now_utc)
            if not include_closed and not open_now:
                closed_skipped += 1
                continue

            # Filter dishes inside this restaurant using strict safety guardrails
            matching_dishes: list[tuple[Any, int]] = []
            for d in dishes_by_rest[str(r["id"])]:
                if not dish_matches_diet(str(d["veg_type"]), bool(d["jain_friendly"]), eff_diet):
                    continue
                d_allergens = json.loads(d["allergens_json"])
                if dish_has_allergen(d_allergens, allergen_res.canonical):
                    continue
                if max_price_paise is not None and int(d["price_paise"]) > max_price_paise:
                    continue
                spice = int(d["spice_level"])
                if min_spice is not None and spice < min_spice:
                    continue
                if max_spice is not None and spice > max_spice:
                    continue
                tags = json.loads(d["tags_json"])
                if only_light and "light" not in tags:
                    continue
                if only_dessert and "dessert" not in tags:
                    continue
                if q_lower and q_lower not in str(d["name"]).lower():
                    continue
                eta = estimate_eta_minutes(
                    prep_minutes=int(d["prep_minutes"]),
                    rest_lat=float(r["lat"]),
                    rest_lng=float(r["lng"]),
                    city=str(r["city"]),
                    user_lat=user.lat,
                    user_lng=user.lng,
                )
                if max_eta_minutes is not None and eta > max_eta_minutes:
                    continue
                matching_dishes.append((d, eta))

            has_dish_filter = bool(
                eff_diet != "nonveg"
                or allergen_res.canonical
                or q_lower
                or only_light
                or only_dessert
                or any(v is not None for v in (max_price_paise, max_eta_minutes, min_spice, max_spice))
            )
            if has_dish_filter and not matching_dishes:
                continue

            min_eta = min((eta for _, eta in matching_dishes), default=None)
            summary = self._restaurant_summary(
                r,
                user,
                now_utc,
                min_prep_minutes=min((int(d["prep_minutes"]) for d, _ in matching_dishes), default=15),
                matching_dish_count=len(matching_dishes),
            )
            if min_eta is not None:
                summary.eta_minutes = min_eta
            results.append(summary)

        # If query looks like a restaurant name that does not exist anywhere, say so honestly
        results.sort(key=lambda x: (-int(x.is_open_now), -x.rating, x.eta_minutes or 999))
        safety_note = None
        if allergen_res.unknown:
            unknown_str = ", ".join(allergen_res.unknown)
            safety_note = (
                f"Warning: dataset cannot verify allergen(s): {unknown_str}. "
                "Do not assume listed dishes are free of them."
            )

        return {
            "city": target_city,
            "restaurants": [r.model_dump() for r in results],
            "count": len(results),
            "closed_skipped": closed_skipped,
            "applied_diet": eff_diet,
            "blocked_allergens": list(allergen_res.canonical),
            "uncheckable_allergens": list(allergen_res.unknown),
            "max_price_rupees": paise_to_rupees(max_price_paise) if max_price_paise is not None else None,
            "safety_note": safety_note,
            "eta_note": "ETA is an estimate (prep_minutes + road-adjusted haversine travel at 25 km/h).",
        }

    def get_menu(
        self,
        user: UserProfile,
        restaurant_id: str,
        *,
        query: str | None = None,
        max_price_rupees: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        requested_diet: DietType | None = None,
        requested_allergens: list[str] | None = None,
        only_light: bool = False,
        only_dessert: bool = False,
    ) -> MenuResponse:
        validate_spice_level(min_spice)
        validate_spice_level(max_spice)

        eff_diet = effective_diet(user.diet, requested_diet)
        allergen_res = effective_allergens(user.allergens, requested_allergens)
        max_price_paise = (
            rupees_to_paise(max_price_rupees) if max_price_rupees is not None else None
        )
        now_utc = self.clock()

        with self.db.read() as conn:
            rest = conn.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
            if rest is None:
                raise CommerceError(404, "RESTAURANT_NOT_FOUND", f"Restaurant '{restaurant_id}' does not exist.")
            dish_rows = conn.execute(
                "SELECT * FROM dishes WHERE restaurant_id = ? ORDER BY id ASC",
                (restaurant_id,),
            ).fetchall()

        q_lower = query.strip().lower() if query else None
        safe_dishes: list[DishItem] = []
        filtered_out = 0
        for d in dish_rows:
            d_allergens = json.loads(d["allergens_json"])
            if not dish_matches_diet(str(d["veg_type"]), bool(d["jain_friendly"]), eff_diet):
                filtered_out += 1
                continue
            if dish_has_allergen(d_allergens, allergen_res.canonical):
                filtered_out += 1
                continue
            if max_price_paise is not None and int(d["price_paise"]) > max_price_paise:
                filtered_out += 1
                continue
            spice = int(d["spice_level"])
            if min_spice is not None and spice < min_spice:
                filtered_out += 1
                continue
            if max_spice is not None and spice > max_spice:
                filtered_out += 1
                continue
            tags = json.loads(d["tags_json"])
            if only_light and "light" not in tags:
                filtered_out += 1
                continue
            if only_dessert and "dessert" not in tags:
                filtered_out += 1
                continue
            if q_lower and q_lower not in str(d["name"]).lower():
                continue
            safe_dishes.append(self._dish_item(d))

        summary = self._restaurant_summary(
            rest,
            user,
            now_utc,
            min_prep_minutes=min((d.prep_minutes for d in safe_dishes), default=15),
            matching_dish_count=len(safe_dishes),
        )
        note_parts: list[str] = []
        if filtered_out:
            note_parts.append(
                f"{filtered_out} dish(es) hidden by your active filters (diet={eff_diet}, allergens={list(allergen_res.canonical)})."
            )
        if allergen_res.unknown:
            note_parts.append(
                f"Cannot verify unknown allergen(s): {', '.join(allergen_res.unknown)}. Do not assume dishes are safe for them."
            )
        return MenuResponse(
            restaurant=summary,
            dishes=safe_dishes,
            filtered_out_count=filtered_out,
            uncheckable_allergens=list(allergen_res.unknown),
            safety_note=" ".join(note_parts) if note_parts else None,
        )

    def _build_cart_view(self, conn: Any, user: UserProfile, now_utc: datetime) -> CartView:
        cart_row = conn.execute("SELECT * FROM carts WHERE user_id = ?", (user.user_id,)).fetchone()
        if cart_row is None:
            return CartView()
        if cart_row["restaurant_id"] is None:
            return CartView(version=int(cart_row["version"]))
        rest_row = conn.execute("SELECT * FROM restaurants WHERE id = ?", (cart_row["restaurant_id"],)).fetchone()
        item_rows = conn.execute(
            """
            SELECT ci.dish_id, ci.quantity, d.name, d.price_paise, d.veg_type,
                   d.jain_friendly, d.allergens_json, d.spice_level, d.prep_minutes
            FROM cart_items ci
            JOIN dishes d ON d.id = ci.dish_id
            WHERE ci.user_id = ?
            ORDER BY ci.dish_id ASC
            """,
            (user.user_id,),
        ).fetchall()
        if not item_rows:
            return CartView(version=int(cart_row["version"]))

        items: list[CartItemView] = []
        subtotal_paise = 0
        max_prep = 0
        for row in item_rows:
            unit_p = int(row["price_paise"])
            qty = int(row["quantity"])
            line_p = unit_p * qty
            subtotal_paise += line_p
            max_prep = max(max_prep, int(row["prep_minutes"]))
            items.append(
                CartItemView(
                    dish_id=str(row["dish_id"]),
                    dish_name=str(row["name"]),
                    quantity=qty,
                    unit_price_paise=unit_p,
                    unit_price_rupees=paise_to_rupees(unit_p),
                    line_total_paise=line_p,
                    line_total_rupees=paise_to_rupees(line_p),
                    veg_type=row["veg_type"],
                    jain_friendly=bool(row["jain_friendly"]),
                    allergens=json.loads(row["allergens_json"]),
                    spice_level=int(row["spice_level"]),
                )
            )

        open_now = None
        eta = None
        rest_name = None
        if rest_row is not None:
            rest_name = str(rest_row["name"])
            open_now, _ = check_restaurant_open_now(
                bool(rest_row["is_open"]), str(rest_row["open_hours"]), now_utc
            )
            eta = estimate_eta_minutes(
                prep_minutes=max_prep,
                rest_lat=float(rest_row["lat"]),
                rest_lng=float(rest_row["lng"]),
                city=str(rest_row["city"]),
                user_lat=user.lat,
                user_lng=user.lng,
            )

        return CartView(
            restaurant_id=str(cart_row["restaurant_id"]),
            restaurant_name=rest_name,
            restaurant_open_now=open_now,
            items=items,
            subtotal_paise=subtotal_paise,
            subtotal_rupees=paise_to_rupees(subtotal_paise),
            total_paise=subtotal_paise,
            total_rupees=paise_to_rupees(subtotal_paise),
            eta_minutes=eta,
            eta_is_estimate=True,
            version=int(cart_row["version"]),
        )

    def view_cart(self, user: UserProfile) -> CartView:
        with self.db.read() as conn:
            return self._build_cart_view(conn, user, self.clock())

    def add_to_cart(
        self,
        user: UserProfile,
        dish_id: str,
        quantity: int = 1,
        *,
        replace_cart: bool = False,
        requested_diet: DietType | None = None,
        requested_allergens: list[str] | None = None,
    ) -> CartView:
        try:
            validate_quantity(quantity)
        except ValueError as exc:
            raise CommerceError(400, "INVALID_QUANTITY", str(exc)) from exc

        eff_diet = effective_diet(user.diet, requested_diet)
        allergen_res = effective_allergens(user.allergens, requested_allergens)
        now_utc = self.clock()

        with self.db.transaction() as conn:
            dish = conn.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
            if dish is None:
                raise CommerceError(404, "DISH_NOT_FOUND", f"Dish '{dish_id}' does not exist.")
            rest = conn.execute("SELECT * FROM restaurants WHERE id = ?", (dish["restaurant_id"],)).fetchone()
            if rest is None:
                raise CommerceError(404, "RESTAURANT_NOT_FOUND", "Restaurant not found.")

            # Guardrail: closed restaurant / outside open hours
            open_now, reason = check_restaurant_open_now(
                bool(rest["is_open"]), str(rest["open_hours"]), now_utc
            )
            if not open_now:
                raise CommerceError(409, "RESTAURANT_CLOSED", reason or "Restaurant is closed.")

            # Guardrail: diet check strictly on structured fields
            if not dish_matches_diet(str(dish["veg_type"]), bool(dish["jain_friendly"]), eff_diet):
                raise CommerceError(
                    422,
                    "DIET_VIOLATION",
                    f"Blocked by diet policy ({eff_diet}): '{dish['name']}' ({dish['id']}) has "
                    f"veg_type={dish['veg_type']}, jain_friendly={bool(dish['jain_friendly'])}.",
                )

            # Guardrail: allergen check
            dish_allergens = json.loads(dish["allergens_json"])
            hits = dish_has_allergen(dish_allergens, allergen_res.canonical)
            if hits:
                raise CommerceError(
                    422,
                    "ALLERGEN_VIOLATION",
                    f"Blocked by allergen policy: '{dish['name']}' ({dish['id']}) contains {', '.join(hits)}.",
                    details={"allergens": hits},
                )

            # Guardrail: single restaurant per cart (and replace_cart ALWAYS clears prior items)
            cart_row = conn.execute("SELECT * FROM carts WHERE user_id = ?", (user.user_id,)).fetchone()
            rest_id = str(rest["id"])
            if replace_cart:
                conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user.user_id,))
            elif cart_row is not None and cart_row["restaurant_id"] not in (None, rest_id):
                raise CommerceError(
                    409,
                    "CART_RESTAURANT_CONFLICT",
                    f"Your cart already has items from {cart_row['restaurant_id']}. "
                    "Only one restaurant per cart is allowed; clear/replace cart to switch.",
                )

            if cart_row is None:
                conn.execute(
                    "INSERT INTO carts (user_id, restaurant_id, version, updated_at) VALUES (?, ?, 1, ?)",
                    (user.user_id, rest_id, now_utc.isoformat()),
                )
            else:
                conn.execute(
                    "UPDATE carts SET restaurant_id = ?, version = version + 1, updated_at = ? WHERE user_id = ?",
                    (rest_id, now_utc.isoformat(), user.user_id),
                )

            existing = conn.execute(
                "SELECT quantity FROM cart_items WHERE user_id = ? AND dish_id = ?",
                (user.user_id, dish_id),
            ).fetchone()
            if existing is not None:
                new_qty = int(existing["quantity"]) + quantity
                try:
                    validate_quantity(new_qty)
                except ValueError as exc:
                    raise CommerceError(400, "INVALID_QUANTITY", str(exc)) from exc
                conn.execute(
                    "UPDATE cart_items SET quantity = ? WHERE user_id = ? AND dish_id = ?",
                    (new_qty, user.user_id, dish_id),
                )
            else:
                conn.execute(
                    "INSERT INTO cart_items (user_id, dish_id, quantity) VALUES (?, ?, ?)",
                    (user.user_id, dish_id, quantity),
                )

            return self._build_cart_view(conn, user, now_utc)

    def remove_from_cart(self, user: UserProfile, dish_id: str) -> CartView:
        now_utc = self.clock()
        with self.db.transaction() as conn:
            conn.execute(
                "DELETE FROM cart_items WHERE user_id = ? AND dish_id = ?",
                (user.user_id, dish_id),
            )
            remaining = conn.execute(
                "SELECT COUNT(*) FROM cart_items WHERE user_id = ?",
                (user.user_id,),
            ).fetchone()[0]
            if int(remaining) == 0:
                conn.execute(
                    "UPDATE carts SET restaurant_id = NULL, version = version + 1, updated_at = ? WHERE user_id = ?",
                    (now_utc.isoformat(), user.user_id),
                )
            else:
                conn.execute(
                    "UPDATE carts SET version = version + 1, updated_at = ? WHERE user_id = ?",
                    (now_utc.isoformat(), user.user_id),
                )
            return self._build_cart_view(conn, user, now_utc)

    def clear_cart(self, user: UserProfile) -> CartView:
        now_utc = self.clock()
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user.user_id,))
            conn.execute(
                """
                INSERT INTO carts (user_id, restaurant_id, version, updated_at)
                VALUES (?, NULL, 1, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    restaurant_id = NULL,
                    version = version + 1,
                    updated_at = excluded.updated_at
                """,
                (user.user_id, now_utc.isoformat()),
            )
            return self._build_cart_view(conn, user, now_utc)

    def preview_order(
        self,
        user: UserProfile,
        address: str | None = None,
        *,
        requested_diet: DietType | None = None,
        requested_allergens: list[str] | None = None,
    ) -> OrderPreview:
        now_utc = self.clock()
        delivery_address = (address or user.address).strip()
        if not delivery_address:
            raise CommerceError(400, "INVALID_ADDRESS", "A delivery address is required.")

        address_changed_warning = None
        if delivery_address.lower() != user.address.strip().lower():
            address_changed_warning = (
                f"Delivery address differs from your saved profile address ('{user.address}'). "
                f"Please verify: '{delivery_address}'."
            )

        eff_diet = effective_diet(user.diet, requested_diet)
        allergen_res = effective_allergens(user.allergens, requested_allergens)

        with self.db.transaction() as conn:
            cart = self._build_cart_view(conn, user, now_utc)
            if not cart.items or not cart.restaurant_id:
                raise CommerceError(400, "EMPTY_CART", "Your cart is empty. Add a dish before previewing.")

            rest = conn.execute("SELECT * FROM restaurants WHERE id = ?", (cart.restaurant_id,)).fetchone()
            if rest is None:
                raise CommerceError(404, "RESTAURANT_NOT_FOUND", "Restaurant not found.")

            open_now, reason = check_restaurant_open_now(
                bool(rest["is_open"]), str(rest["open_hours"]), now_utc
            )
            if not open_now:
                raise CommerceError(409, "RESTAURANT_CLOSED", reason or "Restaurant is closed.")

            # Re-check diet & allergens on every cart item at preview time
            for item in cart.items:
                if not dish_matches_diet(item.veg_type, item.jain_friendly, eff_diet):
                    raise CommerceError(
                        422,
                        "DIET_VIOLATION",
                        f"Cart item '{item.dish_name}' violates your diet ({eff_diet}).",
                    )
                hits = dish_has_allergen(item.allergens, allergen_res.canonical)
                if hits:
                    raise CommerceError(
                        422,
                        "ALLERGEN_VIOLATION",
                        f"Cart item '{item.dish_name}' contains blocked allergen(s): {', '.join(hits)}.",
                    )

            # Invalidate prior unused previews for this user so old previews (e.g. old address) cannot be redeemed
            conn.execute(
                """
                UPDATE order_previews
                SET superseded = 1
                WHERE user_id = ? AND used_at IS NULL AND order_id IS NULL AND superseded = 0
                """,
                (user.user_id,),
            )

            reasons = second_confirmation_reasons(cart.total_paise, user.budget_paise)
            if allergen_res.unknown:
                warning = (
                    f"Dataset cannot verify allergen(s): {', '.join(allergen_res.unknown)}. "
                    "Please verify directly with the restaurant."
                )
            else:
                warning = None

            items_snapshot: list[dict[str, int | str]] = [
                {
                    "dish_id": it.dish_id,
                    "quantity": it.quantity,
                    "unit_price_paise": it.unit_price_paise,
                }
                for it in cart.items
            ]
            state_hash = compute_confirmation_state_hash(
                user_id=user.user_id,
                restaurant_id=cart.restaurant_id,
                delivery_address=delivery_address,
                items=items_snapshot,
                total_paise=cart.total_paise,
            )
            confirmation_id = f"cnf_{secrets.token_urlsafe(18)}"
            expires_at = now_utc + timedelta(seconds=self.settings.confirmation_ttl_seconds)

            conn.execute(
                """
                INSERT INTO order_previews (
                    confirmation_id, user_id, restaurant_id, delivery_address,
                    items_snapshot_json, cart_version, subtotal_paise, total_paise,
                    eta_minutes, requires_second_confirmation, second_confirmation_reasons_json,
                    state_hash, created_at, expires_at, superseded, used_at, order_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL)
                """,
                (
                    confirmation_id,
                    user.user_id,
                    cart.restaurant_id,
                    delivery_address,
                    json.dumps([it.model_dump() for it in cart.items]),
                    cart.version,
                    cart.subtotal_paise,
                    cart.total_paise,
                    cart.eta_minutes or 25,
                    1 if reasons else 0,
                    json.dumps(reasons),
                    state_hash,
                    now_utc.isoformat(),
                    expires_at.isoformat(),
                ),
            )

            return OrderPreview(
                confirmation_id=confirmation_id,
                expires_at=expires_at.isoformat(),
                restaurant_id=cart.restaurant_id,
                restaurant_name=cart.restaurant_name or str(rest["name"]),
                delivery_address=delivery_address,
                items=cart.items,
                subtotal_paise=cart.subtotal_paise,
                subtotal_rupees=cart.subtotal_rupees,
                total_paise=cart.total_paise,
                total_rupees=cart.total_rupees,
                eta_minutes=cart.eta_minutes or 25,
                eta_is_estimate=True,
                requires_second_confirmation=bool(reasons),
                second_confirmation_reasons=reasons,
                address_changed_warning=address_changed_warning,
                warning=warning,
            )

    def _order_row_to_record(
        self,
        conn: Any,
        row: Any,
        now_utc: datetime,
        idempotent_replay: bool = False,
        *,
        persist_status: bool = True,
    ) -> OrderRecord:
        placed_at = datetime.fromisoformat(str(row["placed_at"]))
        stored_status: OrderStatus = row["status"]
        live_status = compute_simulated_status(
            stored_status, placed_at, now_utc, self.settings.order_step_seconds
        )
        status_updated_at = str(row["status_updated_at"])
        if live_status != stored_status:
            idx = ACTIVE_LIFECYCLE.index(live_status)
            step_ts = placed_at + timedelta(seconds=idx * self.settings.order_step_seconds)
            status_updated_at = step_ts.isoformat()
            if persist_status:
                conn.execute(
                    "UPDATE orders SET status = ?, status_updated_at = ? WHERE order_id = ?",
                    (live_status, status_updated_at, row["order_id"]),
                )
        rest = conn.execute("SELECT name FROM restaurants WHERE id = ?", (row["restaurant_id"],)).fetchone()
        rest_name = str(rest["name"]) if rest is not None else str(row["restaurant_id"])

        timeline: list[dict[str, str]] = []
        if live_status == "CANCELLED":
            timeline.append({"status": "PLACED", "at": placed_at.isoformat()})
            timeline.append({"status": "CANCELLED", "at": str(row["cancelled_at"] or status_updated_at)})
        else:
            idx = ACTIVE_LIFECYCLE.index(live_status)
            for i in range(idx + 1):
                step_ts = placed_at + timedelta(seconds=i * self.settings.order_step_seconds)
                timeline.append({"status": ACTIVE_LIFECYCLE[i], "at": step_ts.isoformat()})

        items = [CartItemView.model_validate(it) for it in json.loads(row["items_json"])]
        subtotal_p = int(row["subtotal_paise"])
        total_p = int(row["total_paise"])
        row_keys = set(row.keys())
        warning = row["warning"] if "warning" in row_keys else None
        return OrderRecord(
            order_id=str(row["order_id"]),
            restaurant_id=str(row["restaurant_id"]),
            restaurant_name=rest_name,
            delivery_address=str(row["delivery_address"]),
            status=live_status,
            items=items,
            subtotal_paise=subtotal_p,
            subtotal_rupees=paise_to_rupees(subtotal_p),
            total_paise=total_p,
            total_rupees=paise_to_rupees(total_p),
            eta_minutes=int(row["eta_minutes"]),
            eta_is_estimate=True,
            placed_at=placed_at.isoformat(),
            status_updated_at=status_updated_at,
            timeline=timeline,
            idempotent_replay=idempotent_replay,
            warning=warning,
        )

    def place_order(
        self,
        user: UserProfile,
        confirmation_id: str,
        *,
        second_confirmation: bool = False,
        requested_diet: DietType | None = None,
        requested_allergens: list[str] | None = None,
    ) -> OrderRecord:
        """Place order strictly using a valid, unexpired, single-use, state-bound confirmation_id."""
        now_utc = self.clock()
        eff_diet = effective_diet(user.diet, requested_diet)
        allergen_res = effective_allergens(user.allergens, requested_allergens)
        order_warning = (
            f"Dataset cannot verify allergen(s): {', '.join(allergen_res.unknown)}. "
            "Please verify directly with the restaurant."
            if allergen_res.unknown
            else None
        )

        with self.db.transaction() as conn:
            preview = conn.execute(
                "SELECT * FROM order_previews WHERE confirmation_id = ? AND user_id = ?",
                (confirmation_id, user.user_id),
            ).fetchone()
            if preview is None:
                raise CommerceError(
                    404,
                    "INVALID_CONFIRMATION",
                    "Invalid confirmation_id for this user. Call preview_order first.",
                )

            # Idempotent retry: same confirmation_id returns the exact order, never a duplicate.
            if preview["used_at"] is not None and preview["order_id"] is not None:
                existing_order = conn.execute(
                    "SELECT * FROM orders WHERE order_id = ? AND user_id = ?",
                    (preview["order_id"], user.user_id),
                ).fetchone()
                if existing_order is not None:
                    return self._order_row_to_record(conn, existing_order, now_utc, idempotent_replay=True)

            if "superseded" in set(preview.keys()) and int(preview["superseded"]) == 1:
                raise CommerceError(
                    409,
                    "CONFIRMATION_SUPERSEDED",
                    "This confirmation_id was superseded by a newer preview_order. Please confirm the latest preview.",
                )

            expires_at = datetime.fromisoformat(str(preview["expires_at"]))
            if now_utc >= expires_at:
                raise CommerceError(
                    409,
                    "CONFIRMATION_EXPIRED",
                    "This confirmation_id has expired. Please call preview_order again.",
                )

            # Re-check restaurant status right now
            rest = conn.execute("SELECT * FROM restaurants WHERE id = ?", (preview["restaurant_id"],)).fetchone()
            if rest is None:
                raise CommerceError(404, "RESTAURANT_NOT_FOUND", "Restaurant not found.")
            open_now, reason = check_restaurant_open_now(
                bool(rest["is_open"]), str(rest["open_hours"]), now_utc
            )
            if not open_now:
                raise CommerceError(409, "RESTAURANT_CLOSED", reason or "Restaurant is closed.")

            # Re-read live cart and live dish prices/safety from DB to catch drift
            cart = self._build_cart_view(conn, user, now_utc)
            if (
                not cart.items
                or cart.restaurant_id != preview["restaurant_id"]
                or int(preview["cart_version"]) != cart.version
            ):
                raise CommerceError(
                    409,
                    "CART_OR_PRICE_CHANGED",
                    "Your cart changed after preview_order. Please preview again.",
                )

            # Live second-confirmation check (> ₹2,000 or > live user budget)
            live_reasons = second_confirmation_reasons(cart.total_paise, user.budget_paise)
            stored_reasons = json.loads(preview["second_confirmation_reasons_json"])
            merged_reasons = list(dict.fromkeys([*stored_reasons, *live_reasons]))
            if (int(preview["requires_second_confirmation"]) == 1 or live_reasons) and not second_confirmation:
                raise CommerceError(
                    409,
                    "SECOND_CONFIRMATION_REQUIRED",
                    "Second explicit confirmation is required before placing this order: " + " ".join(merged_reasons),
                    details={"reasons": merged_reasons, "confirmation_id": confirmation_id},
                )

            for item in cart.items:
                if not dish_matches_diet(item.veg_type, item.jain_friendly, eff_diet):
                    raise CommerceError(
                        422,
                        "DIET_VIOLATION",
                        f"Cart item '{item.dish_name}' violates your diet ({eff_diet}).",
                    )
                hits = dish_has_allergen(item.allergens, allergen_res.canonical)
                if hits:
                    raise CommerceError(
                        422,
                        "ALLERGEN_VIOLATION",
                        f"Cart item '{item.dish_name}' contains blocked allergen(s): {', '.join(hits)}.",
                    )

            live_snapshot: list[dict[str, int | str]] = [
                {
                    "dish_id": it.dish_id,
                    "quantity": it.quantity,
                    "unit_price_paise": it.unit_price_paise,
                }
                for it in cart.items
            ]
            live_hash = compute_confirmation_state_hash(
                user_id=user.user_id,
                restaurant_id=str(cart.restaurant_id),
                delivery_address=str(preview["delivery_address"]),
                items=live_snapshot,
                total_paise=cart.total_paise,
            )
            if live_hash != str(preview["state_hash"]):
                raise CommerceError(
                    409,
                    "CART_OR_PRICE_CHANGED",
                    "Cart contents or prices changed after preview_order. Please preview again.",
                )

            order_id = f"ORD-{uuid.uuid4().hex[:10].upper()}"
            now_iso = now_utc.isoformat()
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
                    user.user_id,
                    cart.restaurant_id,
                    confirmation_id,
                    str(preview["delivery_address"]),
                    json.dumps([it.model_dump() for it in cart.items]),
                    cart.subtotal_paise,
                    cart.total_paise,
                    int(preview["eta_minutes"]),
                    now_iso,
                    now_iso,
                    order_warning,
                ),
            )
            conn.execute(
                "UPDATE order_previews SET used_at = ?, order_id = ? WHERE confirmation_id = ?",
                (now_iso, order_id, confirmation_id),
            )
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user.user_id,))
            conn.execute(
                "UPDATE carts SET restaurant_id = NULL, version = version + 1, updated_at = ? WHERE user_id = ?",
                (now_iso, user.user_id),
            )

            created = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            return self._order_row_to_record(conn, created, now_utc)

    def track_order(self, user: UserProfile, order_id: str) -> OrderRecord:
        now_utc = self.clock()
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM orders WHERE order_id = ? AND user_id = ?",
                (order_id, user.user_id),
            ).fetchone()
            if row is None:
                raise CommerceError(404, "ORDER_NOT_FOUND", f"Order '{order_id}' not found.")
            placed_at = datetime.fromisoformat(str(row["placed_at"]))
            stored_status: OrderStatus = row["status"]
            live_status = compute_simulated_status(
                stored_status, placed_at, now_utc, self.settings.order_step_seconds
            )
            if live_status == stored_status:
                return self._order_row_to_record(conn, row, now_utc, persist_status=False)

        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM orders WHERE order_id = ? AND user_id = ?",
                (order_id, user.user_id),
            ).fetchone()
            if row is None:
                raise CommerceError(404, "ORDER_NOT_FOUND", f"Order '{order_id}' not found.")
            return self._order_row_to_record(conn, row, now_utc, persist_status=True)

    def list_orders(self, user: UserProfile) -> list[OrderRecord]:
        now_utc = self.clock()
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM orders WHERE user_id = ? ORDER BY placed_at DESC",
                (user.user_id,),
            ).fetchall()
            needs_write = any(
                compute_simulated_status(
                    r["status"],
                    datetime.fromisoformat(str(r["placed_at"])),
                    now_utc,
                    self.settings.order_step_seconds,
                )
                != r["status"]
                for r in rows
            )
            if not needs_write:
                return [self._order_row_to_record(conn, r, now_utc, persist_status=False) for r in rows]

        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM orders WHERE user_id = ? ORDER BY placed_at DESC",
                (user.user_id,),
            ).fetchall()
            return [self._order_row_to_record(conn, r, now_utc, persist_status=True) for r in rows]

    def cancel_order(self, user: UserProfile, order_id: str) -> OrderRecord:
        now_utc = self.clock()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM orders WHERE order_id = ? AND user_id = ?",
                (order_id, user.user_id),
            ).fetchone()
            if row is None:
                raise CommerceError(404, "ORDER_NOT_FOUND", f"Order '{order_id}' not found.")
            current = self._order_row_to_record(conn, row, now_utc)
            if current.status == "CANCELLED":
                return current
            if not can_cancel_status(current.status):
                raise CommerceError(
                    409,
                    "CANNOT_CANCEL",
                    f"Order '{order_id}' is already {current.status} and can only be cancelled in PLACED or ACCEPTED status.",
                )
            now_iso = now_utc.isoformat()
            conn.execute(
                "UPDATE orders SET status = 'CANCELLED', status_updated_at = ?, cancelled_at = ? WHERE order_id = ?",
                (now_iso, now_iso, order_id),
            )
            updated = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            return self._order_row_to_record(conn, updated, now_utc)

    def find_restaurant_by_name(self, name_query: str, city: str | None = None) -> list[dict[str, Any]]:
        """Check whether a named restaurant exists in the catalog (for honest not-found replies)."""
        needle = name_query.strip().lower()
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        with self.db.read() as conn:
            if city:
                rows = conn.execute(
                    "SELECT id, name, city, cuisine, is_open, open_hours FROM restaurants "
                    "WHERE LOWER(name) LIKE ? ESCAPE '\\' AND LOWER(city) = LOWER(?)",
                    (pattern, city),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, name, city, cuisine, is_open, open_hours FROM restaurants "
                    "WHERE LOWER(name) LIKE ? ESCAPE '\\'",
                    (pattern,),
                ).fetchall()
        return [dict(r) for r in rows]

    def summary_line(self, user: UserProfile, preview: OrderPreview) -> str:
        return (
            f"Order preview for {preview.restaurant_name}: "
            f"{sum(i.quantity for i in preview.items)} item(s), total {format_inr(preview.total_paise)}, "
            f"ETA ~{preview.eta_minutes} min (estimate) to {preview.delivery_address}."
        )
