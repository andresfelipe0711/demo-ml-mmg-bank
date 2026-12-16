"""Precomputed synthetic 30-day sample used to test rules and estimate the policy's effect.

Each record holds the features the engine would derive, the amount, the merchant
name (so the trusted list is applied at evaluation time) and a hidden label.
"""

import random
from functools import lru_cache

from . import catalog, config as cfg, policy

SEED = 42
N_LEGIT = 4420


def _rec(r, amount, merchant, channel, *, p90, merch_new=False, dev_new=False, dist=None, vel10=None,
         cards10=1, small10=None, dest_new=False, fraud=False, pattern="legit"):
    m = catalog.merchant(name=merchant)
    return {
        "merchant": merchant,
        "fraud": fraud,
        "pattern": pattern,
        "features": {
            "amount_usd": round(amount, 2),
            "amt_merch": round(amount / m["normal_max_usd"], 2),
            "amt_ratio": round(amount / p90, 2),
            "cards10": cards10,
            "cards_ratio": round(cards10 / m["normal_cards_10m"], 2),
            "vel10": vel10 if vel10 is not None else r.randint(1, 3),
            "small10": small10 if small10 is not None else (1 if amount < 2 else 0),
            "dist_km": dist if dist is not None else (60 + r.random() * 200 if r.random() < 0.03 else r.random() * 15),
            "merch_new": merch_new,
            "dev_new": dev_new,
            "dest_new": dest_new,
            "trusted_merchant": False,
            "channel": channel,
        },
    }


@lru_cache(maxsize=1)
def records() -> tuple:
    r = random.Random(SEED)
    cat = catalog.load()
    custs = cat["customers"]
    freq = [m for m in cat["merchants"] if m["weight"] > 0]
    w = [m["weight"] for m in freq]
    out = []

    def normal():
        c, m = r.choice(custs), r.choices(freq, w)[0]
        amt = m["low_usd"] + r.random() * (m["normal_max_usd"] - m["low_usd"]) * 0.8
        tf = m["kind"] == "transfer"
        ch = "Transferencia" if tf else ("Visa" if r.random() < 0.6 else "Mastercard")
        return c, m, amt, ch, tf

    for _ in range(N_LEGIT):
        c, m, amt, ch, tf = normal()
        out.append(_rec(r, amt, m["name"], ch, p90=c["normal_max_usd"], merch_new=r.random() < 0.1,
                        dev_new=r.random() < 0.03, cards10=1 if tf else max(1, round(m["normal_cards_10m"] * r.uniform(0.2, 0.9))),
                        dest_new=tf and r.random() < 0.15))
    # Legitimate travellers abroad and customers on a new phone buying more than usual.
    for _ in range(8):
        c = r.choice(custs)
        out.append(_rec(r, c["normal_max_usd"] * (1 + r.random() * 0.6), "Comercio en el exterior", "Visa",
                        p90=c["normal_max_usd"], merch_new=True, dist=520 + r.random() * 380))
    for _ in range(24):
        c = r.choice(custs)
        mn = r.choice(["Amazon", "Ferretería El Puente", "Supermercado Central"])
        m = catalog.merchant(name=mn)
        amt = min(c["normal_max_usd"] * (1.5 + r.random() * 2), m["normal_max_usd"] * 2)
        out.append(_rec(r, amt, mn, "Visa", p90=c["normal_max_usd"], dev_new=True, merch_new=r.random() < 0.5))

    def j(x):
        return x * (0.75 + r.random() * 0.5)

    fraud = dict(fraud=True)
    for _ in range(4):
        c = r.choice(custs)
        out.append(_rec(r, j(4800), "Farmacia La Salud", "Visa", p90=c["normal_max_usd"], pattern="monto_fuera_de_rango", **fraud))
    for _ in range(3):
        for k in (3, 4):
            c = r.choice([x for x in custs if x["normal_max_usd"] >= 250])
            out.append(_rec(r, 250 + r.random() * 150, "Hotel Brisa Marina", "Mastercard", p90=c["normal_max_usd"],
                            merch_new=True, cards10=k, pattern="hotel_varias_tarjetas", **fraud))
    for _ in range(2):
        c = r.choice(custs)
        for k in (4, 5):
            out.append(_rec(r, 0.5 + r.random() * 1.4, "Tienda Online XZ", "Visa", p90=c["normal_max_usd"],
                            merch_new=True, dev_new=True, vel10=k + 1, small10=k, dist=0, pattern="prueba_de_tarjeta", **fraud))
    for _ in range(6):
        c = r.choice(custs)
        out.append(_rec(r, c["normal_max_usd"] * j(3), "Electrónica Andina", "Visa", p90=c["normal_max_usd"],
                        merch_new=True, dev_new=True, dist=j(760), pattern="viaje_imposible", **fraud))
    for _ in range(5):
        c = r.choice(custs)
        out.append(_rec(r, j(2400), "Transferencia a cuenta nueva", "Transferencia", p90=c["normal_max_usd"],
                        merch_new=True, dev_new=True, dest_new=True, pattern="transferencia_cuenta_nueva", **fraud))
    # Subtle fraud no seed rule covers: new merchant, new device, moderately high amount.
    for _ in range(14):
        c = r.choice(custs)
        out.append(_rec(r, c["normal_max_usd"] * j(1.7), "Joyería Marbella", "Mastercard", p90=c["normal_max_usd"],
                        merch_new=True, dev_new=True, pattern="sutil", **fraud))
    return tuple(out)


def _features(rec, trusted) -> dict:
    f = dict(rec["features"])
    f["trusted_merchant"] = rec["merchant"] in trusted
    return f


def rule_test(conditions: list, doc: dict) -> dict:
    conditions = cfg.validate_conditions(conditions)
    trusted = set(doc["trusted_merchants"])
    fr = lg = 0
    recs = records()
    for rec in recs:
        if cfg.matches(conditions, _features(rec, trusted)):
            if rec["fraud"]:
                fr += 1
            else:
                lg += 1
    return {"matched": fr + lg, "fraud": fr, "legit": lg, "sample_size": len(recs),
            "fraud_total": sum(1 for x in recs if x["fraud"])}


def kpis_30d(doc: dict) -> dict:
    trusted = set(doc["trusted_merchants"])
    fraud_total = intercepted = legit_affected = 0
    avoided = 0.0
    recs = records()
    for rec in recs:
        f = _features(rec, trusted)
        d = policy.decide(f, doc)["decision"]
        if rec["fraud"]:
            fraud_total += 1
            if d != "APPROVE":
                intercepted += 1
                avoided += f["amount_usd"]
        elif d != "APPROVE":
            legit_affected += 1
    return {
        "window": "30d",
        "transactions": len(recs),
        "fraud_total": fraud_total,
        "intercepted": intercepted,
        "intercepted_pct": round(100 * intercepted / fraud_total) if fraud_total else 0,
        "fraud_avoided_usd": round(avoided, 2),
        "legit_affected": legit_affected,
        "legit_total": len(recs) - fraud_total,
    }


CANDIDATES = [
    ("Comercio y dispositivo nuevos con monto alto",
     [{"field": "merch_new", "op": "=", "value": True}, {"field": "dev_new", "op": "=", "value": True},
      {"field": "amt_ratio", "op": ">", "value": 1.4}],
     "REVIEW",
     "El modelo encontró fraudes que hoy no cubre ninguna regla: comercio nuevo, dispositivo nuevo y monto "
     "mayor a 1,4 veces lo normal del cliente."),
    ("Monto muy alto para el comercio",
     [{"field": "amt_merch", "op": ">", "value": 5}],
     "REVIEW",
     "Los pagos de más de 5 veces lo normal del comercio casi siempre fueron fraude en los últimos 30 días."),
]


def _key(conds):
    return sorted((c["field"], c["op"], c["value"]) for c in conds)


def suggestion(doc: dict) -> dict | None:
    existing = [_key(r["conditions"]) for r in doc["rules"]]
    for name, conds, action, rationale in CANDIDATES:
        if _key(conds) not in existing:
            return {"name": name, "conditions": conds, "action": action, "rationale": rationale,
                    "test_30d": {k: v for k, v in rule_test(conds, doc).items() if k in ("matched", "fraud", "legit")}}
    return None
