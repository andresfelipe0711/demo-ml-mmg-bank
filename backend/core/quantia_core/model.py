"""Transparent heuristic risk score (no trained model in the demo phase).

Each feature adds a fixed, readable contribution; the fraud probability is
sigmoid(BIAS + sum of contributions). The shape matches what a tree model with
per-transaction contributions would return, so the console does not change when
a real model replaces it.
"""

import math

VERSION = "heuristica-v0"
BIAS = -3.2


def _log2(v: float) -> float:
    return math.log2(v) if v > 0 else 0.0


# feature, console label, normal reference, contribution function(value, features)
FEATURES = [
    ("amt_merch", "Monto frente a lo normal del comercio", 1.0,
     lambda v, f: min(3.0, 1.1 * _log2(v)) if v > 1 else -0.2),
    ("amt_ratio", "Monto frente a lo normal del cliente", 1.0,
     lambda v, f: min(2.0, 0.7 * _log2(v)) if v > 1 else -0.2),
    ("cards_ratio", "Tarjetas distintas en el comercio", 1.0,
     lambda v, f: 0.0 if (f["trusted_merchant"] or f["channel"] == "Transferencia")
     else (min(3.0, 0.9 * _log2(v)) if v > 1.5 else -0.1)),
    ("merch_new", "Comercio nuevo para el cliente", False, lambda v, f: 0.8 if v else -0.15),
    ("dev_new", "Dispositivo nuevo", False, lambda v, f: 0.7 if v else -0.1),
    ("dist_km", "Distancia desde la transacción anterior", 15,
     lambda v, f: 1.4 * min(1.0, v / 800) if v > 300 else 0.0),
    ("vel10", "Transacciones del cliente en 10 min", 2,
     lambda v, f: min(2.0, 0.35 * (v - 3)) if v > 3 else 0.0),
    ("small10", "Cobros menores a USD 2 en 10 min", 0,
     lambda v, f: min(2.5, 0.6 * (v - 1)) if v >= 2 else 0.0),
    ("dest_new", "Cuenta destino nueva", False, lambda v, f: 0.9 if v else 0.0),
]
FEATURE_LABELS = {k: label for k, label, _, _ in FEATURES}


def score(features: dict) -> dict:
    """Return {version, fraud_probability, contributions[]} for a feature dict."""
    contributions = []
    total = BIAS
    for key, label, normal, fn in FEATURES:
        value = features[key]
        c = round(fn(value, features), 3)
        total += c
        contributions.append({"feature": key, "label": label, "value": value, "normal": normal, "contribution": c})
    p = 1 / (1 + math.exp(-total))
    return {"version": VERSION, "fraud_probability": round(p, 4), "contributions": contributions}
