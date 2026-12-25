"""Reviewable tag table mapping the 47 base dish names to course and lightness tags.

The official dataset has no `course` or `light` field (edge case #21).
Tags are derived deterministically from base dish names with explicit reviewability.
"""

from __future__ import annotations

import re

BASE_DISH_TAGS: dict[str, set[str]] = {
    "Aloo Paratha": {"main", "breakfast"},
    "Bhel Puri": {"snack", "light"},
    "Butter Chicken": {"main", "heavy"},
    "Chettinad Chicken": {"main", "spicy"},
    "Chicken Kathi Roll": {"main", "snack"},
    "Chilli Paneer": {"starter", "main"},
    "Chocolate Brownie": {"dessert"},
    "Chole Bhature": {"main", "heavy"},
    "Crab Masala": {"main", "seafood"},
    "Dabeli": {"snack", "light"},
    "Dal Makhani": {"main", "heavy"},
    "Egg Biryani": {"main", "rice", "heavy"},
    "Egg Fried Rice": {"main", "rice"},
    "Fish Fry": {"starter", "seafood"},
    "Fruit Custard": {"dessert", "light"},
    "Grilled Chicken Bowl": {"main", "light", "healthy"},
    "Gulab Jamun": {"dessert"},
    "Hyderabadi Chicken Biryani": {"main", "rice", "heavy"},
    "Idli Sambar": {"main", "breakfast", "light"},
    "Jeera Rice": {"main", "rice", "light"},
    "Kadai Paneer": {"main"},
    "Kung Pao Chicken": {"main", "starter"},
    "Lemon Rice": {"main", "rice", "light"},
    "Masala Dosa": {"main", "breakfast"},
    "Medu Vada": {"starter", "snack", "breakfast"},
    "Millet Khichdi": {"main", "light", "healthy"},
    "Mutton Biryani": {"main", "rice", "heavy"},
    "Mysore Masala Dosa": {"main", "breakfast"},
    "Paneer Biryani": {"main", "rice", "heavy"},
    "Paneer Butter Masala": {"main", "heavy"},
    "Paneer Tikka Salad": {"starter", "main", "light", "healthy"},
    "Pani Puri": {"snack", "light"},
    "Pav Bhaji": {"main", "snack"},
    "Peanut Chikki": {"dessert", "snack"},
    "Prawn Curry": {"main", "seafood"},
    "Quinoa Salad": {"starter", "main", "light", "healthy"},
    "Rasmalai": {"dessert"},
    "Rava Upma": {"main", "breakfast", "light"},
    "Rogan Josh": {"main", "heavy"},
    "Schezwan Fried Rice": {"main", "rice", "spicy"},
    "Sprouts Chaat": {"snack", "light", "healthy"},
    "Vada Pav": {"snack"},
    "Veg Dum Biryani": {"main", "rice", "heavy"},
    "Veg Hakka Noodles": {"main", "noodles"},
    "Veg Manchurian": {"starter", "main"},
    "Veg Thali": {"main", "heavy"},
    "Veg Thali (Coastal)": {"main", "heavy"},
}

VARIANT_SUFFIX_RE = re.compile(r"\s*\((?:Regular|Large|Combo|Special|Half|Full|Mini|Family)\)\s*$", re.I)


def base_dish_name(dish_name: str) -> str:
    """Strip common portion/variant suffixes while preserving meaningful labels like '(Coastal)'."""
    return VARIANT_SUFFIX_RE.sub("", dish_name).strip()


def tags_for_dish(dish_name: str) -> list[str]:
    """Return sorted reviewable tags for a dish name."""
    base = base_dish_name(dish_name)
    tags = BASE_DISH_TAGS.get(base)
    if tags is None:
        return []
    return sorted(tags)


def is_light_dish(dish_name: str) -> bool:
    return "light" in tags_for_dish(dish_name)


def is_dessert(dish_name: str) -> bool:
    return "dessert" in tags_for_dish(dish_name)
