"""Synchronous decision: POST /v1/decisions, or a direct invoke from the simulator / inject.

Direct invoke payload: {"tx": {...raw transaction...}, "source": "stream|inject", "pattern": "..."}
returns the full item. Over HTTP it returns the decision object.
"""

import time

import common
from quantia_core import engine, fmt

STORE = common.DynamoStore()


def handler(event, _ctx):
    t0 = time.perf_counter()
    direct = "tx" in event
    try:
        raw = event["tx"] if direct else common.body_of(event)
        doc = common.current_config()
        item = engine.process(raw, doc, STORE, now=fmt.now(), source=event.get("source", "api") if direct else "api",
                              pattern=event.get("pattern") if direct else None)
    except ValueError as e:
        if direct:
            raise
        return common.err(400, "bad_request", str(e))
    item["decision"]["latency_ms"] = max(1, round((time.perf_counter() - t0) * 1000))
    common.put_item(item)
    # After deciding: counters, then the event that feeds the console, cases and the audit log.
    try:
        common.record_decision_stats(item)
        common.publish("decision", item)
    except Exception:  # noqa: BLE001 - never fail a decision because of post-decision plumbing
        common.log.exception("post-decision publish failed")
    return item if direct else common.resp(200, item["decision"])
