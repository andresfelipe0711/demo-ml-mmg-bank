"""Case flow steps (Step Functions) for REVIEW/BLOCK decisions.

explain:  build the prompt only from the decision payload, call the language model, check that the
          text quotes only numbers from the payload, store it and push explanation_ready.
fallback: deterministic Spanish template from the same data, with a status line saying why.
"""

import json
import os
import re

import boto3
from botocore.config import Config

import common
from quantia_core import explain, fmt

MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "us.anthropic.claude-haiku-5-5")
bedrock = boto3.client("bedrock-runtime", config=Config(retries={"max_attempts": 2}, read_timeout=25))

FALLBACK_LINES = {
    "denied": "Explicación generada con plantilla: el servicio de IA no está disponible en esta cuenta.",
    "unsupported": "Explicación generada con plantilla: el texto de la IA citaba datos que no están en la transacción.",
    "error": "Explicación generada con plantilla: el servicio de IA no respondió.",
}


def _item(event) -> dict:
    return event.get("detail") or event["item"]


def _store_and_push(tx_id, expl):
    common.set_explanation(tx_id, expl)
    common.publish("explanation_ready", expl)
    return expl


def _base(item):
    return {"transaction_id": item["transaction_id"], "status": "ready", "generated_at": fmt.iso(fmt.now())}


def _parse(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0) if m else text)
    return {"text": str(data["texto"]).strip(), "next_step": str(data.get("siguiente_paso") or "").strip() or None}


def _text_of(resp) -> str:
    """Concatenate the text blocks of a Converse response (skips any reasoning blocks)."""
    return "".join(c["text"] for c in resp["output"]["message"]["content"] if "text" in c)


def explain_step(event, _ctx):
    item = _item(event)
    try:
        r = bedrock.converse(
            modelId=MODEL_ID,
            system=[{"text": explain.SYSTEM}],
            messages=[{"role": "user", "content": [{"text": explain.prompt(item)}]}],
            inferenceConfig={"maxTokens": 800},
            # Short, grounded rewrite of given data: no up-front thinking, low effort (fast and cheap).
            additionalModelRequestFields={"thinking": {"type": "disabled"}, "output_config": {"effort": "low"}},
        )
        out = _parse(_text_of(r))
    except bedrock.exceptions.AccessDeniedException:
        return fallback_step({"item": item, "reason": "denied"}, None)
    except Exception:  # noqa: BLE001 - any model/parse failure falls back to the template
        common.log.exception("model call failed")
        return fallback_step({"item": item, "reason": "error"}, None)
    if not explain.numbers_supported(out["text"] + " " + (out["next_step"] or ""), item):
        common.log.warning("unsupported numbers in model text: %s", out["text"])
        return fallback_step({"item": item, "reason": "unsupported"}, None)
    expl = {**_base(item), **out, "source": "ia", "status_line": None, "model_id": MODEL_ID}
    return _store_and_push(item["transaction_id"], expl)


def fallback_step(event, _ctx):
    item = _item(event)
    reason = event.get("reason") or "error"
    t = explain.template(item)
    expl = {**_base(item), "text": t["text"], "next_step": t["next_step"], "source": "plantilla",
            "status_line": FALLBACK_LINES.get(reason, FALLBACK_LINES["error"]), "model_id": None}
    return _store_and_push(item["transaction_id"], expl)
