import copy
import os
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest import mock

import requests

from email_marketing import connectors, settings
from email_marketing.connectors import Consent, shopify

END = {"hasNextPage": False, "endCursor": None}
MORE = {"hasNextPage": True, "endCursor": "next"}


def money(amount):
    return {"shopMoney": {"amount": amount, "currencyCode": "EUR"}}


def item(title="Tea"):
    return {
        "title": title,
        "variantTitle": "100 g",
        "quantity": 2,
        "product": {"id": "gid://shopify/Product/7"},
        "image": None,
        "discountedUnitPriceSet": money("7.50"),
    }


CUSTOMER = {
    "id": "gid://shopify/Customer/1",
    "firstName": "Ada",
    "lastName": None,
    "locale": "de",
    "defaultAddress": {"countryCodeV2": "DE"},
    "defaultEmailAddress": {
        "emailAddress": "ada@example.com",
        "validFormat": True,
        "marketingState": "SUBSCRIBED",
        "marketingOptInLevel": "CONFIRMED_OPT_IN",
        "marketingUpdatedAt": "2026-06-01T08:00:00Z",
    },
}
ORDER = {
    "id": "gid://shopify/Order/5",
    "name": "#1005",
    "email": "ada@example.com",
    "processedAt": "2026-06-02T08:00:00Z",
    "cancelledAt": None,
    "test": False,
    "displayFinancialStatus": "PARTIALLY_REFUNDED",
    "totalPriceSet": money("15.00"),
    "totalRefundedSet": money("7.50"),
    "lineItems": {"nodes": [item()], "pageInfo": END},
}
CHECKOUT = {
    "id": "gid://shopify/AbandonedCheckout/9?key=abc",
    "abandonedCheckoutUrl": "https://shop.example.com/checkouts/9",
    "createdAt": "2026-06-03T08:00:00Z",
    "completedAt": None,
    "customer": None,
    "totalPriceSet": money("15.00"),
    "lineItems": {"nodes": [item()], "pageInfo": END},
}


def answer(content, status=200, headers=None):
    response = mock.Mock(status_code=status, ok=status < 400, headers=headers or {})
    if isinstance(content, Exception):
        response.json.side_effect = content
    else:
        response.json.return_value = content
    return response


def page(*nodes, info=END):
    return answer({"data": {"page": {"nodes": list(nodes), "pageInfo": info}}})


def failure(code, **extensions):
    error = {"message": "about ada@example.com", "extensions": {"code": code}}
    return answer({"errors": [error], "extensions": extensions})


def changed(node, **values):
    node = copy.deepcopy(node)
    for path, value in values.items():
        *parents, last = path.split("__")
        target = node
        for name in parents:
            target = target[name]
        target[last] = value
    return node


class ShopifyTest(unittest.TestCase):
    def setUp(self):
        environment = mock.patch.dict(os.environ, {"EMAIL_MARKETING_SHOPIFY_TOKEN": "secret-token"})
        environment.start()
        self.addCleanup(environment.stop)
        sleep = mock.patch.object(shopify.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def shop(self, *answers):
        self.session = mock.Mock()
        self.session.post.side_effect = answers
        return shopify.Shopify("example.myshopify.com", session=self.session)

    def variables(self, call):
        return self.session.post.call_args_list[call].kwargs["json"]["variables"]

    def customer(self, **values):
        return next(self.shop(page(changed(CUSTOMER, **values))).customers(None))

    def test_customer(self):
        customer = self.customer()
        self.assertEqual((customer.external_id, customer.email, customer.country), ("1", "ada@example.com", "DE"))
        self.assertEqual(customer.consent, Consent("subscribed", datetime(2026, 6, 1, 8, tzinfo=timezone.utc), True))
        self.assertTrue(customer.email_valid)

    def test_consent_is_never_guessed(self):
        self.assertIsNone(self.customer(defaultEmailAddress__marketingState="NOT_SUBSCRIBED").consent)
        self.assertFalse(self.customer(defaultEmailAddress__marketingOptInLevel="UNKNOWN").consent.double_opt_in)
        self.assertFalse(self.customer(defaultEmailAddress__marketingOptInLevel=None).consent.double_opt_in)
        self.assertIsNone(self.customer(defaultEmailAddress__marketingUpdatedAt=None).consent.happened_at)
        withdrawn = self.customer(defaultEmailAddress__marketingState="UNSUBSCRIBED")
        self.assertEqual(withdrawn.consent.state, "unsubscribed")
        with self.assertRaisesRegex(connectors.ConnectorError, "MAYBE"):
            self.customer(defaultEmailAddress__marketingState="MAYBE")

    def test_customer_without_or_with_invalid_address(self):
        customer = self.customer(defaultEmailAddress=None, defaultAddress=None)
        self.assertEqual((customer.email, customer.consent, customer.country), ("", None, None))
        self.assertFalse(self.customer(defaultEmailAddress__marketingState="INVALID").email_valid)

    def test_pages_and_filter(self):
        shop = self.shop(page(CUSTOMER, info=MORE), page(CUSTOMER))
        self.assertEqual(len(list(shop.customers(datetime(2026, 6, 1, tzinfo=timezone.utc)))), 2)
        self.assertEqual(self.variables(0), {"after": None, "filter": "updated_at:>='2026-06-01T00:00:00Z'"})
        self.assertEqual(self.variables(1)["after"], "next")

    def test_order(self):
        order = next(self.shop(page(ORDER)).orders(None))
        self.assertEqual((order.total, order.refunded, order.paid), (Decimal("15.00"), Decimal("7.50"), True))
        self.assertEqual((order.items[0].product_id, order.items[0].quantity), ("7", 2))
        self.assertFalse(next(self.shop(page(changed(ORDER, displayFinancialStatus="PENDING"))).orders(None)).paid)

    def test_test_orders_are_left_out(self):
        self.assertEqual(list(self.shop(page(changed(ORDER, test=True))).orders(None)), [])

    def test_large_order(self):
        rest = answer({"data": {"order": {"lineItems": {"nodes": [item("Mug")], "pageInfo": END}}}})
        order = next(self.shop(page(changed(ORDER, lineItems__pageInfo=MORE)), rest).orders(None))
        self.assertEqual([entry.title for entry in order.items], ["Tea", "Mug"])
        self.assertEqual(self.variables(1), {"id": ORDER["id"], "items": "next"})

    def test_checkout(self):
        checkout = next(self.shop(page(CHECKOUT)).checkouts(None))
        self.assertEqual((checkout.external_id, checkout.email, checkout.completed_at), ("9", None, None))

    def test_product(self):
        node = {
            "id": "gid://shopify/Product/7",
            "title": "Tea",
            "status": "ACTIVE",
            "onlineStoreUrl": None,
            "featuredMedia": None,
            "priceRangeV2": {"minVariantPrice": {"amount": "7.50", "currencyCode": "EUR"}},
        }
        product = next(self.shop(page(node)).products(None))
        self.assertEqual((product.price, product.image_url, product.active), (Decimal("7.50"), None, False))

    def test_waits_while_shopify_is_busy(self):
        cost = {"requestedQueryCost": 300, "throttleStatus": {"currentlyAvailable": 100, "restoreRate": 100}}
        shop = self.shop(
            answer({}, 429, {"Retry-After": "7"}),
            requests.ConnectionError("example.myshopify.com"),
            failure("THROTTLED", cost=cost),
            answer({"data": {"shop": {"name": "Example"}}}),
        )
        self.assertEqual(shop.ping(), "Example")
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], [7.0, 2.0, 2.0])

    def test_gives_up(self):
        with self.assertRaisesRegex(connectors.ConnectorError, "status 503"):
            self.shop(*[answer({}, 503)] * shopify.ATTEMPTS).ping()

    def test_errors_show_no_secrets_and_no_customers(self):
        for response, text in (
            (failure("ACCESS_DENIED"), "access scopes"),
            (failure("OTHER"), "OTHER"),
            (answer({"errors": "secret-token"}, 401), "401"),
            (answer({}, 302), "302"),
            (answer(ValueError()), "not JSON"),
        ):
            with self.subTest(text), self.assertRaises(connectors.ConnectorError) as caught:
                self.shop(response).ping()
            self.assertIn(text, str(caught.exception))
            self.assertNotIn("secret-token", str(caught.exception))
            self.assertNotIn("ada@", str(caught.exception))

    def test_requested_token_is_renewed_once(self):
        environment = {
            "EMAIL_MARKETING_SHOPIFY_TOKEN": "",
            "EMAIL_MARKETING_SHOPIFY_CLIENT_ID": "id",
            "EMAIL_MARKETING_SHOPIFY_CLIENT_SECRET": "client-secret",
        }
        name = answer({"data": {"shop": {"name": "Example"}}})
        with mock.patch.dict(os.environ, environment):
            shop = self.shop(answer({"access_token": "one"}), answer({}, 401), answer({"access_token": "two"}), name)
            self.assertEqual(shop.ping(), "Example")
            self.assertEqual(self.session.post.call_args.kwargs["headers"], {"X-Shopify-Access-Token": "two"})
            with self.assertRaisesRegex(connectors.ConnectorError, "refused the client id"):
                self.shop(answer({}, 400)).ping()
            os.environ["EMAIL_MARKETING_SHOPIFY_CLIENT_ID"] = ""
            with self.assertRaisesRegex(settings.SettingsError, "SHOPIFY_CLIENT_ID"):
                self.shop().ping()

    def test_options(self):
        self.assertIsInstance(connectors.create("shopify", {"domain": "example.myshopify.com"}), shopify.Shopify)
        for options in (
            {},
            {"domain": "shop.example.com"},
            {"domain": "example.myshopify.com.example.org"},
            {"domain": "example.org/x.myshopify.com"},
            {"domain": "example.myshopify.com", "api_version": "latest"},
            {"domain": "example.myshopify.com", "token": "x"},
        ):
            with self.subTest(options), self.assertRaises(connectors.ConnectorError):
                connectors.create("shopify", options)
