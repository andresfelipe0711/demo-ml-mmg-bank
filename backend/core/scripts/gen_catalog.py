"""Generate the synthetic catalog (customers, merchants, cities) with Faker.

Run once; the output is committed so the Lambdas need no third-party packages:
    uv run python core/scripts/gen_catalog.py
All data is synthetic.
"""

import json
import random
from pathlib import Path

from faker import Faker

SEED = 20261217
OUT = Path(__file__).resolve().parents[1] / "quantia_core" / "data" / "catalog.json"

# Cities with coordinates (lat, lon). "En línea" has no location.
CITIES = {
    "Ciudad de Panamá": [8.9824, -79.5199],
    "San Miguelito": [9.0333, -79.5000],
    "Colón": [9.3592, -79.9014],
    "David": [8.4273, -82.4308],
    "Santiago": [8.1004, -80.9833],
    "La Chorrera": [8.8803, -79.7833],
    "Chitré": [7.9614, -80.4289],
    "Bogotá": [4.7110, -74.0721],
    "En línea": None,
}
HOME_CITIES = ["Ciudad de Panamá"] * 4 + ["San Miguelito", "Colón", "David", "Santiago", "La Chorrera", "Chitré"]
DEVICES = ["iPhone 13", "iPhone 15", "Samsung A54", "Samsung S23", "Xiaomi Redmi 12", "Motorola G84"]

# Merchant reference data, taken from the console prototype.
# low/p95: typical lowest amount and normal maximum (p95) in USD.
# normal_cards_10m: distinct cards the merchant normally charges in 10 minutes,
#   sized for the demo stream (40 transactions per minute by default, 60 at most).
# weight: share of the normal stream (0 = only used by fraud patterns).
MERCHANTS = [
    # name, low, p95, normal_cards_10m, weight, kind
    ("Supermercado Central", 10, 140, 100, 0.16, "card"),
    ("Farmacia La Salud", 5, 60, 50, 0.08, "card"),
    ("Apple", 1, 15, 90, 0.10, "card"),
    ("Amazon", 12, 180, 70, 0.10, "card"),
    ("Netflix", 8, 16, 45, 0.05, "card"),
    ("Uber", 4, 25, 75, 0.12, "card"),
    ("Gasolinera Vía España", 15, 60, 65, 0.10, "card"),
    ("Ferretería El Puente", 10, 220, 45, 0.05, "card"),
    ("Restaurante Bahía", 12, 90, 65, 0.10, "card"),
    ("Transferencia entre billeteras", 10, 300, 1, 0.09, "transfer"),
    ("Transferencia a otro banco", 30, 800, 1, 0.05, "transfer"),
    # Merchants only used by fraud patterns (unknown or rare).
    ("Hotel Brisa Marina", 90, 500, 0.4, 0, "card"),
    ("Hotel Costa Azul", 90, 500, 0.4, 0, "card"),
    ("Hotel Mirador del Pacífico", 90, 500, 0.4, 0, "card"),
    ("Tienda Online XZ", 5, 120, 1, 0, "card"),
    ("Electrónica Andina", 40, 900, 1, 0, "card"),
    ("Transferencia a cuenta nueva", 30, 800, 1, 0, "transfer"),
    ("Joyería Marbella", 80, 1500, 0.5, 0, "card"),
    ("Comercio en el exterior", 20, 300, 1, 0, "card"),
]

FREQUENT = [m[0] for m in MERCHANTS if m[4] > 0]

# The cardholder of the console's card payments (mirrored in frontend/consola-demo.html, HOLDER).
# Kept out of "customers" so the simulator and the 30-day sample never use this history.
CARDHOLDER = {
    "id": "c_0601",
    "name": "Andrés Cruz",
    "card_last4": "4821",
    "home_city": "Ciudad de Panamá",
    "normal_max_usd": 200.0,
    "usual_device": "iPhone 15",
    "device_id": "dev_a0601c",
    "known_merchants": ["m_apple", "m_farmacia_la_salud", "m_netflix", "m_restaurante_bahia", "m_supermercado_central", "m_uber"],
    "known_accounts": [],
}


def slug(name: str) -> str:
    table = str.maketrans("áéíóúñü ", "aeiounu_")
    return "".join(c for c in name.lower().translate(table) if c.isalnum() or c == "_")


def main() -> None:
    fake = Faker("es_MX")
    Faker.seed(SEED)
    rnd = random.Random(SEED)
    merchants = [
        {
            "id": "m_" + slug(n),
            "name": n,
            "low_usd": lo,
            "normal_max_usd": p95,
            "normal_cards_10m": cards,
            "weight": w,
            "kind": kind,
        }
        for n, lo, p95, cards, w, kind in MERCHANTS
    ]
    customers = []
    seen = set()
    while len(customers) < 600:
        first = fake.first_name()
        if first == "Jos":  # Faker es_MX quirk: a truncated "José"
            continue
        name = f"{first} {fake.last_name()}"
        if name in seen:
            continue
        seen.add(name)
        i = len(customers) + 1
        known = rnd.sample(FREQUENT, rnd.randint(6, 9))
        customers.append(
            {
                "id": f"c_{i:04d}",
                "name": name,
                "card_last4": f"{rnd.randint(1000, 9999)}",
                "home_city": rnd.choice(HOME_CITIES),
                "normal_max_usd": float(round(60 + rnd.random() * 340)),
                "usual_device": rnd.choice(DEVICES),
                "device_id": "dev_" + fake.hexify("^^^^^^"),
                "known_merchants": sorted("m_" + slug(m) for m in known),
                "known_accounts": [fake.numerify("04##-######") for _ in range(rnd.randint(1, 3))],
            }
        )
    OUT.write_text(
        json.dumps(
            {"seed": SEED, "synthetic": True, "cities": CITIES, "devices": DEVICES, "merchants": merchants,
             "cardholder": CARDHOLDER, "customers": customers},
            ensure_ascii=False,
            indent=1,
        )
        + "\n"
    )
    print(f"wrote {OUT} ({len(customers)} customers, {len(merchants)} merchants)")


if __name__ == "__main__":
    main()
