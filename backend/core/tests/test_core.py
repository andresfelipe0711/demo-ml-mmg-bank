import random
from collections import Counter
from datetime import timedelta

import pytest

from quantia_core import catalog, config, engine, explain, fmt, generator, kpis, model, policy, sample, store

T0 = fmt.parse("2026-12-16T10:00:00-05:00")


@pytest.fixture
def world():
    """A store warmed with 10 minutes of normal traffic at ~40 tx/min."""
    doc = config.default_config()
    st = store.InMemoryStore()
    g = generator.Generator(random.Random(7))
    t = T0
    for _ in range(400):
        raw = g.normal()
        raw["timestamp"] = fmt.iso(t)
        engine.process(raw, doc, st, t, "stream")
        t += timedelta(seconds=1.5)
    return doc, st, g, t


def run_pattern(world, name, variant=0, doc=None, avoid=()):
    d0, st, g, t = world
    doc = doc or d0
    items = []
    for i, raw in enumerate(g.pattern(name, variant, avoid)):
        ts = t + timedelta(seconds=generator.PATTERN_GAP_S * i)
        raw["timestamp"] = fmt.iso(ts)
        items.append(engine.process(raw, doc, st, ts, "inject", name))
    return items


def decisions(items):
    return [i["decision"]["decision"] for i in items]


# ---------- patterns get their intended decision ----------

def test_amount_out_of_range_blocked(world):
    (it,) = run_pattern(world, "monto_fuera_de_rango")
    assert it["decision"]["decision"] == "BLOCK"
    assert it["features"]["amt_merch"] > 50
    top = max(it["decision"]["model"]["contributions"], key=lambda c: c["contribution"])
    assert top["feature"] == "amt_merch"


@pytest.mark.parametrize("variant", [0, 1, 2])
def test_unknown_hotel_blocked_from_third_card(world, variant):
    items = run_pattern(world, "hotel_varias_tarjetas", variant)
    d = decisions(items)
    assert d[0] in ("APPROVE", "REVIEW") and d[1] in ("APPROVE", "REVIEW")
    assert d[2] == "BLOCK" and d[3] == "BLOCK"
    assert [i["features"]["cards10"] for i in items] == [1, 2, 3, 4]
    assert any(r["rule_id"] == 1 and r["applied"] for r in items[2]["decision"]["rules_hit"])


def test_apple_several_cards_is_approved(world):
    items = run_pattern(world, "apple_varias_tarjetas")
    assert decisions(items) == ["APPROVE"] * 4
    assert all(i["features"]["trusted_merchant"] for i in items)
    # Apple's several-cards signal never adds risk.
    for i in items:
        c = next(x for x in i["decision"]["model"]["contributions"] if x["feature"] == "cards_ratio")
        assert c["contribution"] == 0


def test_card_testing_blocked_by_fourth_charge(world):
    items = run_pattern(world, "prueba_de_tarjeta")
    d = decisions(items)
    assert d[3] == "BLOCK" and d[4] == "BLOCK"
    assert [i["features"]["small10"] for i in items] == [1, 2, 3, 4, 5]


def test_impossible_travel_blocked(world):
    local, far = run_pattern(world, "viaje_imposible")
    assert local["decision"]["decision"] == "APPROVE"
    assert far["decision"]["decision"] == "BLOCK"
    assert far["features"]["dist_km"] > 500
    assert far["profile"]["previous_city"] == "Ciudad de Panamá"


def test_large_transfer_to_new_account(world):
    (it,) = run_pattern(world, "transferencia_cuenta_nueva")
    assert it["decision"]["decision"] in ("BLOCK", "REVIEW")
    assert it["features"]["dest_new"] is True
    # The seed rule for this pattern is in TEST: logged, never applied.
    hit = next(r for r in it["decision"]["rules_hit"] if r["rule_id"] == 5)
    assert hit["state"] == "TEST" and hit["applied"] is False


def test_normal_stream_mostly_approved(world):
    doc, st, g, t = world
    c = Counter()
    for _ in range(600):
        raw = g.normal()
        raw["timestamp"] = fmt.iso(t)
        c[engine.process(raw, doc, st, t, "stream")["decision"]["decision"]] += 1
        t += timedelta(seconds=1.5)
    assert c["APPROVE"] / 600 > 0.97


# ---------- policy: strictest wins, TEST logs, ALERT never decides, ml off ----------

def base_features(**kw):
    f = {"amount_usd": 20.0, "amt_merch": 0.3, "amt_ratio": 0.2, "cards10": 1, "cards_ratio": 0.1, "vel10": 1,
         "small10": 0, "dist_km": 0.0, "merch_new": False, "dev_new": False, "dest_new": False,
         "trusted_merchant": False, "channel": "Visa"}
    f.update(kw)
    return f


def doc_with(rules, **kw):
    d = config.default_config()
    d["rules"] = rules
    d.update(kw)
    return d


def rule(i, conds, action, state):
    return {"id": i, "name": f"r{i}", "conditions": conds, "action": action, "state": state}


def test_strictest_wins_rule_over_model():
    d = doc_with([rule(9, [{"field": "amount_usd", "op": ">", "value": 10}], "BLOCK", "ACTIVE")])
    out = policy.decide(base_features(), d)
    assert out["model"]["proposal"] == "APPROVE"
    assert out["decision"] == "BLOCK" and out["decided_by"] == "rule"


def test_model_and_rule_both():
    d = doc_with([rule(9, [{"field": "amt_merch", "op": ">", "value": 5}], "BLOCK", "ACTIVE")])
    out = policy.decide(base_features(amt_merch=80, amt_ratio=20, amount_usd=4900), d)
    assert out["decision"] == "BLOCK" and out["decided_by"] == "both"


def test_test_rules_only_log_and_alert_never_decides():
    d = doc_with([rule(1, [{"field": "amount_usd", "op": ">", "value": 10}], "BLOCK", "TEST"),
                  rule(2, [{"field": "amount_usd", "op": ">", "value": 10}], "ALERT", "ACTIVE"),
                  rule(3, [{"field": "amount_usd", "op": ">", "value": 10}], "BLOCK", "OFF")])
    out = policy.decide(base_features(), d)
    assert out["decision"] == "APPROVE" and out["decided_by"] is None
    assert {r["rule_id"]: r["applied"] for r in out["rules_hit"]} == {1: False, 2: False}


def test_sensitivity_thresholds():
    f = base_features(amt_merch=3, amt_ratio=3, merch_new=True)  # moderate risk
    p = model.score(f)["fraud_probability"]
    assert 0.30 <= p < 0.70
    got = {s: policy.decide(f, doc_with([], sensitivity=s))["decision"] for s in config.THRESHOLDS}
    assert got["strict"] != "APPROVE"
    assert config.THRESHOLDS == {"conservative": {"block": 0.85, "review": 0.60},
                                 "balanced": {"block": 0.70, "review": 0.45},
                                 "strict": {"block": 0.55, "review": 0.30}}


def test_ml_off_rules_decide_alone():
    d = doc_with([], modules={**config.default_config()["modules"], "ml": False})
    out = policy.decide(base_features(amt_merch=80, amt_ratio=20, amount_usd=4900), d)
    assert out["model"] is None and out["decision"] == "APPROVE"


def test_trusted_merchant_list_applies(world):
    doc, *_ = world
    d2 = config.update_policy(doc, {"trusted_merchants": ["Amazon"]})
    items = run_pattern(world, "apple_varias_tarjetas", doc=d2)
    assert not any(i["features"]["trusted_merchant"] for i in items)


# ---------- config mutations ----------

def test_rule_crud_and_changelog():
    d = config.default_config()
    d2, r = config.create_rule(d, {"name": "Monto muy alto", "conditions": [{"field": "amt_merch", "op": ">", "value": "5"}],
                                   "action": "REVIEW", "state": "ACTIVE"})
    assert r["id"] == 6 and r["conditions"][0]["value"] == 5 and d2["version"] == d["version"] + 1
    assert d2["changelog"][0]["what"] == "creó «Monto muy alto» (activa)"
    d3, r = config.update_rule(d2, 6, {"state": "OFF"})
    assert r["state"] == "OFF" and "apagada" in d3["changelog"][0]["what"]
    d4 = config.delete_rule(d3, 6)
    assert all(x["id"] != 6 for x in d4["rules"])
    with pytest.raises(ValueError):
        config.create_rule(d, {"conditions": [{"field": "nope", "op": ">", "value": 1}]})
    with pytest.raises(ValueError):
        config.create_rule(d, {"conditions": [{"field": "dev_new", "op": ">", "value": True}]})
    with pytest.raises(KeyError):
        config.update_rule(d, 99, {"state": "OFF"})


def test_new_rule_applies_to_next_transaction(world):
    doc, st, g, t = world
    d2, _ = config.create_rule(doc, {"name": "Farmacia alta", "conditions": [{"field": "amount_usd", "op": ">", "value": 30}],
                                     "action": "REVIEW", "state": "ACTIVE"})
    raw = g.pattern("apple_varias_tarjetas")[0]
    raw["amount_usd"] = 31
    raw["timestamp"] = fmt.iso(t)
    it = engine.process(raw, d2, st, t)
    assert it["decision"]["decision"] == "REVIEW" and it["decision"]["policy_version"] == d2["version"]


def test_modules_and_policy_validation():
    d = config.default_config()
    d2 = config.update_modules(d, {"ml": False})
    assert config.modules_view(d2)["ml"] is False and config.modules_view(d2)["base"] is True
    with pytest.raises(ValueError):
        config.update_policy(d, {"sensitivity": "loose"})
    assert config.policy_view(config.update_policy(d, {"sensitivity": "strict"}))["sensitivity"] == "strict"


# ---------- sample, suggestion, KPIs ----------

def test_rule_test_and_kpis_30d():
    d = config.default_config()
    res = sample.rule_test([{"field": "amt_merch", "op": ">", "value": 5}], d)
    assert res["matched"] == res["fraud"] + res["legit"] and res["fraud"] > 0
    k = sample.kpis_30d(d)
    assert k["intercepted_pct"] >= 60 and k["legit_affected"] < 0.02 * k["legit_total"]
    strict = sample.kpis_30d(config.update_policy(d, {"sensitivity": "strict"}))
    assert strict["intercepted"] >= k["intercepted"]


def test_suggestion_goes_away_once_created():
    d = config.default_config()
    s = sample.suggestion(d)
    assert s["name"] == "Comercio y dispositivo nuevos con monto alto" and s["test_30d"]["fraud"] > s["test_30d"]["legit"]
    d2, _ = config.create_rule(d, {**s, "origin": "suggested", "state": "TEST"})
    s2 = sample.suggestion(d2)
    assert s2 is None or s2["name"] != s["name"]
    assert sample.kpis_30d(config.create_rule(d, {**s, "state": "ACTIVE"})[0])["intercepted"] > sample.kpis_30d(d)["intercepted"]


def test_kpis_today_shape():
    k = kpis.today({"transactions": 3, "blocked": 1, "blocked_usd": 500, "tx_h10": 3, "blk_h10": 1}, 90, 1, T0)
    assert k["by_hour"] == [{"hour": 10, "transactions": 3, "blocked": 1}]
    assert k["fraud_avoided_usd"] == 500 and k["background"]["by_hour"][-1]["hour"] == 10
    assert kpis.background(T0) == kpis.background(T0)


# ---------- item and explanation ----------

def test_item_shape_and_explanation_template(world):
    (it,) = run_pattern(world, "monto_fuera_de_rango")
    assert set(it) >= {"transaction_id", "timestamp", "synthetic", "source", "injected_pattern", "transaction",
                       "decision", "features", "profile", "comparison", "case", "explanation_status"}
    assert it["case"]["status"] == "open" and it["explanation_status"] == "pending"
    assert [c["feature"] for c in it["decision"]["model"]["contributions"]] == [f[0] for f in model.FEATURES]
    assert it["comparison"][0]["high"] is True
    ex = explain.template(it)
    assert "Farmacia La Salud normalmente recibe pagos de hasta USD 60 " in ex["text"]
    assert ex["next_step"] and explain.numbers_supported(ex["text"], it)
    assert not explain.numbers_supported("Fue por USD 9,999 en 3 cuotas.", it)
    assert "Farmacia La Salud" in explain.prompt(it)
    shown = explain.payload(it)["referencias"]["veces_el_normal_del_comercio"]
    assert shown == round(it["features"]["amt_merch"])


def test_approved_item_is_ready_and_has_no_case(world):
    doc, st, g, t = world
    raw = g.normal()
    raw["timestamp"] = fmt.iso(t)
    it = engine.process(raw, doc, st, t)
    if it["decision"]["decision"] == "APPROVE":
        assert it["case"]["status"] == "none" and it["explanation_status"] == "ready"
        assert explain.template(it)["next_step"] is None


def test_approval_with_an_unusual_signal_is_not_its_reason(world):
    """Apple charges are approved; a signal like a new merchant must not read as the reason for approving."""
    items = run_pattern(world, "apple_varias_tarjetas")
    for it in items:
        assert it["decision"]["decision"] == "APPROVE"
        it["features"]["merch_new"] = True
        for c in it["decision"]["model"]["contributions"]:
            if c["feature"] == "merch_new":
                c["contribution"] = 0.8
        text = explain.template(it)["text"]
        assert text.startswith("Esta transacción se aprobó porque el riesgo total quedó bajo")
        assert "Lo único distinto a lo habitual es que el cliente nunca había comprado" in text


def test_model_sees_only_numbers_the_report_shows(world):
    for it in run_pattern(world, "hotel_varias_tarjetas"):
        it["features"]["dist_km"] = 296.6
        it["profile"]["previous_minutes_ago"] = 25
        refs = explain.payload(it)["referencias"]
        assert "km_desde_la_transaccion_anterior" not in refs and "minutos_desde_la_transaccion_anterior" not in refs
        assert not explain.numbers_supported("La anterior fue a unos 297 km.", it)
        assert not explain.numbers_supported("Lo normal es un promedio de 0.4 tarjetas.", it)
        assert all("aporte" not in d for d in explain.payload(it)["datos_que_mas_pesaron"])
    far = next(i for i in run_pattern(world, "viaje_imposible") if i["features"]["dist_km"] > 300)
    km = round(far["features"]["dist_km"])
    assert explain.payload(far)["referencias"]["km_desde_la_transaccion_anterior"] == km
    assert explain.numbers_supported(f"La tarjeta se usó a {km} km.", far)


def test_ai_explanation_off_marks_disabled(world):
    doc, *_ = world
    d2 = config.update_modules(doc, {"ai_explanation": False})
    (it,) = run_pattern(world, "monto_fuera_de_rango", doc=d2)
    assert it["explanation_status"] == "disabled"


def test_validation_errors_are_spanish():
    with pytest.raises(ValueError, match="amount_usd"):
        engine.normalize({"channel": "Visa"}, T0)
    with pytest.raises(ValueError, match="channel"):
        engine.normalize({"amount_usd": 5, "channel": "Amex"}, T0)


def test_unknown_customer_and_merchant_accepted():
    doc, st = config.default_config(), store.InMemoryStore()
    it = engine.process({"amount_usd": 50, "channel": "Visa", "customer": {"id": "c_x"}, "merchant": {"id": "m_y", "name": "Nuevo"}},
                        doc, st, T0)
    assert it["features"]["merch_new"] is True and it["decision"]["decision"] in ("APPROVE", "REVIEW", "BLOCK")


def test_patterns_avoid_recent_customers(world):
    used = set()
    for p in generator.PATTERNS:
        items = run_pattern(world, p, avoid=used)
        ids = {i["transaction"]["customer"]["id"] for i in items}
        assert not ids & used
        used |= ids
        if p == "apple_varias_tarjetas":
            assert decisions(items) == ["APPROVE"] * 4


# ---------- card payments from the console (fixed cardholder) ----------

def card_payment(doc, st, amount, merchant="Supermercado Central", city="Ciudad de Panamá", new_device=False, at=T0):
    h = catalog.load()["cardholder"]
    return engine.process(
        {"channel": "Visa", "amount_usd": amount, "city": city, "device_id": "dev_nuevo" if new_device else h["device_id"],
         "customer": {"id": h["id"]}, "merchant": {"name": merchant}}, doc, st, at)


def applied_rules(item):
    return [r["rule_id"] for r in item["decision"]["rules_hit"] if r["applied"]]


def test_cardholder_is_not_in_the_synthetic_population():
    cat = catalog.load()
    assert catalog.customer(cat["cardholder"]["id"])["name"] == "Andrés Cruz"
    assert len(cat["customers"]) == 600 and cat["cardholder"] not in cat["customers"]


def test_cardholder_first_payment_scenarios():
    doc = config.default_config()
    pay = lambda *a, **k: card_payment(doc, store.InMemoryStore(), *a, **k)  # noqa: E731
    ok = pay(35)
    assert ok["decision"]["decision"] == "APPROVE" and ok["source"] == "api"
    assert not (ok["features"]["merch_new"] or ok["features"]["dev_new"] or ok["features"]["dist_km"])
    far = pay(35, city="Bogotá")
    assert far["decision"]["decision"] == "BLOCK" and applied_rules(far) == [2] and far["case"]["status"] == "open"
    dev = pay(450, "Electrónica Andina", new_device=True)
    assert dev["decision"]["decision"] == "REVIEW" and applied_rules(dev) == [4]
    assert pay(450, "Electrónica Andina")["decision"]["decision"] == "APPROVE"


def test_cardholder_card_testing_blocked_on_fourth_small_charge():
    doc, st = config.default_config(), store.InMemoryStore()
    items = [card_payment(doc, st, 1.5, at=T0 + timedelta(seconds=20 * i)) for i in range(4)]
    assert decisions(items) == ["APPROVE"] * 3 + ["BLOCK"] and applied_rules(items[3]) == [3]


def test_new_active_rule_flags_next_card_payment():
    doc, st = config.default_config(), store.InMemoryStore()
    assert card_payment(doc, st, 35)["decision"]["decision"] == "APPROVE"
    doc, rule = config.create_rule(doc, {"name": "Más de 10", "action": "REVIEW", "state": "ACTIVE",
                                         "conditions": [{"field": "amount_usd", "op": ">", "value": 10}]})
    it = card_payment(doc, st, 35, at=T0 + timedelta(minutes=1))
    assert it["decision"]["decision"] == "REVIEW" and it["decision"]["decided_by"] == "rule" and applied_rules(it) == [rule["id"]]
