"""Transaction stream. Idle unless started; while running it streams at rate_per_min through the
real decision Lambda, re-invoking itself about every 50 s until stopped or past stops_at."""

import json
import os
import random
import time

import boto3

import admin_handler
import common
from quantia_core import fmt, generator

lam = boto3.client("lambda")
SELF = os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "")
SLICE_S = 50
GEN = generator.Generator(random.Random())


def _active(st, run_id) -> bool:
    return bool(st.get("running")) and st.get("run_id") == run_id


def handler(event, _ctx):
    run_id = event.get("run_id")
    end = time.monotonic() + SLICE_S
    st = common.sim_state()
    since_fraud, next_fraud = 0, random.randint(25, 45)
    while time.monotonic() < end:
        st = common.sim_state()
        if not _active(st, run_id):
            break
        if st.get("stops_at") and st["stops_at"] <= fmt.iso(fmt.now()):
            common.table.update_item(Key=common.SIM_KEY, UpdateExpression="SET running = :f REMOVE stops_at",
                                     ConditionExpression="run_id = :id",
                                     ExpressionAttributeValues={":f": False, ":id": run_id})
            common.publish("sim_status", common.sim_view(common.sim_state()))
            break
        tick = time.monotonic()
        n = 0
        try:
            admin_handler.decide_direct(GEN.normal(st.get("recent_customers", [])), "stream", None)
            n += 1
            since_fraud += 1
            if st.get("auto_fraud") and since_fraud >= next_fraud:
                since_fraud, next_fraud = 0, random.randint(25, 45)
                n += len(admin_handler.run_pattern(random.choice(generator.AUTO_PATTERNS), "inject"))
        except Exception:  # noqa: BLE001 - keep streaming
            common.log.exception("stream tick failed")
        if n:
            common.table.update_item(Key=common.SIM_KEY, UpdateExpression="ADD generated :n",
                                     ExpressionAttributeValues={":n": n})
        gap = 60.0 / max(1, int(st.get("rate_per_min", 40)))
        time.sleep(max(0.0, gap - (time.monotonic() - tick)))
    if _active(common.sim_state(), run_id):
        lam.invoke(FunctionName=SELF, InvocationType="Event", Payload=json.dumps({"run_id": run_id}).encode())
    return {"ok": True}
