"""Thin REST client for Creem (customers, customer-credit ledger, checkouts).

Paths and field names come from Creem's official TypeScript SDK (npm `creem` 2.3.0); the
customer-credits API is not in Creem's public REST reference yet.

The key decides the environment: `creem_test_…` -> test-api.creem.io, anything else -> live.
Credit amounts are integer strings (Creem keeps full precision); this client takes ints.
"""
from __future__ import annotations

import os
import time
from typing import Any

import httpx


class CreemError(Exception):
    def __init__(self, status: int, body: Any):
        self.status, self.body = status, body
        self.code = body.get("code") if isinstance(body, dict) else None
        super().__init__(f"Creem {status}: {body}")


def is_test_key(key: str) -> bool:
    return key.startswith("creem_test_")


class Creem:
    def __init__(self, api_key: str | None = None, timeout_s: float = 20,
                 transport: httpx.BaseTransport | None = None):
        self.api_key = api_key or os.environ["CREEM_API_KEY"]
        self.test_mode = is_test_key(self.api_key)
        base = "https://test-api.creem.io" if self.test_mode else "https://api.creem.io"
        self.http = httpx.Client(base_url=os.getenv("CREEM_BASE_URL", base), timeout=timeout_s,
                                 headers={"x-api-key": self.api_key}, transport=transport)

    def _req(self, method: str, path: str, body: dict | None = None,
             params: dict | None = None, retries: int = 3) -> dict:
        delay = 1.0
        for attempt in range(retries + 1):
            try:
                r = self.http.request(method, path, json=body, params=params)
            except httpx.TransportError:
                if attempt == retries:
                    raise
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code < 400:
                return r.json() if r.content else {}
            try:
                err = r.json()
            except ValueError:
                err = r.text
            if r.status_code < 500 and r.status_code != 429 or attempt == retries:
                raise CreemError(r.status_code, err)
            time.sleep(float(r.headers.get("Retry-After", delay)))
            delay *= 2
        raise RuntimeError("unreachable")

    # -------------------------------------------------------------- customers
    def create_customer(self, email: str, name: str | None = None, external_id: str | None = None,
                        metadata: dict | None = None) -> dict:
        body: dict[str, Any] = {"email": email}
        if name:
            body["name"] = name
        if external_id:
            body["external_id"] = external_id
        if metadata:
            body["metadata"] = metadata
        if self.test_mode:
            body["suppress_test_mode_emails"] = True
        return self._req("POST", "/v1/customers", body)

    def get_customer(self, customer_id: str | None = None, email: str | None = None) -> dict:
        params = {"customer_id": customer_id} if customer_id else {"email": email}
        return self._req("GET", "/v1/customers", params=params)

    # ------------------------------------------------------- credit accounts
    def create_account(self, customer_id: str, name: str, unit_label: str,
                       initial_balance: int = 0) -> dict:
        return self._req("POST", "/v1/customer-credits/accounts",
                         {"customer_id": customer_id, "name": name, "unit_label": unit_label,
                          "initial_balance": str(initial_balance)})

    def list_accounts(self, customer_id: str | None = None, limit: int = 100) -> dict:
        params: dict[str, Any] = {"limit": limit}
        if customer_id:
            params["customer_id"] = customer_id
        return self._req("GET", "/v1/customer-credits/accounts", params=params)

    def get_account(self, account_id: str) -> dict:
        return self._req("GET", f"/v1/customer-credits/accounts/{account_id}")

    def balance(self, account_id: str) -> dict:
        """{'balance': '123', 'updated_at': …}"""
        return self._req("GET", f"/v1/customer-credits/accounts/{account_id}/balance")

    def entries(self, account_id: str, limit: int = 100, starting_after: str | None = None) -> dict:
        params: dict[str, Any] = {"limit": limit}
        if starting_after:
            params["starting_after"] = starting_after
        return self._req("GET", f"/v1/customer-credits/accounts/{account_id}/entries", params=params)

    def credit(self, account_id: str, amount: int, reference: str, idempotency_key: str) -> dict:
        return self._req("POST", f"/v1/customer-credits/accounts/{account_id}/credit",
                         {"amount": str(amount), "reference": reference,
                          "idempotency_key": idempotency_key})

    def debit(self, account_id: str, amount: int, reference: str, idempotency_key: str) -> dict:
        """422 with code insufficient_balance when the account can't cover it."""
        return self._req("POST", f"/v1/customer-credits/accounts/{account_id}/debit",
                         {"amount": str(amount), "reference": reference,
                          "idempotency_key": idempotency_key})

    def transfer(self, from_account: str, to_account: str, amount: int, reference: str,
                 idempotency_key: str) -> dict:
        """One atomic transaction: debit one account, credit the other."""
        return self._req("POST", "/v1/customer-credits/transactions", {
            "reference": reference, "idempotency_key": idempotency_key,
            "entries": [{"account_id": from_account, "side": "debit", "amount": str(amount)},
                        {"account_id": to_account, "side": "credit", "amount": str(amount)}]})

    def get_transaction(self, transaction_id: str) -> dict:
        return self._req("GET", f"/v1/customer-credits/transactions/{transaction_id}")

    def reverse(self, transaction_id: str) -> dict:
        return self._req("POST", f"/v1/customer-credits/transactions/{transaction_id}/reverse")

    def transactions_by_reference(self, reference: str) -> dict:
        return self._req("GET", "/v1/customer-credits/transactions", params={"reference": reference})

    def freeze(self, account_id: str) -> dict:
        return self._req("POST", f"/v1/customer-credits/accounts/{account_id}/freeze")

    def unfreeze(self, account_id: str) -> dict:
        return self._req("POST", f"/v1/customer-credits/accounts/{account_id}/unfreeze")

    # ---------------------------------------------------------------- checkout
    def create_checkout(self, product_id: str, request_id: str, metadata: dict,
                        success_url: str | None = None, customer_id: str | None = None) -> dict:
        body: dict[str, Any] = {"product_id": product_id, "request_id": request_id,
                                "metadata": metadata}
        if success_url:
            body["success_url"] = success_url
        if customer_id:
            body["customer"] = {"id": customer_id}
        return self._req("POST", "/v1/checkouts", body)
