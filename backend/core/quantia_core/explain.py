"""Explanations built only from the decision payload.

- `template(item)`: deterministic Spanish text (fallback, and for approvals).
- `prompt(item)`: the language-model prompt; it carries only the decision payload.
- `numbers_supported(text, item)`: guardrail that rejects model text quoting numbers
  that are not in the payload.
"""

import json
import re

from . import fmt

NEXT_STEPS = {
    "small10": "Bloquear la tarjeta y emitir una nueva: los cobros pequeños suelen anteceder a un cobro grande.",
    "dist_km": "Confirmar con el cliente. Si no está de viaje, mantener el bloqueo y reemitir la tarjeta.",
    "dest_new": "Retener la transferencia y confirmar con el cliente antes de liberarla.",
    "cards_ratio": "Contactar a los titulares afectados y evaluar bloquear el comercio para toda la billetera.",
    "amt_merch": "Contactar al cliente por un canal conocido. Si no reconoce el cobro, mantener el bloqueo y reemitir la tarjeta.",
    "amt_ratio": "Contactar al cliente por un canal conocido. Si no reconoce el cobro, mantener el bloqueo y reemitir la tarjeta.",
    "default": "Confirmar con el cliente antes de autorizar.",
}
VERB = {"BLOCK": "se bloqueó como posible fraude", "REVIEW": "se envió a revisión", "APPROVE": "se aprobó"}


def _signals(item) -> list[str]:
    """Feature keys that explain the decision, strongest first."""
    f, m = item["features"], item["decision"].get("model")
    if m:
        keyed = {c["feature"]: c["contribution"] for c in m["contributions"]}
        return [k for k, v in sorted(keyed.items(), key=lambda kv: -kv[1]) if v > 0.3]
    out = []
    for k, cond in (("small10", f["small10"] >= 2), ("dist_km", f["dist_km"] > 300), ("dest_new", f["dest_new"]),
                    ("cards_ratio", f["cards_ratio"] > 1.5 and not f["trusted_merchant"] and f["channel"] != "Transferencia"),
                    ("amt_merch", f["amt_merch"] > 1.5), ("amt_ratio", f["amt_ratio"] > 2),
                    ("merch_new", f["merch_new"]), ("dev_new", f["dev_new"]), ("vel10", f["vel10"] > 3)):
        if cond:
            out.append(k)
    return out


def _phrase(k, item) -> str:
    tx, f, p = item["transaction"], item["features"], item["profile"]
    m, amt = tx["merchant"]["name"], tx["amount_usd"]
    if k == "amt_merch":
        return (f"{m} normalmente recibe pagos de hasta {fmt.usd_short(p['merchant_normal_max_usd'])} y esta fue por "
                f"{fmt.usd_short(amt)}, unas {round(f['amt_merch'])} veces más")
    if k == "amt_ratio":
        return f"el cliente suele gastar hasta {fmt.usd_short(p['customer_normal_max_usd'])} por transacción y esta fue de {fmt.usd_short(amt)}"
    if k == "cards_ratio":
        n = p["merchant_normal_cards_10m"]
        return (f"{m} cobró a {f['cards10']} tarjetas distintas en 10 minutos, cuando lo normal para este comercio es "
                f"{'menos de una' if n < 1 else n}")
    if k == "merch_new":
        return "el cliente nunca había comprado en este comercio"
    if k == "dev_new":
        usual = p.get("customer_usual_device")
        return "se hizo desde un dispositivo que el cliente no había usado antes" + (f" (normalmente usa un {usual})" if usual else "")
    if k == "dist_km":
        ago = p.get("previous_minutes_ago")
        when = f"hace {ago} minutos " if ago is not None else "antes "
        return f"{when}la tarjeta se usó en {p['previous_city']}, a {round(f['dist_km'])} km de {tx['city']}"
    if k == "vel10":
        return f"el cliente hizo {f['vel10']} transacciones en 10 minutos"
    if k == "small10":
        return f"hubo {f['small10']} cobros menores a USD 2 en 10 minutos, típico de una prueba de tarjeta"
    if k == "dest_new":
        return "la cuenta destino nunca había recibido dinero de este cliente"
    return ""


def next_step(item) -> str | None:
    if item["decision"]["decision"] == "APPROVE":
        return None
    for k in _signals(item):
        if k in NEXT_STEPS:
            return NEXT_STEPS[k]
    return NEXT_STEPS["default"]


def template(item) -> dict:
    d = item["decision"]
    ph = [x for x in (_phrase(k, item) for k in _signals(item)) if x]
    applied = [r for r in d["rules_hit"] if r["applied"]]
    if d["decision"] == "APPROVE" and not ph:
        p1 = ("Esta transacción se aprobó: el monto, el comercio, el dispositivo y la ubicación coinciden con el "
              "comportamiento habitual del cliente.")
    else:
        p1 = f"Esta transacción {VERB[d['decision']]} porque {ph[0] if ph else 'cumplió una regla configurada por Riesgo'}."
        if len(ph) > 1:
            p1 += " Además, " + ", y ".join(ph[1:3]) + "."
    paras = [p1]
    if applied:
        names = " y ".join(f"«{r['name']}»" for r in applied)
        paras.append(f"También coincide con {'las reglas' if len(applied) > 1 else 'la regla'} {names}.")
    return {"text": "\n\n".join(paras), "next_step": next_step(item)}


SYSTEM = (
    "Eres un analista de prevención de fraude de una billetera digital en Panamá. Escribes para personal de "
    "negocio, en español claro y breve, sin jerga técnica: no menciones modelos, puntajes, SHAP, ni servicios de "
    "nube. Usa SOLO los datos del JSON que te doy. No inventes cifras, fechas, nombres ni causas: cada número que "
    "escribas debe aparecer en los datos (puedes redondearlo). Si un dato no está, no lo menciones."
)


def _references(item) -> dict:
    p, f = item["profile"], item["features"]
    refs = {
        "pago_maximo_normal_en_este_comercio_para_cualquier_cliente_usd": p["merchant_normal_max_usd"],
        "veces_el_normal_del_comercio": f["amt_merch"],
        "gasto_maximo_normal_de_este_cliente_por_transaccion_usd": p["customer_normal_max_usd"],
        "veces_el_normal_del_cliente": f["amt_ratio"],
        "tarjetas_distintas_en_este_comercio_ultimos_10_min": f["cards10"],
        "tarjetas_distintas_normales_en_este_comercio_10_min": p["merchant_normal_cards_10m"],
        "transacciones_del_cliente_ultimos_10_min": f["vel10"],
        "cobros_menores_a_usd_2_ultimos_10_min": f["small10"],
        "comercio_nuevo_para_el_cliente": f["merch_new"],
        "dispositivo_nuevo": f["dev_new"],
        "dispositivo_habitual_del_cliente": p.get("customer_usual_device"),
        "cuenta_destino_nueva": f["dest_new"],
        "ciudad_de_la_transaccion_anterior": p.get("previous_city"),
        "minutos_desde_la_transaccion_anterior": p.get("previous_minutes_ago"),
        "km_desde_la_transaccion_anterior": f["dist_km"],
        "comercio_de_confianza": f["trusted_merchant"],
    }
    return {k: v for k, v in refs.items() if v is not None}


def payload(item) -> dict:
    """The only data the language model sees."""
    d = item["decision"]
    return {
        "decision": {"APPROVE": "aprobada", "REVIEW": "enviada a revisión", "BLOCK": "bloqueada"}[d["decision"]],
        "transaccion": {
            "comercio": item["transaction"]["merchant"]["name"],
            "monto_usd": item["transaction"]["amount_usd"],
            "canal": item["transaction"]["channel"],
            "ciudad": item["transaction"]["city"],
        },
        "datos_frente_a_lo_normal": [
            {"dato": r["label"], "esta_transaccion": r["value"], "lo_normal": r["normal"], "fuera_de_lo_normal": r["high"]}
            for r in item["comparison"]
        ],
        "referencias": _references(item),
        "aporte_al_riesgo": ([{"dato": c["label"], "aporte": c["contribution"]} for c in d["model"]["contributions"]]
                             if d.get("model") else None),
        "probabilidad_de_fraude": d["model"]["fraud_probability"] if d.get("model") else None,
        "reglas_que_coincidieron": [
            {"nombre": r["name"], "accion": r["action"], "estado": r["state"], "aplicada": r["applied"]}
            for r in d["rules_hit"]
        ],
    }


def prompt(item) -> str:
    return (
        "Datos de la decisión (JSON):\n"
        + json.dumps(payload(item), ensure_ascii=False, indent=1)
        + "\n\nEscribe la explicación del caso para el analista. Responde SOLO con un objeto JSON con dos claves:\n"
        '- "texto": uno o dos párrafos (separados por una línea en blanco) que digan por qué la transacción fue '
        "aprobada, enviada a revisión o bloqueada, comparando cada dato con lo normal. Máximo 80 palabras. Menciona primero lo que se salió de lo normal.\n"
        '- "siguiente_paso": una frase con la acción recomendada al analista.'
    )


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers_in(obj, acc: set):
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        acc.add(float(obj))
    elif isinstance(obj, str):
        for n in _NUM.findall(obj):
            try:
                acc.add(float(n.replace(",", "")))
            except ValueError:
                pass
    elif isinstance(obj, dict):
        for v in obj.values():
            _numbers_in(v, acc)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _numbers_in(v, acc)


def numbers_supported(text: str, item) -> bool:
    """True when every number in `text` is (a rounding of) a number in the payload. Small counts are allowed."""
    allowed: set = set()
    _numbers_in(payload(item), allowed)
    allowed |= {round(x) for x in list(allowed)} | {round(x * 100) for x in list(allowed) if x <= 1}
    for raw in _NUM.findall(text):
        try:
            n = float(raw.replace(",", ""))
        except ValueError:
            return False
        if n <= 10 and n == int(n):
            continue
        if not any(abs(n - a) <= max(1.0, 0.02 * abs(a)) for a in allowed):
            return False
    return True
