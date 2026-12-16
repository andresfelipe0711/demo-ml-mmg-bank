"""WebSocket connect/disconnect/default, and the broadcaster fed by an EventBridge rule."""

import os
import time

import boto3
from boto3.dynamodb.conditions import Key

import common

WS_ENDPOINT = os.environ.get("WS_ENDPOINT", "")
TYPES = {"decision", "explanation_ready", "case_resolved", "sim_status", "config_changed"}
_mgmt = None


def connection(event, _ctx):
    rc = event["requestContext"]
    route, cid = rc["routeKey"], rc["connectionId"]
    if route == "$connect":
        common.table.put_item(Item={"pk": "WS", "sk": cid, "ttl": int(time.time()) + 3 * 3600})
    elif route == "$disconnect":
        common.table.delete_item(Key={"pk": "WS", "sk": cid})
    return {"statusCode": 200}


def broadcast(event, _ctx):
    """EventBridge event -> {"type": detail-type, "data": detail} to every open connection."""
    global _mgmt
    kind = event.get("detail-type")
    if kind not in TYPES:
        return {"sent": 0}
    _mgmt = _mgmt or boto3.client("apigatewaymanagementapi", endpoint_url=WS_ENDPOINT)
    msg = common.dumps({"type": kind, "data": event["detail"]}).encode()
    conns = common.table.query(KeyConditionExpression=Key("pk").eq("WS"))["Items"]
    sent = 0
    for c in conns:
        try:
            _mgmt.post_to_connection(ConnectionId=c["sk"], Data=msg)
            sent += 1
        except _mgmt.exceptions.GoneException:
            common.table.delete_item(Key={"pk": "WS", "sk": c["sk"]})
        except Exception:  # noqa: BLE001
            common.log.exception("post_to_connection failed")
    return {"sent": sent}
