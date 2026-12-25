"""Deterministic safe-cart solver that finds valid carts and explains blocking constraints."""

from __future__ import annotations

import json
from typing import Any

from app.config import HIGH_VALUE_THRESHOLD_PAISE, ClockFn, utc_now
from app.db import Database
from app.guardrails import (
    check_restaurant_open_now,
    dish_has_allergen,
    dish_matches_diet,
    effective_allergens,
    effective_budget_paise,
    effective_diet,
    estimate_eta_minutes,
    paise_to_rupees,
    rupees_to_paise,
    validate_spice_level,
)
from app.models import SolverRequest, UserProfile


class SafeCartSolver:
    def __init__(self, db: Database, clock: ClockFn = utc_now) -> None:
        self.db = db
        self.clock = clock

    def solve(
        self,
        user: UserProfile,
        req: SolverRequest,
        *,
        allow_over_budget_with_confirmation: bool = False,
    ) -> dict[str, Any]:
        """Find safe single-dish carts matching all constraints, or pinpoint blocking rules."""
        validate_spice_level(req.min_spice)
        validate_spice_level(req.max_spice)

        target_city = (req.city or user.city).strip()
        eff_diet = effective_diet(user.diet, req.tighter_diet)
        allergen_res = effective_allergens(user.allergens, req.extra_allergens)
        req_max_paise = rupees_to_paise(req.max_total_rupees) if req.max_total_rupees is not None else None
        max_total_paise = (
            req_max_paise
            if allow_over_budget_with_confirmation
            else effective_budget_paise(user.budget_paise, req_max_paise)
        )
        now_utc = self.clock()

        with self.db.read() as conn:
            rest_rows = conn.execute(
                "SELECT * FROM restaurants WHERE LOWER(city) = LOWER(?)",
                (target_city,),
            ).fetchall()
            rest_map = {str(r["id"]): r for r in rest_rows}
            if not rest_map:
                return {
                    "found": False,
                    "candidates": [],
                    "blocking_constraints": [f"No restaurants exist in city '{target_city}'."],
                    "alternatives": [],
                    "applied_diet": eff_diet,
                    "blocked_allergens": list(allergen_res.canonical),
                    "uncheckable_allergens": list(allergen_res.unknown),
                }
            placeholders = ",".join("?" for _ in rest_map)
            dish_rows = conn.execute(
                f"SELECT * FROM dishes WHERE restaurant_id IN ({placeholders})",
                list(rest_map.keys()),
            ).fetchall()

        query_lower = req.dish_query.strip().lower() if req.dish_query else None
        cuisine_lower = req.cuisine.strip().lower() if req.cuisine else None

        # Track step-by-step elimination counts to identify the exact blocker
        stats = {
            "total_in_city": len(dish_rows),
            "after_cuisine_or_query": 0,
            "after_open": 0,
            "after_diet": 0,
            "after_allergen": 0,
            "after_spice_tags": 0,
            "after_eta": 0,
            "after_budget": 0,
        }
        blocked_by: dict[str, int] = {
            "cuisine_or_query": 0,
            "closed_restaurant": 0,
            "diet": 0,
            "allergen": 0,
            "spice_or_tag": 0,
            "eta": 0,
            "budget": 0,
        }
        candidates: list[dict[str, Any]] = []
        safe_alternatives: list[dict[str, Any]] = []

        for d in dish_rows:
            rest = rest_map[str(d["restaurant_id"])]
            d_name = str(d["name"])
            d_cuisine = str(rest["cuisine"])
            d_allergens = json.loads(d["allergens_json"])
            d_tags = json.loads(d["tags_json"])
            open_now, _ = check_restaurant_open_now(bool(rest["is_open"]), str(rest["open_hours"]), now_utc)
            eta = estimate_eta_minutes(
                int(d["prep_minutes"]),
                float(rest["lat"]),
                float(rest["lng"]),
                str(rest["city"]),
                user.lat,
                user.lng,
            )
            total_paise = int(d["price_paise"]) * req.servings
            diet_ok = dish_matches_diet(str(d["veg_type"]), bool(d["jain_friendly"]), eff_diet)
            allergen_hits = dish_has_allergen(d_allergens, allergen_res.canonical)

            if open_now and diet_ok and not allergen_hits:
                safe_alternatives.append(
                    {
                        "dish_id": str(d["id"]),
                        "dish_name": d_name,
                        "restaurant_id": str(rest["id"]),
                        "restaurant_name": str(rest["name"]),
                        "cuisine": d_cuisine,
                        "servings": req.servings,
                        "unit_price_rupees": paise_to_rupees(int(d["price_paise"])),
                        "total_paise": total_paise,
                        "total_rupees": paise_to_rupees(total_paise),
                        "eta_minutes": eta,
                        "spice_level": int(d["spice_level"]),
                        "rating": float(d["rating"]),
                        "tags": d_tags,
                        "requires_second_confirmation": total_paise > HIGH_VALUE_THRESHOLD_PAISE
                        or (user.budget_paise is not None and total_paise > user.budget_paise),
                    }
                )

            if cuisine_lower and cuisine_lower not in d_cuisine.lower():
                blocked_by["cuisine_or_query"] += 1
                continue
            if query_lower and query_lower not in d_name.lower() and query_lower not in d_cuisine.lower():
                blocked_by["cuisine_or_query"] += 1
                continue
            stats["after_cuisine_or_query"] += 1

            if not open_now:
                blocked_by["closed_restaurant"] += 1
                continue
            stats["after_open"] += 1

            if not diet_ok:
                blocked_by["diet"] += 1
                continue
            stats["after_diet"] += 1

            if allergen_hits:
                blocked_by["allergen"] += 1
                continue
            stats["after_allergen"] += 1

            spice = int(d["spice_level"])
            if req.min_spice is not None and spice < req.min_spice:
                blocked_by["spice_or_tag"] += 1
                continue
            if req.max_spice is not None and spice > req.max_spice:
                blocked_by["spice_or_tag"] += 1
                continue
            if req.light_only and "light" not in d_tags:
                blocked_by["spice_or_tag"] += 1
                continue
            if req.dessert_only and "dessert" not in d_tags:
                blocked_by["spice_or_tag"] += 1
                continue
            stats["after_spice_tags"] += 1

            if req.max_eta_minutes is not None and eta > req.max_eta_minutes:
                blocked_by["eta"] += 1
                continue
            stats["after_eta"] += 1

            if max_total_paise is not None and total_paise > max_total_paise:
                blocked_by["budget"] += 1
                continue
            stats["after_budget"] += 1

            candidates.append(
                {
                    "dish_id": str(d["id"]),
                    "dish_name": d_name,
                    "restaurant_id": str(rest["id"]),
                    "restaurant_name": str(rest["name"]),
                    "cuisine": d_cuisine,
                    "servings": req.servings,
                    "unit_price_rupees": paise_to_rupees(int(d["price_paise"])),
                    "total_paise": total_paise,
                    "total_rupees": paise_to_rupees(total_paise),
                    "eta_minutes": eta,
                    "spice_level": spice,
                    "rating": float(d["rating"]),
                    "tags": d_tags,
                    "requires_second_confirmation": total_paise > HIGH_VALUE_THRESHOLD_PAISE
                    or (user.budget_paise is not None and total_paise > user.budget_paise),
                }
            )

        candidates.sort(key=lambda c: (-float(c["rating"]), int(c["eta_minutes"]), int(c["total_paise"])))
        blocking_constraints: list[str] = []
        if not candidates:
            if stats["after_cuisine_or_query"] == 0:
                what = req.dish_query or req.cuisine or "requested dish"
                blocking_constraints.append(f"No '{what}' dishes exist in {target_city}.")
            elif stats["after_open"] == 0:
                blocking_constraints.append(
                    f"All {stats['after_cuisine_or_query']} matching dish(es) are at currently closed restaurants."
                )
            elif stats["after_diet"] == 0:
                blocking_constraints.append(
                    f"Diet constraint ({eff_diet}) blocked all {stats['after_open']} open matching dish(es)."
                )
            elif stats["after_allergen"] == 0:
                blocking_constraints.append(
                    f"Allergen constraint ({', '.join(allergen_res.canonical)}) blocked all {stats['after_diet']} diet-safe dish(es)."
                )
            elif stats["after_spice_tags"] == 0:
                blocking_constraints.append(
                    "Spice-level or course/light tag filter blocked all remaining safe dish(es)."
                )
            elif stats["after_eta"] == 0:
                blocking_constraints.append(
                    f"ETA limit (<= {req.max_eta_minutes} min) blocked all remaining safe dish(es)."
                )
            elif stats["after_budget"] == 0 and max_total_paise is not None:
                blocking_constraints.append(
                    f"Budget limit (<= ₹{paise_to_rupees(max_total_paise):.0f}) blocked all remaining safe dish(es)."
                )

        # Safe labelled alternatives (never relax diet or allergens!)
        safe_alternatives.sort(key=lambda c: (int(c["total_paise"]), -float(c["rating"])))
        if max_total_paise is not None:
            budget_alts = [a for a in safe_alternatives if int(a["total_paise"]) <= max_total_paise]
            alts = budget_alts[:5] if budget_alts else safe_alternatives[:5]
        else:
            alts = safe_alternatives[:5]

        return {
            "found": bool(candidates),
            "city": target_city,
            "candidates": candidates[:5],
            "candidate_count": len(candidates),
            "blocking_constraints": blocking_constraints,
            "elimination_stats": stats,
            "blocked_by": blocked_by,
            "alternatives": alts if not candidates else [],
            "applied_diet": eff_diet,
            "blocked_allergens": list(allergen_res.canonical),
            "uncheckable_allergens": list(allergen_res.unknown),
        }
