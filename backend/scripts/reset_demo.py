"""Reset the deployed demo to a clean state before presenting.

    uv run python scripts/reset_demo.py --profile insbuilt-dev [--keep-config]

- Stops the simulator.
- Deletes synthetic transactions, cases, labels, day counters, learned profiles and 10-minute counters.
- Unless --keep-config: restores the seed rules, balanced sensitivity, default trusted merchants and
  modules (through the public API, so each change is versioned and published like an admin change),
  then trims the change log the Reglas tab shows back to its seed line, so rehearsal edits are gone.
Open WebSocket connections are kept.
"""

import argparse
import json
import sys
import urllib.request
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from quantia_core import config as qcfg  # noqa: E402

STACK = "QuantiaDemoBackend"
WIPE_PREFIXES = ("TX#", "CEV#", "MEV#", "CUST#", "STATS#", "LABEL#", "LABELS")


def call(api, method, path, body=None):
    req = urllib.request.Request(api + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="insbuilt-dev")
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--keep-config", action="store_true")
    a = ap.parse_args()
    s = boto3.Session(profile_name=a.profile, region_name=a.region)
    outs = {o["OutputKey"]: o["OutputValue"] for o in
            s.client("cloudformation").describe_stacks(StackName=STACK)["Stacks"][0]["Outputs"]}
    api = outs["ApiBase"].rstrip("/")
    table_name = next(r["PhysicalResourceId"] for r in
                      s.client("cloudformation").describe_stack_resources(StackName=STACK)["StackResources"]
                      if r["ResourceType"] == "AWS::DynamoDB::GlobalTable")
    call(api, "POST", "/v1/sim/stop")

    table = s.resource("dynamodb").Table(table_name)
    n, kw = 0, {"ProjectionExpression": "pk, sk"}
    with table.batch_writer() as b:
        while True:
            r = table.scan(**kw)
            for it in r["Items"]:
                if it["pk"].startswith(WIPE_PREFIXES):
                    b.delete_item(Key={"pk": it["pk"], "sk": it["sk"]})
                    n += 1
            if "LastEvaluatedKey" not in r:
                break
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    table.update_item(Key={"pk": "SIM", "sk": "STATE"}, UpdateExpression="SET generated = :z REMOVE recent_customers",
                      ExpressionAttributeValues={":z": 0})
    print(f"deleted {n} items from {table_name}")

    if not a.keep_config:
        default = qcfg.default_config()
        seed = {r["id"]: r for r in default["rules"]}
        for r in call(api, "GET", "/v1/rules")["rules"]:
            if r["id"] not in seed:
                call(api, "DELETE", f"/v1/rules/{r['id']}", {"updated_by": "Reinicio de la demo"})
            elif any(r[k] != seed[r["id"]][k] for k in ("name", "conditions", "action", "state")):
                call(api, "PUT", f"/v1/rules/{r['id']}", {k: seed[r["id"]][k] for k in ("name", "conditions", "action", "state")}
                     | {"updated_by": "Reinicio de la demo"})
        pol = call(api, "GET", "/v1/policy")
        if pol["sensitivity"] != default["sensitivity"] or sorted(pol["trusted_merchants"]) != sorted(default["trusted_merchants"]):
            call(api, "PUT", "/v1/policy", {"sensitivity": default["sensitivity"],
                                            "trusted_merchants": default["trusted_merchants"], "updated_by": "Reinicio de la demo"})
        mods = call(api, "GET", "/v1/modules")
        if any(mods[k] != v for k, v in default["modules"].items()):
            call(api, "PUT", "/v1/modules", {**default["modules"], "updated_by": "Reinicio de la demo"})
        # The admin API reads the change log from the DynamoDB mirror; decisions never use it.
        cur = table.get_item(Key={"pk": "CONFIG", "sk": "CURRENT"}).get("Item")
        if cur:
            doc = json.loads(cur["doc"])
            doc["changelog"] = default["changelog"]
            table.update_item(Key={"pk": "CONFIG", "sk": "CURRENT"}, UpdateExpression="SET #d = :d",
                              ConditionExpression="version = :v", ExpressionAttributeNames={"#d": "doc"},
                              ExpressionAttributeValues={":d": json.dumps(doc, ensure_ascii=False, separators=(",", ":")),
                                                         ":v": cur["version"]})
        print("configuration restored to the seed rules, balanced sensitivity and default modules; change log trimmed")


if __name__ == "__main__":
    main()
