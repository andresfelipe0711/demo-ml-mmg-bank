"""Synthetic transaction generator: normal traffic plus the six injectable patterns.

Returns raw transactions (the `POST /v1/decisions` input without timestamp/id);
the caller stamps and decides them one by one. All data is synthetic.
"""

import random

from . import catalog

PATTERNS = (
    "monto_fuera_de_rango",
    "hotel_varias_tarjetas",
    "prueba_de_tarjeta",
    "viaje_imposible",
    "transferencia_cuenta_nueva",
    "apple_varias_tarjetas",
)
AUTO_PATTERNS = PATTERNS[:5]
HOTELS = ("Hotel Brisa Marina", "Hotel Costa Azul", "Hotel Mirador del Pacífico")
PANAMA_CITIES = ("Ciudad de Panamá", "San Miguelito", "Colón", "David", "Santiago", "La Chorrera", "Chitré")
# Seconds between the transactions of one multi-transaction pattern.
PATTERN_GAP_S = 0.7


class Generator:
    def __init__(self, rnd: random.Random | None = None):
        self.r = rnd or random.Random()
        cat = catalog.load()
        self.customers = cat["customers"]
        self.frequent = [m for m in cat["merchants"] if m["weight"] > 0]
        self.weights = [m["weight"] for m in self.frequent]

    # ---------- helpers ----------
    def _new_device(self) -> tuple[str, str]:
        return "dev_" + "%06x" % self.r.randrange(16**6), self.r.choice(catalog.load()["devices"])

    def _new_account(self) -> str:
        return f"07{self.r.randrange(10)}{self.r.randrange(10)}-{self.r.randrange(10**6):06d}"

    def _tx(self, c: dict, merchant_name: str, amount: float, *, channel=None, city=None,
            device=None, destination=None) -> dict:
        m = catalog.merchant(name=merchant_name)
        if channel is None:
            channel = "Transferencia" if m["kind"] == "transfer" else ("Visa" if self.r.random() < 0.6 else "Mastercard")
        dev_id, dev_model = device or (c["device_id"], c["usual_device"])
        return {
            "channel": channel,
            "amount_usd": round(amount, 2),
            "city": city or c["home_city"],
            "device_id": dev_id,
            "device_model": dev_model,
            "customer": {"id": c["id"], "name": c["name"], "card_last4": c["card_last4"]},
            "merchant": {"id": m["id"], "name": m["name"]},
            "destination_account": destination,
        }

    def _customer(self, exclude=()) -> dict:
        while True:
            c = self.r.choice(self.customers)
            if c["id"] not in exclude:
                return c

    # ---------- normal traffic ----------
    def normal(self, avoid=()) -> dict:
        """One ordinary transaction. `avoid`: customers in a recent injected pattern (their history is hot)."""
        c = self._customer(set(avoid))
        m = self.r.choices(self.frequent, self.weights)[0]
        amount = m["low_usd"] + self.r.random() * (m["normal_max_usd"] - m["low_usd"]) * 0.8
        city = c["home_city"] if self.r.random() < 0.95 else self.r.choice(PANAMA_CITIES)
        device = None if self.r.random() < 0.97 else self._new_device()
        dest = None
        if m["kind"] == "transfer":
            dest = self.r.choice(c["known_accounts"]) if self.r.random() < 0.85 else self._new_account()
        return self._tx(c, m["name"], amount, city=city, device=device, destination=dest)

    # ---------- injectable patterns ----------
    def pattern(self, name: str, variant: int = 0, avoid=()) -> list[dict]:
        """Transactions for one injected pattern. `avoid`: customer ids used by recent injections,
        so two patterns never share a customer's 10-minute history."""
        r = self.r
        avoid = set(avoid)
        if name == "monto_fuera_de_rango":
            return [self._tx(self._customer(avoid), "Farmacia La Salud", 4800 + r.random() * 400)]
        if name == "hotel_varias_tarjetas":
            # Customers who usually spend at this level, so the signal is the cards, not the amount.
            hotel = HOTELS[variant % len(HOTELS)]
            pool = [c for c in self.customers if c["normal_max_usd"] >= 250 and c["id"] not in avoid]
            out = [self._tx(c, hotel, 250 + r.random() * 150, city="Colón") for c in r.sample(pool, 4)]
            return out
        if name == "apple_varias_tarjetas":
            used = set(avoid)
            out = []
            for _ in range(4):
                c = self._customer(used)
                used.add(c["id"])
                out.append(self._tx(c, "Apple", r.choice([0.99, 2.99, 9.99, 14.99])))
            return out
        if name == "prueba_de_tarjeta":
            c, dev = self._customer(avoid), self._new_device()
            return [self._tx(c, "Tienda Online XZ", 0.5 + r.random() * 1.4, channel="Visa", city="En línea", device=dev)
                    for _ in range(5)]
        if name == "viaje_imposible":
            c = r.choice([x for x in self.customers if x["home_city"] == "Ciudad de Panamá" and x["id"] not in avoid])
            local = self._tx(c, "Supermercado Central", 18 + r.random() * 40, city="Ciudad de Panamá")
            far = self._tx(c, "Electrónica Andina", min(c["normal_max_usd"] * 3, 880), channel="Visa",
                           city="Bogotá", device=self._new_device())
            return [local, far]
        if name == "transferencia_cuenta_nueva":
            c = self._customer(avoid)
            return [self._tx(c, "Transferencia a cuenta nueva", 2200 + r.random() * 400,
                             device=self._new_device(), destination=self._new_account())]
        raise ValueError(f"Patrón desconocido: {name}.")
