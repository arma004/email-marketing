"""Shopify, read through the GraphQL Admin API. The only thing it can write is the consent of a customer."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import time
from collections.abc import Iterator, Mapping
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import requests

from email_marketing.connectors import Checkout, Connector, ConnectorError, Consent, Customer, Item, Order, Product
from email_marketing.settings import ENV_PREFIX, credential

API_VERSION = "2026-07"
ATTEMPTS = 6
PAID = {"PAID", "PARTIALLY_REFUNDED", "REFUNDED"}
CONSENT = {"SUBSCRIBED": "subscribed", "UNSUBSCRIBED": "unsubscribed", "PENDING": "pending"}
NO_CONSENT = {"NOT_SUBSCRIBED", "INVALID"}

log = logging.getLogger(__name__)

_ITEMS = """lineItems(first: 20, after: $items) {
  nodes { title variantTitle quantity product { id } image { url } discountedUnitPriceSet { shopMoney { amount } } }
  pageInfo { hasNextPage endCursor }
}"""

PRODUCTS = """query Products($after: String, $filter: String) {
  page: products(first: 50, after: $after, query: $filter, sortKey: UPDATED_AT) {
    nodes {
      id title status onlineStoreUrl
      featuredMedia { preview { image { url } } }
      priceRangeV2 { minVariantPrice { amount currencyCode } }
    }
    pageInfo { hasNextPage endCursor }
  }
}"""

CUSTOMERS = """query Customers($after: String, $filter: String) {
  page: customers(first: 100, after: $after, query: $filter, sortKey: UPDATED_AT) {
    nodes {
      id firstName lastName locale
      defaultAddress { countryCodeV2 }
      defaultEmailAddress { emailAddress validFormat marketingState marketingOptInLevel marketingUpdatedAt }
    }
    pageInfo { hasNextPage endCursor }
  }
}"""

ORDERS = f"""query Orders($after: String, $filter: String, $items: String) {{
  page: orders(first: 25, after: $after, query: $filter, sortKey: UPDATED_AT) {{
    nodes {{
      id name email processedAt cancelledAt test displayFinancialStatus
      totalPriceSet {{ shopMoney {{ amount currencyCode }} }}
      totalRefundedSet {{ shopMoney {{ amount }} }}
      {_ITEMS}
    }}
    pageInfo {{ hasNextPage endCursor }}
  }}
}}"""

ORDER_ITEMS = f"""query OrderItems($id: ID!, $items: String) {{ order(id: $id) {{ {_ITEMS} }} }}"""

# Shopify cannot sort checkouts by the time of their last change. The id stays the same while reading.
CHECKOUTS = f"""query Checkouts($after: String, $filter: String, $items: String) {{
  page: abandonedCheckouts(first: 25, after: $after, query: $filter, sortKey: ID) {{
    nodes {{
      id abandonedCheckoutUrl createdAt completedAt
      customer {{ defaultEmailAddress {{ emailAddress }} }}
      totalPriceSet {{ shopMoney {{ amount currencyCode }} }}
      {_ITEMS}
    }}
    pageInfo {{ hasNextPage endCursor }}
  }}
}}"""


WRITE_CONSENT = """mutation WriteConsent($input: CustomerEmailMarketingConsentUpdateInput!) {
  customerEmailMarketingConsentUpdate(input: $input) { userErrors { field message } }
}"""


class Shopify(Connector):
    def __init__(self, domain: str, api_version: str = API_VERSION, session: requests.Session | None = None) -> None:
        self._base = f"https://{domain}/admin"
        self._url = f"{self._base}/api/{api_version}/graphql.json"
        self._session = session or requests.Session()
        self._token = ""
        self._fixed_token = False

    # Access

    def _access_token(self) -> str:
        """The token of an older custom app, or one that is requested with the credentials of an app."""
        if not self._token:
            fixed = os.environ.get(ENV_PREFIX + "SHOPIFY_TOKEN", "")
            self._fixed_token = bool(fixed)
            self._token = fixed or self._request_token()
        return self._token

    def _request_token(self) -> str:
        data = {
            "grant_type": "client_credentials",
            "client_id": credential("SHOPIFY_CLIENT_ID"),
            "client_secret": credential("SHOPIFY_CLIENT_SECRET"),
        }
        response = self._post(f"{self._base}/oauth/access_token", data=data)
        token = _json(response).get("access_token") if response.ok else None
        if not token:
            raise ConnectorError(f"Shopify refused the client id or secret (status {response.status_code})")
        return token

    def _post(self, url: str, **content: Any) -> requests.Response:
        """Sends a request and repeats it while Shopify is busy. Only for requests that may run twice."""
        for attempt in range(ATTEMPTS):
            wait = 2.0**attempt
            try:
                # Without redirects, so that credentials never reach another address
                response = self._session.post(url, timeout=60, allow_redirects=False, **content)
            except (requests.ConnectionError, requests.Timeout) as error:
                problem = type(error).__name__
            else:
                if response.status_code != 429 and response.status_code < 500:
                    return response
                problem = f"status {response.status_code}"
                wait = max(wait, _seconds(response.headers.get("Retry-After")))
            if attempt < ATTEMPTS - 1:
                log.info("Shopify is not available (%s), next try in %.0f s", problem, wait)
                time.sleep(wait)
        raise ConnectorError(f"Shopify did not answer after {ATTEMPTS} tries ({problem})")

    def _query(self, query: str, **variables: Any) -> dict[str, Any]:
        renewed = False
        throttled = 0
        while True:
            response = self._post(
                self._url,
                json={"query": query, "variables": variables},
                headers={"X-Shopify-Access-Token": self._access_token()},
            )
            if response.status_code == 401 and not self._fixed_token and not renewed:
                # Requested tokens expire after a day
                self._token, renewed = "", True
                continue
            if response.status_code != 200:
                raise ConnectorError(f"Shopify refused the request (status {response.status_code})")
            answer = _json(response)
            errors = answer.get("errors")
            if not errors:
                return answer["data"]
            codes = _codes(errors)
            if codes == {"THROTTLED"} and throttled < ATTEMPTS:
                throttled += 1
                time.sleep(_pause(answer))
                continue
            if "ACCESS_DENIED" in codes:
                raise ConnectorError(
                    "The app may not read all of the needed data. See docs/connectors.md for the access scopes"
                )
            raise ConnectorError(f"Shopify reported an error: {', '.join(sorted(codes)) or 'unknown'}")

    def _pages(self, query: str, since: datetime | None) -> Iterator[dict[str, Any]]:
        moment = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if since else None
        search = f"updated_at:>='{moment}'" if moment else None
        after = None
        while True:
            page = self._query(query, after=after, filter=search)["page"]
            yield from page["nodes"]
            if not page["pageInfo"]["hasNextPage"]:
                return
            after = page["pageInfo"]["endCursor"]

    # Data

    def ping(self) -> str:
        return self._query("{ shop { name } }")["shop"]["name"]

    def write_consent(self, external_id: str, state: str, happened_at: datetime, double_opt_in: bool) -> bool:
        if state not in ("subscribed", "unsubscribed"):
            return True
        consent = {
            "marketingState": state.upper(),
            "marketingOptInLevel": "CONFIRMED_OPT_IN" if double_opt_in else "SINGLE_OPT_IN",
            "consentUpdatedAt": happened_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        customer = external_id if external_id.startswith("gid://") else f"gid://shopify/Customer/{external_id}"
        answer = self._query(WRITE_CONSENT, input={"customerId": customer, "emailMarketingConsent": consent})
        errors = answer["customerEmailMarketingConsentUpdate"]["userErrors"]
        if errors:
            # The message can contain the address, so only the field is logged
            log.warning("Shopify did not save a consent: %s", errors[0].get("field"))
        return not errors

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> bool:
        secret = os.environ.get(ENV_PREFIX + "SHOPIFY_CLIENT_SECRET", "")
        if not secret:
            return False
        expected = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
        return hmac.compare_digest(expected.encode(), headers.get("X-Shopify-Hmac-Sha256", "").encode())

    def products(self, since: datetime | None) -> Iterator[Product]:
        for node in self._pages(PRODUCTS, since):
            price = node["priceRangeV2"]["minVariantPrice"]
            image = ((node["featuredMedia"] or {}).get("preview") or {}).get("image") or {}
            yield Product(
                external_id=_number(node["id"]),
                title=node["title"],
                url=node["onlineStoreUrl"],
                image_url=image.get("url"),
                price=Decimal(price["amount"]),
                currency=price["currencyCode"],
                active=node["status"] == "ACTIVE" and bool(node["onlineStoreUrl"]),
            )

    def customers(self, since: datetime | None) -> Iterator[Customer]:
        for node in self._pages(CUSTOMERS, since):
            address = node["defaultEmailAddress"] or {}
            yield Customer(
                external_id=_number(node["id"]),
                email=address.get("emailAddress") or "",
                first_name=node["firstName"],
                last_name=node["lastName"],
                language=node["locale"],
                country=(node["defaultAddress"] or {}).get("countryCodeV2"),
                consent=_consent(address) if address else None,
                email_valid=not address or (address["validFormat"] and address["marketingState"] != "INVALID"),
            )

    def orders(self, since: datetime | None) -> Iterator[Order]:
        for node in self._pages(ORDERS, since):
            if node["test"]:
                continue
            total = node["totalPriceSet"]["shopMoney"]
            yield Order(
                external_id=_number(node["id"]),
                number=node["name"],
                email=node["email"],
                placed_at=_time(node["processedAt"]),
                paid=node["displayFinancialStatus"] in PAID,
                total=Decimal(total["amount"]),
                currency=total["currencyCode"],
                refunded=Decimal(node["totalRefundedSet"]["shopMoney"]["amount"]),
                cancelled_at=_time(node["cancelledAt"]),
                items=[_item(item) for item in self._order_items(node)],
            )

    def _order_items(self, order: dict[str, Any]) -> Iterator[dict[str, Any]]:
        page = order["lineItems"]
        yield from page["nodes"]
        while page["pageInfo"]["hasNextPage"]:
            page = self._query(ORDER_ITEMS, id=order["id"], items=page["pageInfo"]["endCursor"])["order"]["lineItems"]
            yield from page["nodes"]

    def checkouts(self, since: datetime | None) -> Iterator[Checkout]:
        for node in self._pages(CHECKOUTS, since):
            total = node["totalPriceSet"]["shopMoney"]
            address = (node["customer"] or {}).get("defaultEmailAddress") or {}
            yield Checkout(
                external_id=_number(node["id"]),
                email=address.get("emailAddress"),
                recovery_url=node["abandonedCheckoutUrl"],
                started_at=_time(node["createdAt"]),
                total=Decimal(total["amount"]),
                currency=total["currencyCode"],
                completed_at=_time(node["completedAt"]),
                # The first 20 products are enough for a reminder
                items=[_item(item) for item in node["lineItems"]["nodes"]],
            )


def _json(response: requests.Response) -> dict[str, Any]:
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise ConnectorError(f"Shopify sent an answer that is not JSON (status {response.status_code})")
    return answer


def _seconds(value: str | None) -> float:
    try:
        return min(float(value or 0), 60.0)
    except ValueError:
        return 0.0


def _codes(errors: Any) -> set[str]:
    """Only the codes of the errors. Their texts could repeat customer data."""
    if not isinstance(errors, list):
        return set()
    return {(error.get("extensions") or {}).get("code", "unknown") for error in errors}


def _pause(answer: dict[str, Any]) -> float:
    """Seconds until Shopify has enough budget for the query again."""
    try:
        cost = answer["extensions"]["cost"]
        status = cost["throttleStatus"]
        return min(max((cost["requestedQueryCost"] - status["currentlyAvailable"]) / status["restoreRate"], 1.0), 60.0)
    except (KeyError, TypeError, ZeroDivisionError):
        return 5.0


def _number(gid: str) -> str:
    """gid://shopify/Customer/123 -> 123. Checkouts can carry a key after a question mark."""
    return gid.rsplit("/", 1)[1].split("?", 1)[0]


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def _consent(address: dict[str, Any]) -> Consent | None:
    state = address["marketingState"]
    if state in NO_CONSENT:
        return None
    if state not in CONSENT:
        # Better stop than mail somebody because of a state that this version does not know
        raise ConnectorError(f"Shopify sent an unknown consent state: {state}")
    confirmed = address["marketingOptInLevel"] == "CONFIRMED_OPT_IN"
    return Consent(CONSENT[state], _time(address["marketingUpdatedAt"]), confirmed)


def _item(node: dict[str, Any]) -> Item:
    return Item(
        title=node["title"] or "",
        quantity=node["quantity"],
        unit_price=Decimal(node["discountedUnitPriceSet"]["shopMoney"]["amount"]),
        variant=node["variantTitle"],
        product_id=_number(node["product"]["id"]) if node["product"] else None,
        image_url=(node["image"] or {}).get("url"),
    )


def create(options: dict[str, Any]) -> Shopify:
    unknown = set(options) - {"domain", "api_version"}
    if unknown:
        raise ConnectorError(f"Unknown option of the Shopify connector: {', '.join(sorted(unknown))}")
    domain, version = str(options.get("domain", "")), str(options.get("api_version", API_VERSION))
    # Checked strictly, because the credentials are sent to this address
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", domain):
        raise ConnectorError("connector.options.domain has to look like example.myshopify.com")
    if not re.fullmatch(r"20\d\d-(01|04|07|10)", version):
        raise ConnectorError(f"connector.options.api_version has to look like {API_VERSION}")
    return Shopify(domain, version)
