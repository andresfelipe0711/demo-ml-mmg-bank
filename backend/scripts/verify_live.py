"""End-to-end check of a deployed backend over HTTP and WebSocket.

    uv run python scripts/verify_live.py https://<api>/ wss://<ws>/demo

Leaves the configuration as it found it (balanced, ML on, test rule deleted) and the simulator stopped.
"""

import asyncio
import json
import sys
import time
import urllib.request

import websockets

API, WS = sys.argv[1].rstrip("/"), sys.argv[2]
MSGS: list = []
results: list = []


def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""), flush=True)


async def listen():
    async with websockets.connect(WS) as ws:
        async for m in ws:
            MSGS.append((time.time(), json.loads(m)))


def msgs(kind, since=0.0):
    return [m["data"] for t, m in MSGS if m["type"] == kind and t >= since]


async def wait_for(pred, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        r = pred()
        if r:
            return r
        await asyncio.sleep(0.5)
    return None


async def main():
    task = asyncio.create_task(listen())
    await asyncio.sleep(2)
    s, h = call("GET", "/v1/health")
    check("health", s == 200 and h["ok"])
    call("POST", "/v1/sim/stop")

    # Each pattern gets its intended decision, and arrives over the WebSocket.
    expected = {
        "monto_fuera_de_rango": lambda d: d == ["BLOCK"],
        "hotel_varias_tarjetas": lambda d: "BLOCK" not in d[:2] and d[2:] == ["BLOCK", "BLOCK"],
        "prueba_de_tarjeta": lambda d: d[3:] == ["BLOCK", "BLOCK"],
        "viaje_imposible": lambda d: d[-1] == "BLOCK",
        "transferencia_cuenta_nueva": lambda d: d[0] in ("BLOCK", "REVIEW"),
        "apple_varias_tarjetas": lambda d: d == ["APPROVE"] * 4,
    }
    blocked_id = None
    for p, ok in expected.items():
        t0 = time.time()
        s, r = call("POST", "/v1/sim/inject", {"pattern": p})
        d = [i["decision"]["decision"] for i in r["items"]] if s == 200 else []
        check(f"inject {p}", s == 200 and ok(d), " ".join(d))
        ids = {i["transaction_id"] for i in r.get("items", [])}
        got = await wait_for(lambda: ids <= {x["transaction_id"] for x in msgs("decision", t0 - 1)}, 15)
        check(f"ws decision messages for {p}", got)
        if p == "monto_fuera_de_rango" and d == ["BLOCK"]:
            blocked_id = r["items"][0]["transaction_id"]

    # Explanation from the case flow.
    ex = await wait_for(lambda: [e for e in msgs("explanation_ready") if e["transaction_id"] == blocked_id], 40)
    check("explanation_ready pushed", ex, (ex[0]["source"] + " · " + ex[0]["text"][:90]) if ex else "")
    s, e = call("GET", f"/v1/transactions/{blocked_id}/explanation")
    check("GET explanation ready", s == 200 and e["status"] == "ready" and e["text"], f"{e.get('source')} {e.get('status_line')}")

    # Feed and detail.
    s, feed = call("GET", "/v1/transactions?limit=20")
    check("feed newest first", s == 200 and len(feed["items"]) > 0 and feed["items"][0]["timestamp"] >= feed["items"][-1]["timestamp"])
    s, det = call("GET", f"/v1/transactions/{blocked_id}")
    check("detail item", s == 200 and det["explanation_status"] == "ready" and det["comparison"])

    # A new rule applies to the very next transaction.
    tx = {"channel": "Visa", "amount_usd": 77.77, "customer": {"id": "c_0007"},
          "merchant": {"id": "m_supermercado_central", "name": "Supermercado Central"}}
    s, before = call("POST", "/v1/decisions", tx)
    t0 = time.time()
    s, rule = call("POST", "/v1/rules", {"name": "Verificación: monto exacto", "state": "ACTIVE", "action": "BLOCK",
                                         "conditions": [{"field": "amount_usd", "op": ">", "value": 77.7},
                                                        {"field": "amount_usd", "op": "<", "value": 77.8}]})
    check("create rule", s == 201, f"id {rule.get('id')} test_30d {rule.get('test_30d')} in {time.time() - t0:.1f}s")
    s, after = call("POST", "/v1/decisions", tx)
    check("new rule applied to next transaction", before["decision"] != "BLOCK" and after["decision"] == "BLOCK"
          and any(h["rule_id"] == rule["id"] and h["applied"] for h in after["rules_hit"]),
          f"{before['decision']} -> {after['decision']}")
    check("config_changed pushed", await wait_for(lambda: [m for m in msgs("config_changed", t0) if m["kind"] == "rules"], 10))
    s, _ = call("PUT", f"/v1/rules/{rule['id']}", {"state": "TEST"})
    s, after2 = call("POST", "/v1/decisions", tx)
    check("rule in TEST only logs", after2["decision"] != "BLOCK" and any(not h["applied"] for h in after2["rules_hit"]))
    s, _ = call("DELETE", f"/v1/rules/{rule['id']}")
    check("delete rule", s == 204)
    s, t = call("POST", "/v1/rules/test", {"conditions": [{"field": "amt_merch", "op": ">", "value": 5}]})
    check("rule test 30d", s == 200 and t["fraud"] > 0, json.dumps(t))
    s, sg = call("POST", "/v1/rules/suggestions")
    check("suggested rule", s == 200 and sg["suggestion"], sg["suggestion"]["name"] if sg.get("suggestion") else "")
    s, rules = call("GET", "/v1/rules")
    check("rules list + changelog", s == 200 and len(rules["rules"]) >= 5 and rules["changelog"], rules["changelog"][0]["what"])

    # Sensitivity.
    s, pol = call("PUT", "/v1/policy", {"sensitivity": "strict"})
    s, d = call("POST", "/v1/decisions", tx)
    check("sensitivity strict applied", pol["sensitivity"] == "strict" and d["thresholds"] == {"block": 0.55, "review": 0.3})
    call("PUT", "/v1/policy", {"sensitivity": "balanced"})

    # ML off -> rules decide alone.
    call("PUT", "/v1/modules", {"ml": False})
    s, d = call("POST", "/v1/decisions", {**tx, "amount_usd": 4900})
    check("ml off: model null, rules decide", d["model"] is None, d["decision"])
    s, m = call("PUT", "/v1/modules", {"ml": True})
    check("ml back on", m["ml"] is True)

    # Case resolution.
    s, cases = call("GET", "/v1/cases?status=open")
    open_id = next((c["transaction_id"] for c in cases["items"] if c["transaction_id"] != blocked_id), blocked_id)
    t0 = time.time()
    s, res = call("POST", f"/v1/cases/{open_id}/resolution",
                  {"resolution": "APPROVED_MANUALLY", "reason": "El cliente confirmó la compra", "note": "verificación"})
    check("resolve case", s == 200 and res["case"]["status"] == "resolved")
    check("case_resolved pushed", await wait_for(lambda: [c for c in msgs("case_resolved", t0) if c["transaction_id"] == open_id], 10))
    s, _ = call("POST", f"/v1/cases/{open_id}/resolution", {"resolution": "CONFIRMED_FRAUD"})
    check("resolve twice -> 409", s == 409)
    s, r = call("POST", f"/v1/cases/{blocked_id}/resolution", {"resolution": "CONFIRMED_FRAUD"})
    check("confirm fraud", s == 200)

    # KPIs.
    s, k = call("GET", "/v1/kpis?window=today")
    check("kpis today", s == 200 and k["transactions"] > 0 and k["blocked"] > 0, json.dumps({x: k[x] for x in ("transactions", "blocked", "in_review", "open_cases", "fraud_avoided_usd", "legit_affected")}))
    s, k30 = call("GET", "/v1/kpis?window=30d")
    check("kpis 30d", s == 200 and k30["intercepted_pct"] > 0, f"{k30['intercepted_pct']}%")

    # Simulator: start, receive the stream, stop, confirm the stream stops.
    t0 = time.time()
    s, st = call("POST", "/v1/sim/start", {"minutes": 2, "rate_per_min": 60, "auto_fraud": False})
    check("sim start", s == 200 and st["running"] and st["stops_at"])
    check("sim_status pushed", await wait_for(lambda: [x for x in msgs("sim_status", t0) if x["running"]], 10))
    got = await wait_for(lambda: len([x for x in msgs("decision", t0) if x["source"] == "stream"]) >= 8, 30)
    check("stream decisions arrive", got, f"{len([x for x in msgs('decision', t0) if x['source'] == 'stream'])} in {time.time() - t0:.0f}s")
    s, st = call("POST", "/v1/sim/stop")
    check("sim stop", s == 200 and not st["running"], f"generated {st['generated']}")
    await asyncio.sleep(4)
    t1 = time.time()
    await asyncio.sleep(10)
    late = [x for x in msgs("decision", t1) if x["source"] == "stream"]
    check("stream stopped", not late, f"{len(late)} after stop")
    s, d = call("POST", "/v1/sim/inject", {"pattern": "monto_fuera_de_rango"})
    check("inject works while stopped", s == 200 and d["items"][0]["decision"]["decision"] == "BLOCK")

    task.cancel()
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed" + (f"; failed: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
