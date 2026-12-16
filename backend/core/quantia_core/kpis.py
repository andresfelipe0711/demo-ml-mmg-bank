"""Today's KPIs: live counters plus a deterministic synthetic background for the earlier hours."""

import random

# Typical transactions per hour across a day (same curve as the console prototype).
CURVE = [12, 8, 5, 4, 4, 9, 22, 44, 70, 86, 94, 110, 128, 116, 96, 88, 92, 104, 120, 112, 88, 62, 40, 22]


def background(now) -> dict:
    """Synthetic volume for today up to `now` (Panama time). Same numbers all day for a given date."""
    r = random.Random(now.strftime("%Y%m%d"))
    noise = [0.85 + r.random() * 0.3 for _ in CURVE]
    h = now.hour
    by_hour = []
    for i in range(h + 1):
        v = CURVE[i] * noise[i] * (now.minute / 60 if i == h else 1)
        by_hour.append({"hour": i, "transactions": round(v), "blocked": 1 if i in (h - 5, h - 2) else 0})
    blocked = sum(x["blocked"] for x in by_hour)
    return {
        "transactions": sum(x["transactions"] for x in by_hour),
        "blocked": blocked,
        "fraud_avoided_usd": round(1960.0 * blocked / 2, 2),
        "by_hour": by_hour,
    }


def today(stats: dict, intercepted_pct: int, open_cases: int, now) -> dict:
    """Shape live day counters (see the DynamoDB stats item) into the contract response."""
    g = lambda k: int(stats.get(k, 0) or 0)  # noqa: E731
    by_hour = [{"hour": h, "transactions": g(f"tx_h{h:02d}"), "blocked": g(f"blk_h{h:02d}")}
               for h in range(24) if g(f"tx_h{h:02d}")]
    return {
        "window": "today",
        "transactions": g("transactions"),
        "approved": g("approved"),
        "blocked": g("blocked"),
        "in_review": g("review"),
        "open_cases": open_cases,
        "fraud_avoided_usd": round(float(stats.get("blocked_usd", 0) or 0) - float(stats.get("released_usd", 0) or 0)
                                   + float(stats.get("confirmed_approved_usd", 0) or 0), 2),
        "legit_affected": g("legit_affected"),
        "intercepted_pct": intercepted_pct,
        "by_hour": by_hour,
        "background": background(now),
    }
