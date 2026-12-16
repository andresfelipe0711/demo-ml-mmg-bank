"""Decision policy: the model and each active rule propose; the strictest proposal wins."""

from . import config as cfg
from . import model

RANK = {"APPROVE": 0, "REVIEW": 1, "BLOCK": 2}


def decide(features: dict, doc: dict) -> dict:
    """Return the decision object (without transaction_id/latency) for derived features."""
    thresholds = cfg.THRESHOLDS[doc["sensitivity"]]
    ml_on = doc["modules"]["ml"]
    m = None
    model_proposal = "APPROVE"
    if ml_on:
        m = model.score(features)
        p = m["fraud_probability"]
        model_proposal = "BLOCK" if p >= thresholds["block"] else "REVIEW" if p >= thresholds["review"] else "APPROVE"
        m["proposal"] = model_proposal

    rules_hit = []
    rule_proposal = "APPROVE"
    for r in doc["rules"]:
        if r["state"] == "OFF" or not cfg.matches(r["conditions"], features):
            continue
        applied = r["state"] == "ACTIVE" and r["action"] in ("BLOCK", "REVIEW")
        rules_hit.append({"rule_id": r["id"], "name": r["name"], "state": r["state"], "action": r["action"], "applied": applied})
        if applied and RANK[r["action"]] > RANK[rule_proposal]:
            rule_proposal = r["action"]

    decision = rule_proposal if RANK[rule_proposal] > RANK[model_proposal] else model_proposal
    if decision == "APPROVE":
        decided_by = None
    elif model_proposal == decision and rule_proposal == decision:
        decided_by = "both"
    elif model_proposal == decision:
        decided_by = "model"
    else:
        decided_by = "rule"
    # Rules first by strictness of what they did, then by id, so the report reads well.
    rules_hit.sort(key=lambda h: (not h["applied"], -RANK.get(h["action"], 0), h["rule_id"]))
    return {
        "decision": decision,
        "decided_by": decided_by,
        "policy_version": doc["version"],
        "sensitivity": doc["sensitivity"],
        "thresholds": thresholds,
        "model": m,
        "rules_hit": rules_hit,
        "trusted_merchant": features["trusted_merchant"],
    }
