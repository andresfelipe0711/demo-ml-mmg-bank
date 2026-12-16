"""Profile and 10-minute counter storage interface, plus an in-memory version for tests.

The AWS version (DynamoDB) lives in `backend/lambdas/` and implements the same methods.
Profiles only hold what was learned on top of the catalog (merchants, devices and
destination accounts seen in approved transactions, and the last approved location).
"""

from datetime import datetime
from typing import Protocol


class Store(Protocol):
    def customer_state(self, customer_id: str) -> dict | None:
        """{known_merchants:set, known_devices:set, known_accounts:set, last_city, last_ts} or None."""

    def recent_events(self, customer_id: str, merchant_id: str, since: datetime) -> tuple[list, list]:
        """(customer events [{ts, amount}], merchant events [{ts, card}]) at or after `since`."""

    def add_events(self, customer_id: str, merchant_id: str, card: str, amount: float, ts: datetime, tx_id: str) -> None:
        """Record one attempt in both counters (every decision counts, blocked or not)."""

    def learn(self, customer_id: str, merchant_id: str, device_id: str | None, account: str | None,
              city: str, ts: datetime) -> None:
        """Update the customer profile after an approved transaction."""


class InMemoryStore:
    def __init__(self):
        self.profiles: dict[str, dict] = {}
        self.cust_events: dict[str, list] = {}
        self.merch_events: dict[str, list] = {}

    def customer_state(self, customer_id):
        return self.profiles.get(customer_id)

    def recent_events(self, customer_id, merchant_id, since):
        ce = [e for e in self.cust_events.get(customer_id, []) if e["ts"] >= since]
        me = [e for e in self.merch_events.get(merchant_id, []) if e["ts"] >= since]
        return ce, me

    def add_events(self, customer_id, merchant_id, card, amount, ts, tx_id):
        self.cust_events.setdefault(customer_id, []).append({"ts": ts, "amount": amount, "tx_id": tx_id})
        self.merch_events.setdefault(merchant_id, []).append({"ts": ts, "card": card, "tx_id": tx_id})

    def learn(self, customer_id, merchant_id, device_id, account, city, ts):
        p = self.profiles.setdefault(customer_id, {"known_merchants": set(), "known_devices": set(),
                                                   "known_accounts": set(), "last_city": None, "last_ts": None})
        p["known_merchants"].add(merchant_id)
        if device_id:
            p["known_devices"].add(device_id)
        if account:
            p["known_accounts"].add(account)
        if city and city != "En línea":
            p["last_city"], p["last_ts"] = city, ts
