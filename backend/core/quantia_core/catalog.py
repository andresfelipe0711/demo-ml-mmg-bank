"""Synthetic reference data: customers, merchants and cities (generated with Faker)."""

import json
import math
from functools import lru_cache
from pathlib import Path

_PATH = Path(__file__).parent / "data" / "catalog.json"


@lru_cache(maxsize=1)
def load() -> dict:
    data = json.loads(_PATH.read_text())
    data["customer_by_id"] = {c["id"]: c for c in [*data["customers"], data["cardholder"]]}
    data["merchant_by_id"] = {m["id"]: m for m in data["merchants"]}
    data["merchant_by_name"] = {m["name"]: m for m in data["merchants"]}
    return data


def customer(customer_id: str) -> dict | None:
    return load()["customer_by_id"].get(customer_id)


def merchant(merchant_id: str | None = None, name: str | None = None) -> dict | None:
    cat = load()
    if merchant_id and merchant_id in cat["merchant_by_id"]:
        return cat["merchant_by_id"][merchant_id]
    if name:
        return cat["merchant_by_name"].get(name)
    return None


def distance_km(city_a: str | None, city_b: str | None) -> float:
    """Great-circle distance between two known cities; 0 when either is unknown or online."""
    cities = load()["cities"]
    a, b = cities.get(city_a or ""), cities.get(city_b or "")
    if not a or not b:
        return 0.0
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return round(2 * 6371 * math.asin(math.sqrt(h)), 1)


# Defaults for customers and merchants the catalog does not know (direct API callers).
UNKNOWN_CUSTOMER = {"normal_max_usd": 200.0, "usual_device": None, "known_merchants": [], "known_accounts": []}
UNKNOWN_MERCHANT = {"low_usd": 1, "normal_max_usd": 100.0, "normal_cards_10m": 1, "kind": "card"}
