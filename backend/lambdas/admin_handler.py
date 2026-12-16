"""HTTP API for the console: feed, cases, rules, policy, modules, KPIs, explanations, simulator."""

import json
import os
import random
import re
import time
import uuid

import boto3

import common
from quantia_core import config as cfg
from quantia_core import explain, fmt, generator, kpis, sample

lam = boto3.client("lambda")
DECISION_FN = os.environ.get("DECISION_FUNCTION_NAME", "")
SIM_FN = os.environ.get("SIM_FUNCTION_NAME", "")
GEN = generator.Generator(random.Random())
VERSION = "v1-demo"


# ---------- feed and cases ----------

def list_transactions(q, _):
    limit = max(1, min(200, int(q.get("limit") or 100)))
    return 200, {"items": common.query_index("gsi1", "gsi1pk", "FEED", limit, q.get("before"))}


def get_transaction(_q, _b, tx_id):
    item = common.get_item(tx_id)
    if not item:
        return 404, ("not_found", "Transacción no encontrada.")
    return 200, common.public_item(item)


def get_explanation(_q, _b, tx_id):
    item = common.get_item(tx_id)
    if not item:
        return 404, ("not_found", "Transacción no encontrada.")
    stored = item.get("_explanation")
    if stored:
        return 200, stored
    base = {"transaction_id": tx_id, "text": None, "next_step": None, "source": None, "status_line": None,
            "generated_at": None, "model_id": None}
    if item["decision"]["decision"] == "APPROVE":
        t = explain.template(item)
        return 200, {**base, "status": "ready", "text": t["text"], "next_step": t["next_step"], "source": "plantilla",
                     "generated_at": fmt.iso(fmt.now())}
    if item["explanation_status"] == "disabled":
        return 200, {**base, "status": "disabled"}
    return 200, {**base, "status": "pending"}


def list_cases(q, _):
    status = q.get("status") or "open"
    if status not in ("open", "resolved", "all"):
        return 400, ("bad_request", "status debe ser open, resolved o all.")
    limit = max(1, min(200, int(q.get("limit") or 100)))
    if status == "all":
        items = common.query_index("gsi2", "gsi2pk", "CASE#open", limit) + common.query_index("gsi2", "gsi2pk", "CASE#resolved", limit)
        items = sorted(items, key=lambda i: i["timestamp"], reverse=True)[:limit]
    else:
        items = common.query_index("gsi2", "gsi2pk", f"CASE#{status}", limit)
    st = common.get_stats(fmt.now())
    labels = common.from_ddb(common.table.get_item(Key={"pk": "LABELS", "sk": "TOTAL"}).get("Item") or {})
    summary = {"open": common.count_index("gsi2", "gsi2pk", "CASE#open"), "blocked_today": int(st.get("blocked", 0)),
               "in_review_today": int(st.get("review", 0)), "resolved_today": int(st.get("resolved", 0)),
               "labels_total": int(labels.get("n", 0))}
    return 200, {"items": items, "summary": summary}


REASONS_REQUIRED = ("APPROVED_MANUALLY",)


def resolve_case(_q, b, tx_id):
    res = b.get("resolution")
    if res not in ("APPROVED_MANUALLY", "CONFIRMED_FRAUD"):
        return 400, ("bad_request", "resolution debe ser APPROVED_MANUALLY o CONFIRMED_FRAUD.")
    reason = (b.get("reason") or "").strip()
    if res in REASONS_REQUIRED and not reason:
        return 400, ("bad_request", "Indique el motivo de la aprobación.")
    item = common.get_item(tx_id)
    if not item:
        return 404, ("not_found", "Transacción no encontrada.")
    if item["case"]["status"] == "resolved":
        return 409, ("conflict", "El caso ya fue resuelto.")
    now = fmt.now()
    item.pop("_explanation", None)
    prev_status = item["case"]["status"]
    item["case"] = {"status": "resolved", "resolution": res, "reason": reason or None,
                    "note": (b.get("note") or "").strip()[:500] or None,
                    "analyst": (b.get("analyst") or "Analista Riesgo").strip()[:80], "resolved_at": fmt.iso(now)}
    t = common.table
    t.update_item(Key={"pk": f"TX#{tx_id}", "sk": "TX"},
                  UpdateExpression="SET body = :b, gsi2pk = :p, gsi2sk = :s",
                  ConditionExpression="attribute_exists(pk)",
                  ExpressionAttributeValues={":b": common.dumps(item), ":p": "CASE#resolved",
                                             ":s": f"{item['timestamp']}#{tx_id}"})
    # Label for future retraining + audit entry (the event also reaches the S3 audit log).
    label = {"pk": f"LABEL#{tx_id}", "sk": "LABEL", "label": "fraud" if res == "CONFIRMED_FRAUD" else "legit",
             "resolution": res, "decision": item["decision"]["decision"], "features": common.dumps(item["features"]),
             "analyst": item["case"]["analyst"], "at": fmt.iso(now)}
    t.put_item(Item=label)
    t.update_item(Key={"pk": "LABELS", "sk": "TOTAL"}, UpdateExpression="ADD n :one", ExpressionAttributeValues={":one": 1})
    amount = item["transaction"]["amount_usd"]
    dec = item["decision"]["decision"]
    adds = {"resolved": 1}
    if res == "APPROVED_MANUALLY" and prev_status == "open":
        adds["legit_affected"] = 1
        if dec == "BLOCK":
            adds["released_usd"] = amount
    if res == "CONFIRMED_FRAUD" and dec != "BLOCK":
        adds["confirmed_approved_usd"] = amount
    common.add_stats(fmt.parse(item["timestamp"]), adds)
    common.publish("case_resolved", item)
    return 200, item


# ---------- rules / policy / modules ----------

def _rule_view(r, doc, stats):
    t = sample.rule_test(r["conditions"], doc)
    return {**r, "test_30d": {"matched": t["matched"], "fraud": t["fraud"], "legit": t["legit"]},
            "hits_today": int(stats.get(f"rule_{r['id']}", 0))}


def get_rules(_q, _b):
    doc = common.admin_config()
    stats = common.get_stats(fmt.now())
    return 200, {"rules": [_rule_view(r, doc, stats) for r in doc["rules"]], "policy_version": doc["version"],
                 "changelog": doc["changelog"]}


def _mutate(fn, kind):
    for _ in range(3):
        old = common.admin_config()
        new, extra = fn(old)
        try:
            common.publish_config(old, new, kind)
            return new, extra
        except common.ConfigConflict:
            time.sleep(0.2)
    raise common.ConfigConflict()


def create_rule(_q, b):
    new, rule = _mutate(lambda d: cfg.create_rule(d, b), "rules")
    return 201, _rule_view(rule, new, common.get_stats(fmt.now()))


def update_rule(_q, b, rid):
    new, rule = _mutate(lambda d: cfg.update_rule(d, int(rid), b), "rules")
    return 200, _rule_view(rule, new, common.get_stats(fmt.now()))


def delete_rule(_q, b, rid):
    _mutate(lambda d: (cfg.delete_rule(d, int(rid), (b or {}).get("updated_by") or "Admin Riesgo"), None), "rules")
    return 204, None


def test_rule(_q, b):
    return 200, sample.rule_test(b.get("conditions"), common.admin_config())


def suggest_rule(_q, _b):
    return 200, {"suggestion": sample.suggestion(common.admin_config())}


def get_policy(_q, _b):
    return 200, cfg.policy_view(common.admin_config())


def put_policy(_q, b):
    new, _ = _mutate(lambda d: (cfg.update_policy(d, b), None), "policy")
    return 200, cfg.policy_view(new)


def get_modules(_q, _b):
    return 200, cfg.modules_view(common.admin_config())


def put_modules(_q, b):
    new, _ = _mutate(lambda d: (cfg.update_modules(d, b), None), "modules")
    return 200, cfg.modules_view(new)


def get_kpis(q, _b):
    window = q.get("window") or "today"
    doc = common.admin_config()
    k30 = sample.kpis_30d(doc)
    if window == "30d":
        return 200, k30
    if window != "today":
        return 400, ("bad_request", "window debe ser today o 30d.")
    now = fmt.now()
    return 200, kpis.today(common.get_stats(now), k30["intercepted_pct"], common.count_index("gsi2", "gsi2pk", "CASE#open"), now)


# ---------- simulator ----------

def get_sim(_q, _b):
    return 200, common.sim_view(common.sim_state())


def start_sim(_q, b):
    try:
        minutes = float(b.get("minutes", 20))
        rate = int(b.get("rate_per_min", 40))
    except (TypeError, ValueError):
        return 400, ("bad_request", "minutes y rate_per_min deben ser números.")
    if not 0 < minutes <= 60:
        return 400, ("bad_request", "minutes debe estar entre 1 y 60.")
    if not 1 <= rate <= 60:
        return 400, ("bad_request", "rate_per_min debe estar entre 1 y 60.")
    auto = bool(b.get("auto_fraud", False))
    st = common.sim_state()
    now = fmt.now()
    was_running = bool(st.get("running")) and st.get("stops_at", "") > fmt.iso(now)
    run_id = st["run_id"] if was_running else uuid.uuid4().hex
    common.table.update_item(
        Key=common.SIM_KEY,
        UpdateExpression="SET running = :t, auto_fraud = :a, rate_per_min = :r, stops_at = :s, run_id = :id"
                         + ("" if was_running else ", started_at = :n, generated = :z"),
        ExpressionAttributeValues={":t": True, ":a": auto, ":r": rate, ":s": common.minutes_from_now(minutes), ":id": run_id,
                                   **({} if was_running else {":n": fmt.iso(now), ":z": 0})},
    )
    if not was_running:
        lam.invoke(FunctionName=SIM_FN, InvocationType="Event", Payload=json.dumps({"run_id": run_id}).encode())
    view = common.sim_view(common.sim_state())
    common.publish("sim_status", view)
    return 200, view


def stop_sim(_q, _b):
    common.table.update_item(Key=common.SIM_KEY, UpdateExpression="SET running = :f REMOVE stops_at",
                             ExpressionAttributeValues={":f": False})
    view = common.sim_view(common.sim_state())
    common.publish("sim_status", view)
    return 200, view


def decide_direct(raw, source, pattern):
    r = lam.invoke(FunctionName=DECISION_FN, Payload=json.dumps({"tx": raw, "source": source, "pattern": pattern}).encode())
    out = json.loads(r["Payload"].read())
    if r.get("FunctionError"):
        raise RuntimeError(out.get("errorMessage", "decision failed"))
    return out


def run_pattern(pattern: str, source: str = "inject") -> list:
    st = common.sim_state()
    txs = GEN.pattern(pattern, int(st.get("hotel_variant", 0)), st.get("recent_customers", []))
    common.remember_pattern_customers([t["customer"]["id"] for t in txs], pattern == "hotel_varias_tarjetas")
    items = []
    for i, raw in enumerate(txs):
        if i:
            time.sleep(generator.PATTERN_GAP_S)
        items.append(decide_direct(raw, source, pattern))
    return items


def inject(_q, b):
    pattern = b.get("pattern")
    if pattern not in generator.PATTERNS:
        return 400, ("bad_request", "Patrón desconocido. Use uno de: " + ", ".join(generator.PATTERNS) + ".")
    return 200, {"pattern": pattern, "items": run_pattern(pattern)}


def health(_q, _b):
    return 200, {"ok": True, "version": VERSION, "time": fmt.iso(fmt.now())}


ROUTES = [
    ("GET", r"/v1/health", health),
    ("GET", r"/v1/transactions", list_transactions),
    ("GET", r"/v1/transactions/([^/]+)/explanation", get_explanation),
    ("GET", r"/v1/transactions/([^/]+)", get_transaction),
    ("GET", r"/v1/cases", list_cases),
    ("POST", r"/v1/cases/([^/]+)/resolution", resolve_case),
    ("GET", r"/v1/rules", get_rules),
    ("POST", r"/v1/rules", create_rule),
    ("POST", r"/v1/rules/test", test_rule),
    ("POST", r"/v1/rules/suggestions", suggest_rule),
    ("PUT", r"/v1/rules/(\d+)", update_rule),
    ("DELETE", r"/v1/rules/(\d+)", delete_rule),
    ("GET", r"/v1/policy", get_policy),
    ("PUT", r"/v1/policy", put_policy),
    ("GET", r"/v1/modules", get_modules),
    ("PUT", r"/v1/modules", put_modules),
    ("GET", r"/v1/kpis", get_kpis),
    ("GET", r"/v1/sim", get_sim),
    ("POST", r"/v1/sim/start", start_sim),
    ("POST", r"/v1/sim/stop", stop_sim),
    ("POST", r"/v1/sim/inject", inject),
]


def handler(event, _ctx):
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/").rstrip("/") or "/"
    q = event.get("queryStringParameters") or {}
    known_path = False
    for m, pat, fn in ROUTES:
        mt = re.fullmatch(pat, path)
        if not mt:
            continue
        known_path = True
        if m != method:
            continue
        try:
            b = common.body_of(event) if method in ("POST", "PUT", "DELETE") else {}
            status, out = fn(q, b, *mt.groups())
        except ValueError as e:
            return common.err(400, "bad_request", str(e))
        except KeyError as e:
            return common.err(404, "not_found", str(e.args[0]) if e.args else "No encontrado.")
        except common.ConfigConflict:
            return common.err(409, "conflict", "Otro cambio se publicó al mismo tiempo. Intente de nuevo.")
        except Exception:  # noqa: BLE001
            common.log.exception("unhandled")
            return common.err(500, "internal", "Error interno. Intente de nuevo.")
        if status >= 400:
            return common.err(status, *out)
        return common.resp(status, out)
    if known_path:
        return common.err(405, "bad_request", "Método no permitido.")
    return common.err(404, "not_found", "Ruta no encontrada.")
