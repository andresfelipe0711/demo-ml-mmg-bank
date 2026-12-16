"""Handler tests with AWS calls stubbed (no network)."""

import json
import os

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

import pytest  # noqa: E402

import admin_handler  # noqa: E402
import case_handler  # noqa: E402
import common  # noqa: E402


def ev(method, path, body=None, q=None):
    return {"requestContext": {"http": {"method": method}}, "rawPath": path, "queryStringParameters": q,
            "body": json.dumps(body) if body is not None else None}


def out(r):
    return r["statusCode"], json.loads(r["body"]) if r["body"] else None


def test_health_and_unknown_routes():
    s, b = out(admin_handler.handler(ev("GET", "/v1/health"), None))
    assert s == 200 and b["ok"] is True
    assert out(admin_handler.handler(ev("GET", "/v1/nope"), None))[0] == 404
    assert out(admin_handler.handler(ev("PATCH", "/v1/rules"), None))[0] == 405


def test_bad_json_is_400():
    r = admin_handler.handler({**ev("POST", "/v1/sim/inject"), "body": "{nope"}, None)
    s, b = out(r)
    assert s == 400 and b["error"]["code"] == "bad_request"


def test_inject_rejects_unknown_pattern():
    s, b = out(admin_handler.handler(ev("POST", "/v1/sim/inject", {"pattern": "x"}), None))
    assert s == 400 and "monto_fuera_de_rango" in b["error"]["message"]


@pytest.mark.parametrize("body", [{"minutes": 0}, {"minutes": 61}, {"rate_per_min": 61}, {"minutes": "x"}])
def test_sim_start_validation(body):
    assert out(admin_handler.handler(ev("POST", "/v1/sim/start", body), None))[0] == 400


def test_resolution_requires_reason_for_manual_approval():
    s, b = out(admin_handler.handler(ev("POST", "/v1/cases/tx_1/resolution", {"resolution": "APPROVED_MANUALLY"}), None))
    assert s == 400 and "motivo" in b["error"]["message"]
    assert out(admin_handler.handler(ev("POST", "/v1/cases/tx_1/resolution", {"resolution": "MAYBE"}), None))[0] == 400


def test_conflicting_config_publish_is_409(monkeypatch):
    from quantia_core import config as cfg
    monkeypatch.setattr(common, "admin_config", cfg.default_config)

    def boom(*_a, **_k):
        raise common.ConfigConflict()
    monkeypatch.setattr(common, "publish_config", boom)
    monkeypatch.setattr(admin_handler.time, "sleep", lambda _s: None)
    s, b = out(admin_handler.handler(ev("PUT", "/v1/policy", {"sensitivity": "strict"}), None))
    assert s == 409 and b["error"]["code"] == "conflict"


def test_appconfig_description_is_ascii():
    assert common._ascii("creó «Monto muy alto» (activa)") == 'creo "Monto muy alto" (activa)'


def test_converse_text_skips_reasoning_blocks():
    resp = {"output": {"message": {"content": [{"reasoningContent": {}}, {"text": '{"texto": "a",'}, {"text": ' "siguiente_paso": "b"}'}]}}}
    assert case_handler._parse(case_handler._text_of(resp)) == {"text": "a", "next_step": "b"}
