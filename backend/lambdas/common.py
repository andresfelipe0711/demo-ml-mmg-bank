"""Shared AWS helpers for the Lambdas: DynamoDB store, configuration, events, HTTP responses.

Single DynamoDB table (pk, sk, ttl) with two GSIs:
  CUST#<id> / PROFILE           learned customer profile (string sets, last city/time)
  CEV#<id>  / <ts>#<tx>         customer 10-minute events (ttl)
  MEV#<key> / <ts>#<tx>         merchant / destination 10-minute events (ttl)
  TX#<id>   / TX                transaction item (JSON in `body`); gsi1 FEED by time, gsi2 CASE#open|resolved
  STATS#<yyyy-mm-dd> / DAY      day counters (ADD)
  SIM / STATE                   simulator state
  WS / <connection id>          WebSocket connections (ttl)
  CONFIG / CURRENT              mirror + pointer of the published configuration
  LABELS / TOTAL                analyst labels counter; LABEL#<tx> / LABEL items
"""

import json
import logging
import os
import time
from datetime import timedelta
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config

from quantia_core import config as cfg
from quantia_core import fmt

log = logging.getLogger()
log.setLevel(logging.INFO)

TABLE = os.environ.get("TABLE_NAME", "")
BUS = os.environ.get("EVENT_BUS_NAME", "")
APPCONFIG_APP = os.environ.get("APPCONFIG_APP_ID", "")
APPCONFIG_ENV = os.environ.get("APPCONFIG_ENV_ID", "")
APPCONFIG_PROFILE = os.environ.get("APPCONFIG_PROFILE_ID", "")
APPCONFIG_STRATEGY = os.environ.get("APPCONFIG_STRATEGY_ID", "")
CONFIG_CACHE_S = float(os.environ.get("CONFIG_CACHE_S", "5"))
EVENT_SOURCE = "quantia.demo"
TTL_EVENTS_S = 3600
TTL_TX_S = 14 * 24 * 3600

_cfg = Config(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=2, read_timeout=10)
ddb = boto3.resource("dynamodb", config=_cfg)
table = ddb.Table(TABLE) if TABLE else None
events = boto3.client("events", config=_cfg)
appconfig = boto3.client("appconfig", config=_cfg)
appconfigdata = boto3.client("appconfigdata", config=_cfg)


# ---------- JSON / DynamoDB conversions ----------

def to_ddb(v):
    if isinstance(v, float):
        return Decimal(str(v))
    if isinstance(v, dict):
        return {k: to_ddb(x) for k, x in v.items()}
    if isinstance(v, list):
        return [to_ddb(x) for x in v]
    return v


def from_ddb(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: from_ddb(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [from_ddb(x) for x in v]
    if isinstance(v, set):
        return {from_ddb(x) for x in v}
    return v


def dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"), default=str)


# ---------- HTTP responses ----------

def resp(status: int, body=None):
    return {"statusCode": status, "headers": {"content-type": "application/json; charset=utf-8"},
            "body": "" if body is None else dumps(body)}


def err(status: int, code: str, message: str):
    return resp(status, {"error": {"code": code, "message": message}})


def body_of(event) -> dict:
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        import base64
        raw = base64.b64decode(raw).decode()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError("El cuerpo no es JSON válido.") from None
    if not isinstance(data, dict):
        raise ValueError("El cuerpo debe ser un objeto JSON.")
    return data


# ---------- DynamoDB store (implements quantia_core.store.Store) ----------

class DynamoStore:
    def customer_state(self, customer_id):
        it = table.get_item(Key={"pk": f"CUST#{customer_id}", "sk": "PROFILE"}).get("Item")
        if not it:
            return None
        return {"known_merchants": set(it.get("known_merchants", ())), "known_devices": set(it.get("known_devices", ())),
                "known_accounts": set(it.get("known_accounts", ())), "last_city": it.get("last_city"),
                "last_ts": it.get("last_ts")}

    def _query(self, pk, since):
        out = []
        kw = {"KeyConditionExpression": Key("pk").eq(pk) & Key("sk").gte(fmt.iso(since))}
        while True:
            r = table.query(**kw)
            out += r["Items"]
            if "LastEvaluatedKey" not in r:
                return out
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def recent_events(self, customer_id, merchant_id, since):
        ce = [{"ts": fmt.parse(i["sk"].split("#")[0]), "amount": float(i["amount"])} for i in self._query(f"CEV#{customer_id}", since)]
        me = [{"ts": fmt.parse(i["sk"].split("#")[0]), "card": i["card"]} for i in self._query(f"MEV#{merchant_id}", since)]
        return ce, me

    def add_events(self, customer_id, merchant_id, card, amount, ts, tx_id):
        ttl = int(time.time()) + TTL_EVENTS_S
        sk = f"{fmt.iso(ts)}#{tx_id}"
        with table.batch_writer() as b:
            b.put_item(Item={"pk": f"CEV#{customer_id}", "sk": sk, "amount": Decimal(str(amount)), "ttl": ttl})
            b.put_item(Item={"pk": f"MEV#{merchant_id}", "sk": sk, "card": card, "ttl": ttl})

    def learn(self, customer_id, merchant_id, device_id, account, city, ts):
        names = {"#m": "known_merchants"}
        vals = {":m": {merchant_id}}
        expr = ["#m :m"]
        if device_id:
            names["#d"], vals[":d"] = "known_devices", {device_id}
            expr.append("#d :d")
        if account:
            names["#a"], vals[":a"] = "known_accounts", {account}
            expr.append("#a :a")
        update = "ADD " + ", ".join(expr)
        if city and city != "En línea":
            update += " SET last_city = :c, last_ts = :t"
            vals[":c"], vals[":t"] = city, fmt.iso(ts)
        table.update_item(Key={"pk": f"CUST#{customer_id}", "sk": "PROFILE"}, UpdateExpression=update,
                          ExpressionAttributeNames=names, ExpressionAttributeValues=vals)


# ---------- transaction items ----------

def put_item(item: dict):
    ts = item["timestamp"]
    rec = {"pk": f"TX#{item['transaction_id']}", "sk": "TX", "body": dumps(item),
           "gsi1pk": "FEED", "gsi1sk": f"{ts}#{item['transaction_id']}", "ttl": int(time.time()) + TTL_TX_S}
    if item["case"]["status"] != "none":
        rec["gsi2pk"], rec["gsi2sk"] = f"CASE#{item['case']['status']}", f"{ts}#{item['transaction_id']}"
    table.put_item(Item=rec)


def get_item(tx_id: str) -> dict | None:
    it = table.get_item(Key={"pk": f"TX#{tx_id}", "sk": "TX"}).get("Item")
    if not it:
        return None
    item = json.loads(it["body"])
    if it.get("explanation"):
        item["_explanation"] = json.loads(it["explanation"])
    return item


def set_explanation(tx_id: str, expl: dict):
    table.update_item(Key={"pk": f"TX#{tx_id}", "sk": "TX"}, UpdateExpression="SET explanation = :e",
                      ExpressionAttributeValues={":e": dumps(expl)}, ConditionExpression="attribute_exists(pk)")


def query_index(index: str, pk_name: str, pk: str, limit: int, before: str | None = None) -> list:
    cond = Key(pk_name).eq(pk)
    if before:
        cond = cond & Key(pk_name.replace("pk", "sk")).lt(before)
    r = table.query(IndexName=index, KeyConditionExpression=cond, ScanIndexForward=False, Limit=limit)
    out = []
    for it in r["Items"]:
        item = json.loads(it["body"])
        if it.get("explanation"):
            item["explanation_status"] = json.loads(it["explanation"])["status"]
        out.append(item)
    return out


def count_index(index: str, pk_name: str, pk: str) -> int:
    n, kw = 0, {"IndexName": index, "KeyConditionExpression": Key(pk_name).eq(pk), "Select": "COUNT"}
    while True:
        r = table.query(**kw)
        n += r["Count"]
        if "LastEvaluatedKey" not in r:
            return n
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def public_item(item: dict) -> dict:
    item = dict(item)
    expl = item.pop("_explanation", None)
    if expl:
        item["explanation_status"] = expl["status"]
    return item


# ---------- day stats ----------

def day_key(ts) -> dict:
    return {"pk": f"STATS#{ts:%Y-%m-%d}", "sk": "DAY"}


def add_stats(ts, adds: dict):
    adds = {k: v for k, v in adds.items() if v}
    if not adds:
        return
    names = {f"#k{i}": k for i, k in enumerate(adds)}
    vals = {f":v{i}": Decimal(str(v)) for i, v in enumerate(adds.values())}
    table.update_item(Key=day_key(ts), UpdateExpression="ADD " + ", ".join(f"#k{i} :v{i}" for i in range(len(adds))),
                      ExpressionAttributeNames=names, ExpressionAttributeValues=vals)


def get_stats(ts) -> dict:
    return from_ddb(table.get_item(Key=day_key(ts)).get("Item") or {})


def record_decision_stats(item: dict):
    ts = fmt.parse(item["timestamp"])
    d = item["decision"]
    h = f"{ts.hour:02d}"
    adds = {"transactions": 1, f"tx_h{h}": 1,
            {"APPROVE": "approved", "REVIEW": "review", "BLOCK": "blocked"}[d["decision"]]: 1}
    if d["decision"] == "BLOCK":
        adds[f"blk_h{h}"] = 1
        adds["blocked_usd"] = item["transaction"]["amount_usd"]
    for r in d["rules_hit"]:
        adds[f"rule_{r['rule_id']}"] = 1
    add_stats(ts, adds)


# ---------- events ----------

def publish(detail_type: str, detail: dict):
    """Put one event on the demo bus (decision, explanation_ready, case_resolved, sim_status, config_changed)."""
    r = events.put_events(Entries=[{"Source": EVENT_SOURCE, "DetailType": detail_type, "Detail": dumps(detail),
                                    "EventBusName": BUS}])
    if r.get("FailedEntryCount"):
        log.warning("put_events failed: %s", r)


# ---------- configuration (AppConfig + DynamoDB pointer) ----------

_cache = {"doc": None, "at": 0.0}


def _appconfig_latest() -> dict:
    tok = appconfigdata.start_configuration_session(
        ApplicationIdentifier=APPCONFIG_APP, EnvironmentIdentifier=APPCONFIG_ENV,
        ConfigurationProfileIdentifier=APPCONFIG_PROFILE, RequiredMinimumPollIntervalInSeconds=15,
    )["InitialConfigurationToken"]
    r = appconfigdata.get_latest_configuration(ConfigurationToken=tok)
    data = r["Configuration"].read()
    return json.loads(data) if data else cfg.default_config()


def _mirror() -> dict | None:
    it = table.get_item(Key={"pk": "CONFIG", "sk": "CURRENT"}).get("Item")
    return {"version": int(it["version"]), "doc": json.loads(it["doc"])} if it else None


def current_config() -> dict:
    """Published configuration for the decision path.

    AppConfig is the source; it is cached for CONFIG_CACHE_S seconds. The DynamoDB pointer carries
    the latest published version so the very next decision after an admin change uses it even while
    the AppConfig deployment is still finishing (then the mirrored copy of that same version is used).
    """
    now = time.monotonic()
    mirror = _mirror()
    cached = _cache["doc"]
    want = mirror["version"] if mirror else None
    if cached and now - _cache["at"] < CONFIG_CACHE_S and (want is None or cached["version"] >= want):
        return cached
    try:
        doc = _appconfig_latest()
    except Exception:  # noqa: BLE001 - keep deciding with what we have
        log.exception("AppConfig read failed")
        doc = cached or (mirror["doc"] if mirror else cfg.default_config())
    if mirror and doc.get("version", 0) < mirror["version"]:
        doc = mirror["doc"]
    _cache.update(doc=doc, at=now)
    return doc


def admin_config() -> dict:
    """The configuration the admin edits: the DynamoDB mirror, initialized from AppConfig."""
    m = _mirror()
    if m:
        return m["doc"]
    doc = _appconfig_latest()
    try:
        table.put_item(Item={"pk": "CONFIG", "sk": "CURRENT", "version": doc["version"], "doc": dumps(doc)},
                       ConditionExpression="attribute_not_exists(pk)")
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return _mirror()["doc"]
    return doc


class ConfigConflict(Exception):
    pass


def _ascii(text: str) -> str:
    import unicodedata
    text = text.replace("«", '"').replace("»", '"')
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def publish_config(old: dict, new: dict, kind: str) -> dict:
    """Create an AppConfig hosted version, deploy it (zero bake), update the mirror, push config_changed."""
    hv = appconfig.create_hosted_configuration_version(
        ApplicationId=APPCONFIG_APP, ConfigurationProfileId=APPCONFIG_PROFILE,
        Content=dumps(new).encode(), ContentType="application/json",
        # Sent as an HTTP header: keep it ASCII or the request signature breaks.
        Description=_ascii(new["changelog"][0]["what"] if new.get("changelog") else kind)[:1024],
    )["VersionNumber"]
    _deploy(str(hv))
    try:
        table.put_item(Item={"pk": "CONFIG", "sk": "CURRENT", "version": new["version"], "doc": dumps(new),
                             "appconfig_version": hv},
                       ConditionExpression="attribute_not_exists(pk) OR version = :v",
                       ExpressionAttributeValues={":v": old["version"]})
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        raise ConfigConflict() from None
    _cache.update(doc=new, at=time.monotonic())
    payload = {"kind": kind, "policy_version": new["version"]}
    if kind == "rules":
        payload["rules"] = new["rules"]
    elif kind == "policy":
        payload["policy"] = cfg.policy_view(new)
    else:
        payload["modules"] = cfg.modules_view(new)
    publish("config_changed", payload)
    return new


def _deploy(version: str, wait_s: float = 20):
    """Start the deployment; if another one is in progress, wait for it (then stop it) and retry."""
    deadline = time.monotonic() + wait_s
    while True:
        try:
            dep = appconfig.start_deployment(
                ApplicationId=APPCONFIG_APP, EnvironmentId=APPCONFIG_ENV, DeploymentStrategyId=APPCONFIG_STRATEGY,
                ConfigurationProfileId=APPCONFIG_PROFILE, ConfigurationVersion=version,
            )
            break
        except appconfig.exceptions.ConflictException:
            if time.monotonic() > deadline:
                _stop_in_progress()
                deadline = time.monotonic() + 5
            time.sleep(0.5)
    # Wait briefly for completion; the DynamoDB pointer covers any remaining window.
    end = time.monotonic() + 6
    while time.monotonic() < end:
        st = appconfig.get_deployment(ApplicationId=APPCONFIG_APP, EnvironmentId=APPCONFIG_ENV,
                                      DeploymentNumber=dep["DeploymentNumber"])["State"]
        if st in ("COMPLETE", "ROLLED_BACK", "REVERTED"):
            return st
        time.sleep(0.4)
    return "DEPLOYING"


def _stop_in_progress():
    for d in appconfig.list_deployments(ApplicationId=APPCONFIG_APP, EnvironmentId=APPCONFIG_ENV, MaxResults=5)["Items"]:
        if d["State"] in ("DEPLOYING", "BAKING", "VALIDATING"):
            try:
                appconfig.stop_deployment(ApplicationId=APPCONFIG_APP, EnvironmentId=APPCONFIG_ENV,
                                          DeploymentNumber=d["DeploymentNumber"])
            except Exception:  # noqa: BLE001
                log.exception("stop_deployment failed")


# ---------- simulator state ----------

SIM_KEY = {"pk": "SIM", "sk": "STATE"}


def sim_state() -> dict:
    return from_ddb(table.get_item(Key=SIM_KEY, ConsistentRead=True).get("Item") or {})


def sim_view(st: dict) -> dict:
    running = bool(st.get("running"))
    return {"running": running, "auto_fraud": bool(st.get("auto_fraud", False)),
            "rate_per_min": int(st.get("rate_per_min", 40)),
            "stops_at": st.get("stops_at") if running else None,
            "started_at": st.get("started_at") if running else None,
            "generated": int(st.get("generated", 0))}


def remember_pattern_customers(ids: list, hotel: bool):
    """Keep the last 40 injected customers (patterns avoid them) and rotate the hotel."""
    st = sim_state()
    recent = (list(ids) + list(st.get("recent_customers", [])))[:40]
    upd = "SET recent_customers = :r" + (" ADD hotel_variant :one" if hotel else "")
    vals = {":r": recent}
    if hotel:
        vals[":one"] = 1
    table.update_item(Key=SIM_KEY, UpdateExpression=upd, ExpressionAttributeValues=vals)


def minutes_from_now(m: float) -> str:
    return fmt.iso(fmt.now() + timedelta(minutes=m))
