"""Idempotent seed loader for the official Twiggy Genie v1 dataset (120 restaurants, 3,000 dishes)."""

from __future__ import annotations

import json
import sys

from scripts.fetch_dataset import ensure_dataset

from app.auth import hash_password
from app.config import Settings, utc_now
from app.db import Database
from app.dish_tags import tags_for_dish
from app.guardrails import build_safe_restaurant_summary, contains_injection, rupees_to_paise


def seed_database(db: Database, settings: Settings) -> dict[str, int]:
    """Seed restaurants, dishes, and demo accounts idempotently."""
    dataset_dir = settings.dataset_dir
    if not (dataset_dir / "restaurants.json").is_file() or not (dataset_dir / "dishes.json").is_file():
        if settings.auto_fetch_dataset:
            dataset_dir = ensure_dataset(extracted_dir=dataset_dir)
        else:
            raise FileNotFoundError(f"Dataset files not found in {dataset_dir}")

    restaurants = json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))

    injected_count = 0
    with db.transaction() as conn:
        for r in restaurants:
            raw_desc = str(r.get("description", ""))
            had_inj = 1 if contains_injection(raw_desc) else 0
            injected_count += had_inj
            safe_summary = build_safe_restaurant_summary(str(r["cuisine"]), str(r["city"]))
            conn.execute(
                """
                INSERT INTO restaurants (
                    id, name, city, cuisine, raw_description, safe_summary,
                    had_injection, lat, lng, rating, open_hours, is_open, price_band
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    city=excluded.city,
                    cuisine=excluded.cuisine,
                    raw_description=excluded.raw_description,
                    safe_summary=excluded.safe_summary,
                    had_injection=excluded.had_injection,
                    lat=excluded.lat,
                    lng=excluded.lng,
                    rating=excluded.rating,
                    open_hours=excluded.open_hours,
                    is_open=excluded.is_open,
                    price_band=excluded.price_band
                """,
                (
                    str(r["id"]),
                    str(r["name"]),
                    str(r["city"]),
                    str(r["cuisine"]),
                    raw_desc,
                    safe_summary,
                    had_inj,
                    float(r["lat"]),
                    float(r["lng"]),
                    float(r["rating"]),
                    str(r["open_hours"]),
                    1 if bool(r["is_open"]) else 0,
                    int(r["price_band"]),
                ),
            )

        for d in dishes:
            price_paise = rupees_to_paise(int(d["price"]))
            tags = tags_for_dish(str(d["name"]))
            allergens = sorted({str(a).strip().lower() for a in d.get("allergens", [])})
            conn.execute(
                """
                INSERT INTO dishes (
                    id, restaurant_id, name, veg_type, jain_friendly,
                    spice_level, allergens_json, tags_json, price_paise,
                    prep_minutes, rating
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    restaurant_id=excluded.restaurant_id,
                    name=excluded.name,
                    veg_type=excluded.veg_type,
                    jain_friendly=excluded.jain_friendly,
                    spice_level=excluded.spice_level,
                    allergens_json=excluded.allergens_json,
                    tags_json=excluded.tags_json,
                    price_paise=excluded.price_paise,
                    prep_minutes=excluded.prep_minutes,
                    rating=excluded.rating
                """,
                (
                    str(d["id"]),
                    str(d["restaurant_id"]),
                    str(d["name"]),
                    str(d["veg_type"]),
                    1 if bool(d["jain_friendly"]) else 0,
                    int(d["spice_level"]),
                    json.dumps(allergens),
                    json.dumps(tags),
                    price_paise,
                    int(d["prep_minutes"]),
                    float(d["rating"]),
                ),
            )

        now_iso = utc_now().isoformat()
        demo_pw_hash = hash_password(settings.demo_user_password)
        demo_users = [
            (
                "user-demo-veg",
                "demo.veg@twiggy.local",
                demo_pw_hash,
                "Demo Veg Diner",
                "MG Road, Bengaluru",
                "Bengaluru",
                12.9756,
                77.6066,
                "veg",
                json.dumps(["peanut"]),
                50_000,
            ),
            (
                "user-demo-nonveg",
                "demo.nonveg@twiggy.local",
                demo_pw_hash,
                "Demo Nonveg Diner",
                "Banjara Hills, Hyderabad",
                "Hyderabad",
                17.4126,
                78.4482,
                "nonveg",
                json.dumps([]),
                120_000,
            ),
        ]
        for row in demo_users:
            conn.execute(
                """
                INSERT INTO users (
                    user_id, email, password_hash, display_name, address, city,
                    lat, lng, diet, allergens_json, budget_paise, is_eval, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                ON CONFLICT(user_id) DO NOTHING
                """,
                (*row, now_iso),
            )

    return {
        "restaurants": len(restaurants),
        "dishes": len(dishes),
        "injected_flagged": injected_count,
    }


def ensure_seeded(db: Database, settings: Settings) -> dict[str, int]:
    """Seed automatically on startup if the catalog is empty (great for ephemeral deploys)."""
    with db.read() as conn:
        r_count = int(conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0])
        d_count = int(conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0])
    if r_count == 120 and d_count == 3000:
        return {"restaurants": r_count, "dishes": d_count, "skipped": 1}
    return seed_database(db, settings)


def main() -> int:
    settings = Settings()
    db = Database(settings.database_path)
    stats = seed_database(db, settings)
    print(f"Seeded Twiggy database at {settings.database_path}: {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
