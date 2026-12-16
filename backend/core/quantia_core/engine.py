"""Decision engine: raw transaction -> derived features -> decision -> transaction item."""

import secrets
import time
from datetime import timedelta

from . import catalog, fmt, policy
from .store import Store

WINDOW = timedelta(minutes=10)
SMALL_USD = 2.0


def new_tx_id(now) -> str:
    return f"tx_{now:%Y%m%d}_{secrets.token_hex(3)}"


def normalize(tx: dict, now) -> dict:
    """Validate and fill a raw transaction (contract input). Raises ValueError in Spanish."""
    if not isinstance(tx, dict):
        raise ValueError("La transacción debe ser un objeto JSON.")
    try:
        amount = round(float(tx["amount_usd"]), 2)
    except (KeyError, TypeError, ValueError):
        raise ValueError("amount_usd es obligatorio y debe ser un número.") from None
    if amount <= 0:
        raise ValueError("amount_usd debe ser mayor que cero.")
    channel = tx.get("channel")
    if channel not in ("Visa", "Mastercard", "Transferencia"):
        raise ValueError("channel debe ser Visa, Mastercard o Transferencia.")
    cust, merch = tx.get("customer") or {}, tx.get("merchant") or {}
    if not cust.get("id") or not (merch.get("id") or merch.get("name")):
        raise ValueError("customer.id y merchant.id (o merchant.name) son obligatorios.")
    known_c = catalog.customer(cust["id"]) or {}
    known_m = catalog.merchant(merch.get("id"), merch.get("name")) or {}
    ts = fmt.parse(tx["timestamp"]) if tx.get("timestamp") else now
    return {
        "transaction_id": str(tx.get("transaction_id") or new_tx_id(ts))[:64],
        "timestamp": fmt.iso(ts),
        "channel": channel,
        "amount_usd": amount,
        "city": str(tx.get("city") or known_c.get("home_city") or "Ciudad de Panamá"),
        "device_id": tx.get("device_id") or known_c.get("device_id"),
        "device_model": tx.get("device_model") or known_c.get("usual_device"),
        "customer": {
            "id": str(cust["id"]),
            "name": str(cust.get("name") or known_c.get("name") or cust["id"]),
            "card_last4": str(cust.get("card_last4") or known_c.get("card_last4") or "0000"),
        },
        "merchant": {
            "id": str(merch.get("id") or known_m.get("id") or "m_desconocido"),
            "name": str(merch.get("name") or known_m.get("name") or merch.get("id")),
        },
        "destination_account": tx.get("destination_account") or None,
    }


def counter_key(tx: dict) -> str:
    """Where "distinct cards in 10 min" is counted: the merchant, or the destination account for transfers."""
    if tx["channel"] == "Transferencia" and tx.get("destination_account"):
        return "acct_" + tx["destination_account"]
    return tx["merchant"]["id"]


def derive(tx: dict, doc: dict, store: Store, now) -> tuple[dict, dict]:
    """Return (features, profile reference) for a normalized transaction."""
    cid, mid = tx["customer"]["id"], tx["merchant"]["id"]
    base_c = catalog.customer(cid) or {**catalog.UNKNOWN_CUSTOMER, "home_city": tx["city"]}
    base_m = catalog.merchant(mid, tx["merchant"]["name"]) or catalog.UNKNOWN_MERCHANT
    st = store.customer_state(cid) or {}
    known_merchants = set(base_c.get("known_merchants", [])) | set(st.get("known_merchants", ()))
    known_devices = set(filter(None, [base_c.get("device_id")])) | set(st.get("known_devices", ()))
    known_accounts = set(base_c.get("known_accounts", [])) | set(st.get("known_accounts", ()))
    last_city = st.get("last_city") or base_c.get("home_city")
    last_ts = st.get("last_ts")

    ts = fmt.parse(tx["timestamp"])
    cust_ev, merch_ev = store.recent_events(cid, counter_key(tx), ts - WINDOW)
    card = f"{cid}:{tx['customer']['card_last4']}"
    amount = tx["amount_usd"]
    cards10 = len({e["card"] for e in merch_ev} | {card})
    vel10 = len(cust_ev) + 1
    small10 = sum(1 for e in cust_ev if e["amount"] < SMALL_USD) + (1 if amount < SMALL_USD else 0)
    p95 = float(base_m["normal_max_usd"])
    p90 = float(base_c["normal_max_usd"])
    normal_cards = base_m["normal_cards_10m"]
    is_transfer = tx["channel"] == "Transferencia"

    features = {
        "amount_usd": amount,
        "amt_merch": round(amount / p95, 2),
        "amt_ratio": round(amount / p90, 2),
        "cards10": cards10,
        "cards_ratio": round(cards10 / normal_cards, 2),
        "vel10": vel10,
        "small10": small10,
        "dist_km": catalog.distance_km(last_city, tx["city"]),
        "merch_new": mid not in known_merchants,
        "dev_new": bool(tx["device_id"]) and tx["device_id"] not in known_devices,
        "dest_new": is_transfer and bool(tx["destination_account"]) and tx["destination_account"] not in known_accounts,
        "trusted_merchant": tx["merchant"]["name"] in doc["trusted_merchants"],
        "channel": tx["channel"],
    }
    profile = {
        "customer_home_city": base_c.get("home_city"),
        "customer_usual_device": base_c.get("usual_device"),
        "customer_normal_max_usd": p90,
        "merchant_normal_max_usd": p95,
        "merchant_normal_cards_10m": normal_cards,
        "previous_city": last_city,
        "previous_minutes_ago": (round((ts - fmt.parse(last_ts)).total_seconds() / 60)
                                 if isinstance(last_ts, str) else
                                 round((ts - last_ts).total_seconds() / 60) if last_ts else None),
    }
    return features, profile


def comparison(tx: dict, f: dict, prof: dict) -> list:
    m = tx["merchant"]["name"]
    normal_cards = prof["merchant_normal_cards_10m"]
    rows = [
        {"feature": "amt_merch", "label": "Monto, frente al comercio", "value": fmt.usd(tx["amount_usd"]),
         "normal": f"Hasta {fmt.usd(prof['merchant_normal_max_usd'])} en {m}", "high": f["amt_merch"] > 1.5},
        {"feature": "amt_ratio", "label": "Monto, frente al cliente", "value": fmt.usd(tx["amount_usd"]),
         "normal": f"Hasta {fmt.usd(prof['customer_normal_max_usd'])}", "high": f["amt_ratio"] > 2},
        {"feature": "cards_ratio", "label": "Tarjetas distintas en el comercio, 10 min", "value": str(f["cards10"]),
         "normal": "Menos de 1" if normal_cards < 1 else str(normal_cards),
         "high": f["cards_ratio"] > 1.5 and not f["trusted_merchant"] and f["channel"] != "Transferencia"},
        {"feature": "vel10", "label": "Transacciones del cliente, 10 min", "value": str(f["vel10"]),
         "normal": "1 a 2", "high": f["vel10"] > 3},
        {"feature": "merch_new", "label": "Comercio", "value": "Nuevo para el cliente" if f["merch_new"] else "Ya conocido",
         "normal": "Comercios habituales", "high": f["merch_new"]},
        {"feature": "dev_new", "label": "Dispositivo",
         "value": "Nuevo" + (f" ({tx['device_model']})" if tx.get("device_model") else "") if f["dev_new"]
         else (tx.get("device_model") or prof["customer_usual_device"] or "Conocido"),
         "normal": prof["customer_usual_device"] or "Dispositivos conocidos", "high": f["dev_new"]},
        {"feature": "dist_km", "label": "Ubicación",
         "value": tx["city"] + (f" · {round(f['dist_km'])} km de la anterior" if f["dist_km"] > 300 else ""),
         "normal": prof["customer_home_city"] or "—", "high": f["dist_km"] > 300},
    ]
    if f["small10"] > 1:
        rows.append({"feature": "small10", "label": "Cobros menores a USD 2, 10 min", "value": str(f["small10"]),
                     "normal": "0 a 1", "high": f["small10"] >= 2})
    if f["dest_new"]:
        rows.append({"feature": "dest_new", "label": "Cuenta destino", "value": "Nueva para el cliente",
                     "normal": "Cuentas usadas antes", "high": True})
    return rows


def process(raw: dict, doc: dict, store: Store, now=None, source: str = "api", pattern: str | None = None) -> dict:
    """Decide one transaction and return the contract item. Updates the store."""
    t0 = time.perf_counter()
    now = now or fmt.now()
    tx = normalize(raw, now)
    features, prof = derive(tx, doc, store, now)
    decision = policy.decide(features, doc)
    ts = fmt.parse(tx["timestamp"])
    cid, mid = tx["customer"]["id"], tx["merchant"]["id"]
    store.add_events(cid, counter_key(tx), f"{cid}:{tx['customer']['card_last4']}", tx["amount_usd"], ts, tx["transaction_id"])
    if decision["decision"] == "APPROVE":
        store.learn(cid, mid, tx["device_id"], tx["destination_account"], tx["city"], ts)
    latency = max(1, round((time.perf_counter() - t0) * 1000))
    item = build_item(tx, features, prof, decision, latency, source, pattern)
    if item["explanation_status"] == "pending" and not doc["modules"]["ai_explanation"]:
        item["explanation_status"] = "disabled"
    return item


def build_item(tx, features, prof, decision, latency_ms, source, pattern) -> dict:
    d = {"transaction_id": tx["transaction_id"], **decision, "latency_ms": latency_ms}
    order = ["transaction_id", "decision", "decided_by", "latency_ms", "policy_version", "sensitivity",
             "thresholds", "model", "rules_hit", "trusted_merchant"]
    d = {k: d[k] for k in order}
    approved = d["decision"] == "APPROVE"
    return {
        "transaction_id": tx["transaction_id"],
        "timestamp": tx["timestamp"],
        "synthetic": True,
        "source": source,
        "injected_pattern": pattern,
        "transaction": tx,
        "decision": d,
        "features": features,
        "profile": prof,
        "comparison": comparison(tx, features, prof),
        "case": {"status": "none" if approved else "open", "resolution": None, "reason": None,
                 "note": None, "analyst": None, "resolved_at": None},
        "explanation_status": "ready" if approved else "pending",
    }
