"""The published configuration: rules, policy (sensitivity, trusted merchants) and modules.

The whole document is one versioned configuration. Every mutation here is pure:
it returns a new document plus a changelog line; the caller publishes it.
"""

import copy

from . import fmt

THRESHOLDS = {
    "conservative": {"block": 0.85, "review": 0.60},
    "balanced": {"block": 0.70, "review": 0.45},
    "strict": {"block": 0.55, "review": 0.30},
}
SENS_ES = {"conservative": "conservadora", "balanced": "balanceada", "strict": "estricta"}
ACTIONS = ("BLOCK", "REVIEW", "ALERT")
STATES = ("ACTIVE", "TEST", "OFF")
ACTION_ES = {"BLOCK": "bloquear", "REVIEW": "enviar a revisión", "ALERT": "solo alertar"}
STATE_ES = {"ACTIVE": "activa", "TEST": "en prueba", "OFF": "apagada"}
MODULES = ("ml", "ai_explanation", "cases", "regulatory_reports", "kpis")
MODULE_ES = {
    "ml": "Modelo de riesgo",
    "ai_explanation": "Explicación con IA",
    "cases": "Gestión de casos",
    "regulatory_reports": "Reportes regulatorios",
    "kpis": "Indicadores de negocio",
}

# field -> (type, allowed ops)
NUM_OPS = (">", ">=", "<")
FIELDS = {
    "amount_usd": ("number", NUM_OPS),
    "amt_merch": ("number", NUM_OPS),
    "amt_ratio": ("number", NUM_OPS),
    "cards10": ("number", NUM_OPS),
    "cards_ratio": ("number", NUM_OPS),
    "vel10": ("number", NUM_OPS),
    "small10": ("number", NUM_OPS),
    "dist_km": ("number", NUM_OPS),
    "merch_new": ("boolean", ("=",)),
    "dev_new": ("boolean", ("=",)),
    "dest_new": ("boolean", ("=",)),
    "trusted_merchant": ("boolean", ("=",)),
    "channel": ("channel", ("=",)),
}
CHANNELS = ("Visa", "Mastercard", "Transferencia")
MAX_CHANGELOG = 50


def _c(field, op, value):
    return {"field": field, "op": op, "value": value}


SEED_RULES = [
    (1, "Comercio desconocido cobra a varias tarjetas",
     [_c("merch_new", "=", True), _c("cards10", ">=", 3), _c("cards_ratio", ">", 2),
      _c("trusted_merchant", "=", False)], "BLOCK", "ACTIVE"),
    (2, "Viaje imposible", [_c("dist_km", ">", 500)], "BLOCK", "ACTIVE"),
    (3, "Prueba de tarjeta", [_c("small10", ">=", 4)], "BLOCK", "ACTIVE"),
    (4, "Dispositivo nuevo y monto alto para el cliente",
     [_c("dev_new", "=", True), _c("amt_ratio", ">", 2)], "REVIEW", "ACTIVE"),
    (5, "Transferencia alta a cuenta nueva",
     [_c("channel", "=", "Transferencia"), _c("amount_usd", ">", 1000), _c("dest_new", "=", True)], "BLOCK", "TEST"),
]


def default_config() -> dict:
    stamp = "2026-12-02T09:00:00-05:00"
    return {
        "version": 1,
        "rules": [
            {"id": i, "name": n, "conditions": c, "action": a, "state": s, "origin": "seed",
             "updated_by": "Insbuilt y Riesgo", "updated_at": stamp}
            for i, n, c, a, s in SEED_RULES
        ],
        "next_rule_id": 6,
        "sensitivity": "balanced",
        "trusted_merchants": ["Apple", "Amazon", "Netflix", "Uber"],
        "modules": {"ml": True, "ai_explanation": True, "cases": True, "regulatory_reports": False, "kpis": True},
        "changelog": [{"at": stamp, "who": "Insbuilt y Riesgo", "what": "Reglas iniciales del levantamiento"}],
    }


# ---------- validation ----------

def validate_conditions(conditions) -> list:
    if not isinstance(conditions, list) or not conditions:
        raise ValueError("La regla necesita al menos una condición.")
    out = []
    for c in conditions:
        if not isinstance(c, dict):
            raise ValueError("Condición inválida.")
        field, op, value = c.get("field"), c.get("op"), c.get("value")
        if field not in FIELDS:
            raise ValueError(f"Dato desconocido: {field}.")
        kind, ops = FIELDS[field]
        if op not in ops:
            raise ValueError(f"Comparación no válida para {field}: {op}.")
        if kind == "number":
            if isinstance(value, bool):
                raise ValueError(f"{field} necesita un número.")
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"{field} necesita un número.") from None
            value = int(value) if value.is_integer() else value
        elif kind == "boolean":
            if value in ("sí", "si", "true", "True"):
                value = True
            elif value in ("no", "false", "False"):
                value = False
            if not isinstance(value, bool):
                raise ValueError(f"{field} necesita sí o no.")
        elif value not in CHANNELS:
            raise ValueError("Canal inválido.")
        out.append({"field": field, "op": op, "value": value})
    return out


def _check(cond_value, op, v) -> bool:
    if op == ">":
        return v > cond_value
    if op == ">=":
        return v >= cond_value
    if op == "<":
        return v < cond_value
    return v == cond_value


def matches(conditions: list, features: dict) -> bool:
    return all(_check(c["value"], c["op"], features[c["field"]]) for c in conditions)


def describe_conditions(conditions: list) -> str:
    parts = []
    for c in conditions:
        if FIELDS[c["field"]][0] == "boolean":
            parts.append(f"{c['field']} = {'sí' if c['value'] else 'no'}")
        else:
            parts.append(f"{c['field']} {c['op']} {c['value']}")
    return " y ".join(parts)


# ---------- mutations (pure) ----------

def _commit(doc: dict, who: str, what: str, at: str) -> dict:
    doc["version"] = int(doc.get("version", 0)) + 1
    doc["changelog"] = ([{"at": at, "who": who, "what": what}] + doc.get("changelog", []))[:MAX_CHANGELOG]
    return doc


def create_rule(doc: dict, body: dict, at: str | None = None) -> tuple[dict, dict]:
    at = at or fmt.iso(fmt.now())
    doc = copy.deepcopy(doc)
    name = str(body.get("name") or "").strip() or "Regla sin nombre"
    action = body.get("action", "REVIEW")
    state = body.get("state", "TEST")
    origin = body.get("origin", "manual")
    who = str(body.get("updated_by") or "Admin Riesgo")
    if action not in ACTIONS:
        raise ValueError("Acción inválida.")
    if state not in STATES:
        raise ValueError("Estado inválido.")
    if origin not in ("manual", "suggested"):
        raise ValueError("Origen inválido.")
    rule = {"id": doc["next_rule_id"], "name": name[:120], "conditions": validate_conditions(body.get("conditions")),
            "action": action, "state": state, "origin": origin, "updated_by": who, "updated_at": at}
    doc["next_rule_id"] += 1
    doc["rules"].insert(0, rule)
    what = (f"creó en prueba la regla sugerida «{rule['name']}»" if origin == "suggested"
            else f"creó «{rule['name']}» ({STATE_ES[state]})")
    return _commit(doc, who, what, at), rule


def update_rule(doc: dict, rule_id: int, body: dict, at: str | None = None) -> tuple[dict, dict]:
    at = at or fmt.iso(fmt.now())
    doc = copy.deepcopy(doc)
    rule = next((r for r in doc["rules"] if r["id"] == rule_id), None)
    if rule is None:
        raise KeyError("Regla no encontrada.")
    who = str(body.get("updated_by") or "Admin Riesgo")
    changes = []
    if "name" in body:
        rule["name"] = str(body["name"]).strip()[:120] or rule["name"]
        changes.append("cambió el nombre de")
    if "conditions" in body:
        rule["conditions"] = validate_conditions(body["conditions"])
        changes.append("cambió las condiciones de")
    if "action" in body:
        if body["action"] not in ACTIONS:
            raise ValueError("Acción inválida.")
        rule["action"] = body["action"]
    if "state" in body:
        if body["state"] not in STATES:
            raise ValueError("Estado inválido.")
        rule["state"] = body["state"]
    if not any(k in body for k in ("name", "conditions", "action", "state")):
        raise ValueError("No hay cambios.")
    rule["updated_by"], rule["updated_at"] = who, at
    if "state" in body and len(body.keys() - {"updated_by"}) == 1:
        what = f"cambió «{rule['name']}» a {STATE_ES[rule['state']]}"
    elif "action" in body and len(body.keys() - {"updated_by"}) == 1:
        what = f"cambió la acción de «{rule['name']}» a {ACTION_ES[rule['action']]}"
    else:
        what = f"editó «{rule['name']}»"
    return _commit(doc, who, what, at), rule


def delete_rule(doc: dict, rule_id: int, who: str = "Admin Riesgo", at: str | None = None) -> dict:
    at = at or fmt.iso(fmt.now())
    doc = copy.deepcopy(doc)
    rule = next((r for r in doc["rules"] if r["id"] == rule_id), None)
    if rule is None:
        raise KeyError("Regla no encontrada.")
    doc["rules"] = [r for r in doc["rules"] if r["id"] != rule_id]
    return _commit(doc, who, f"eliminó «{rule['name']}»", at)


def update_policy(doc: dict, body: dict, at: str | None = None) -> dict:
    at = at or fmt.iso(fmt.now())
    doc = copy.deepcopy(doc)
    who = str(body.get("updated_by") or "Admin Riesgo")
    what = []
    if "sensitivity" in body:
        if body["sensitivity"] not in THRESHOLDS:
            raise ValueError("Sensibilidad inválida.")
        doc["sensitivity"] = body["sensitivity"]
        what.append(f"cambió la sensibilidad del modelo a {SENS_ES[doc['sensitivity']]}")
    if "trusted_merchants" in body:
        tm = body["trusted_merchants"]
        if not isinstance(tm, list) or not all(isinstance(x, str) and x.strip() for x in tm):
            raise ValueError("La lista de comercios de confianza es inválida.")
        doc["trusted_merchants"] = sorted({x.strip()[:80] for x in tm})
        what.append("actualizó los comercios de confianza")
    if not what:
        raise ValueError("No hay cambios.")
    return _commit(doc, who, " y ".join(what), at)


def update_modules(doc: dict, body: dict, at: str | None = None) -> dict:
    at = at or fmt.iso(fmt.now())
    doc = copy.deepcopy(doc)
    who = str(body.get("updated_by") or "Admin Riesgo")
    what = []
    for k in MODULES:
        if k in body:
            if not isinstance(body[k], bool):
                raise ValueError(f"{k} debe ser verdadero o falso.")
            if doc["modules"][k] != body[k]:
                what.append(f"{'encendió' if body[k] else 'apagó'} «{MODULE_ES[k]}»")
            doc["modules"][k] = body[k]
    if not any(k in body for k in MODULES):
        raise ValueError("No hay cambios.")
    return _commit(doc, who, ", ".join(what) or "confirmó los módulos", at)


def policy_view(doc: dict) -> dict:
    return {"sensitivity": doc["sensitivity"], "thresholds": THRESHOLDS,
            "trusted_merchants": doc["trusted_merchants"], "policy_version": doc["version"]}


def modules_view(doc: dict) -> dict:
    return {"base": True, **doc["modules"], "policy_version": doc["version"]}
