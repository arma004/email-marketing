"""Translates the conditions of segments and flows.

A condition without a counterpart becomes a rule that nobody fulfils. So a group can only get too
small and never too large, and nobody gets a mail by accident.
"""

from __future__ import annotations

import math
import re
from typing import Any

from email_marketing import countries
from email_marketing.importers.klaviyo.base import MAIL_METRICS, SHOP_METRICS, SIGNUP_METRICS, Job, event_name

NOBODY = {"type": "field", "field": "email", "operator": "unknown"}
_NUMBERS = {
    "equals": "equals", "not-equals": "not_equals", "greater-than": "more", "greater-than-or-equal": "at_least",
    "less-than": "less", "less-than-or-equal": "at_most",
}  # fmt: skip
_TEXTS = {
    "equals": "equals", "not-equals": "not_equals", "contains": "contains", "not-contains": "not_contains",
    "starts-with": "starts_with", "ends-with": "ends_with", "in": "in", "not-in": "not_in",
}  # fmt: skip
_FIELDS = {"email": "email", "first_name": "first_name", "last_name": "last_name", "locale": "language"}
# How Klaviyo calls the products of an order
_PRODUCTS = {"Items", "Item Names", "ProductName", "Product Name", "Name", "Title"}
DAYS = {"hour": 1 / 24, "day": 1, "week": 7}


class Untranslatable(Exception):
    """The message says what is missing."""


class Translator:
    """problems collects everything that a person has to check."""

    def __init__(self, job: Job, elapsed_days: float | None = None) -> None:
        self.job = job
        self.problems: list[str] = []
        # In a flow: how long the contact is in it at most. Replaces "since starting this flow".
        self.elapsed_days = elapsed_days

    def definition(self, source: dict[str, Any] | None) -> dict[str, Any]:
        groups = []
        for group in (source or {}).get("condition_groups") or []:
            groups += self.group(group.get("conditions") or [])
        return {"match": "all", "groups": groups}

    def group(self, conditions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The conditions of a group are alternatives. Some need several rules at once."""
        if len(conditions) == 1:
            try:
                return [{"match": "any", "rules": [rule]} for rule in self.rules(conditions[0])]
            except Untranslatable as error:
                self.problem(conditions[0], error)
                return [{"match": "any", "rules": [dict(NOBODY)]}]
        rules = []
        for condition in conditions:
            try:
                found = self.rules(condition)
                if len(found) > 1:
                    raise Untranslatable("several lists at once inside of alternatives")
                rules += found
            except Untranslatable as error:
                self.problem(condition, error)
        return [{"match": "any", "rules": rules or [dict(NOBODY)]}]

    def problem(self, condition: dict[str, Any], error: Exception) -> None:
        self.problems.append(
            f"Nobody fulfils this condition until you replace it: {self.describe(condition)} ({error})"
        )

    def rules(self, condition: dict[str, Any]) -> list[dict[str, Any]]:
        """The rules for one condition. All of them have to be true."""
        kind = condition.get("type")
        method = getattr(self, "_" + str(kind).replace("-", "_"), None)
        if kind not in KINDS or method is None:
            raise Untranslatable("not available in this tool")
        found = method(condition)
        return found if isinstance(found, list) else [found]

    # Kinds of conditions

    def _profile_property(self, condition: dict[str, Any]) -> dict[str, Any]:
        name, test = str(condition.get("property") or ""), condition.get("filter") or {}
        inner = re.fullmatch(r"(?:properties|location)\[['\"](.+)['\"]\]", name)
        plain = name.lstrip("$")
        if plain == "created":
            return {"type": "created", **self.period(test)}
        if not inner and plain in _FIELDS:
            return {"type": "field", "field": _FIELDS[plain], **self.text(test)}
        name = inner[1] if inner else plain
        if name == "country" and not condition["property"].startswith("properties"):
            return {"type": "field", "field": "country", **self.country(test)}
        if name in ("address1", "address2", "ip", "latitude", "longitude", "phone_number"):
            raise Untranslatable("this value is not imported")
        operator = test.get("operator")
        if test.get("type") == "numeric" and operator in _NUMBERS:
            return {"type": "property", "name": name, "operator": _NUMBERS[operator], "value": test.get("value")}
        return {"type": "property", "name": name, **self.text(test)}

    def _profile_group_membership(self, condition: dict[str, Any]) -> list[dict[str, Any]]:
        lists, wanted = self.job.known("lists"), condition.get("group_ids") or []
        member = bool(condition.get("is_member", True))
        missing = [number for number in wanted if number not in lists]
        if missing or not wanted:
            raise Untranslatable("this is a segment and not a list, or the list was not imported")
        if member and len(wanted) > 1:
            raise Untranslatable("several lists at once")
        period = self.period(condition.get("timeframe_filter"))
        return [{"type": "list", "list_id": lists[number], "member": member, **period} for number in wanted]

    def _profile_metric(self, condition: dict[str, Any]) -> dict[str, Any]:
        name = self.job.metrics.get(condition.get("metric_id"), "")
        if not name:
            raise Untranslatable("unknown metric")
        test = condition.get("measurement_filter") or {}
        operator = _NUMBERS.get(test.get("operator", "greater-than-or-equal"))
        amount = {"operator": operator, "value": test.get("value", 1)}
        if operator is None:
            raise Untranslatable("unknown comparison")
        period = self.period(condition.get("timeframe_filter"))
        filters, summed = condition.get("metric_filters") or [], condition.get("measurement") == "sum"
        if len(filters) > 1:
            raise Untranslatable("several filters for one event")
        if name == "Placed Order":
            rule = {"type": "orders", "measure": "sum" if summed else "count", **amount, **period}
            if filters:
                rule["product"] = self.product(filters[0])
            return rule
        if summed:
            raise Untranslatable("sums exist only for orders")
        if name in MAIL_METRICS and not filters:
            return {"type": "mail", "action": MAIL_METRICS[name], **amount, **period}
        event = event_name(name)
        if name not in SHOP_METRICS and name not in SIGNUP_METRICS and name not in MAIL_METRICS:
            self.problems.append(f"The event {event} only has history, until another program reports new ones.")
        rule = {"type": "event", "event": event, **amount, **period}
        if filters:
            detail = self.text(filters[0].get("filter") or {})
            rule |= {"property": str(filters[0].get("property")), "property_operator": detail["operator"]}
            if "value" in detail:
                rule["property_value"] = detail["value"]
            if name in SHOP_METRICS:
                raise Untranslatable("this detail has another name in the data of the shop")
            if name in MAIL_METRICS:
                self.problems.append(f"{name} with {rule['property']} only finds mails that the old tool sent.")
        return rule

    def _profile_marketing_consent(self, condition: dict[str, Any]) -> list[dict[str, Any]]:
        consent = condition.get("consent") or {}
        if consent.get("channel") != "email":
            raise Untranslatable("this tool only sends mails")
        status = consent.get("consent_status") or {}
        subscription, filters = status.get("subscription"), status.get("filters") or []
        period: dict[str, Any] = {}
        for entry in filters:
            if entry.get("field") != "status_date" or period:
                raise Untranslatable("this detail of the consent is not available")
            period = self.period(entry.get("filter"))
        if consent.get("can_receive_marketing"):
            if subscription == "never_subscribed":
                return [{"type": "consent", "value": "none"}]
            rules = [{"type": "consent", "value": "mailable"}]
            return rules + ([{"type": "consent", "value": "subscribed", **period}] if period else [])
        if subscription == "never_subscribed":
            raise Untranslatable("blocked without a subscription")
        self.problems.append("Blocked addresses count as unsubscribed only if the contact said so.")
        return [{"type": "consent", "value": "unsubscribed", **period}]

    def _profile_region(self, condition: dict[str, Any]) -> dict[str, Any]:
        places = {"european_union": countries.EU, "united_states": ["US"]}.get(condition.get("region"))
        if places is None:
            raise Untranslatable("unknown region")
        operator = "in" if condition.get("in_region", True) else "not_in"
        return {"type": "field", "field": "country", "operator": operator, "value": list(places)}

    def _profile_sample(self, condition: dict[str, Any]) -> dict[str, Any]:
        percent = condition.get("percentage")
        if type(percent) is not int or not 1 <= percent <= 100:
            raise Untranslatable("unknown percentage")
        self.problems.append("The random part contains other people than in the old tool.")
        return {"type": "sample", "percent": percent}

    # Pieces

    def text(self, test: dict[str, Any]) -> dict[str, Any]:
        kind, operator, value = test.get("type"), test.get("operator"), test.get("value")
        if kind == "existence":
            return {"operator": "known" if operator == "is-set" else "unknown"}
        if kind == "boolean":
            return {"operator": "equals", "value": "true" if value else "false"}
        if kind == "list" and operator in ("contains", "not-contains", "contains-substring", "not-contains-substring"):
            return {"operator": "not_contains" if operator.startswith("not") else "contains", "value": str(value)}
        if kind == "list" and operator in ("contains-any", "contains-all") and len(value or []) == 1:
            return {"operator": "contains", "value": str(value[0])}
        if kind == "numeric" and operator in ("equals", "not-equals"):
            return {"operator": _TEXTS[operator], "value": str(value)}
        if kind == "string" and operator in _TEXTS and value not in (None, "", []):
            return {"operator": _TEXTS[operator], "value": value}
        raise Untranslatable("this comparison is not available")

    def country(self, test: dict[str, Any]) -> dict[str, Any]:
        found = self.text(test)
        if found["operator"] in ("known", "unknown"):
            return found
        names = found["value"] if isinstance(found["value"], list) else [found["value"]]
        codes = [countries.code(name) for name in names]
        if None in codes or found["operator"] not in ("equals", "not_equals", "in", "not_in"):
            raise Untranslatable("the name of the country is unknown")
        return {**found, "value": codes if isinstance(found["value"], list) else codes[0]}

    def product(self, entry: dict[str, Any]) -> str:
        test = entry.get("filter") or {}
        value = test.get("value")
        if isinstance(value, list) and len(value) == 1:
            value = value[0]
        positive = test.get("operator") in (
            "equals",
            "contains",
            "contains-any",
            "contains-all",
            "contains-substring",
            "in",
        )
        if entry.get("property") not in _PRODUCTS or not positive or not isinstance(value, str) or not value:
            raise Untranslatable("orders can only be filtered by one product")
        return value

    def period(self, test: dict[str, Any] | None) -> dict[str, Any]:
        operator = (test or {}).get("operator", "alltime")
        if operator in ("alltime", "alltime-until-now"):
            return {}
        if operator == "flow-start" and self.elapsed_days is not None:
            days = max(1, math.ceil(self.elapsed_days))
            self.problems.append(f"Since the start of the flow became: within the last {days} days.")
            return {"within_days": days}
        if operator in ("in-the-last", "at-least"):
            days = test["quantity"] * DAYS[test["unit"]]
            if days != int(days):
                self.problems.append(f"{test['quantity']} hours became {math.ceil(days)} days.")
            return {"within_days" if operator == "in-the-last" else "before_days": math.ceil(days)}
        if operator == "between" and test["unit"] != "hour":
            start, end = sorted(int(test[name] * DAYS[test["unit"]]) for name in ("start", "end"))
            return {"within_days": end, "before_days": start}
        if operator == "after":
            return {"after": str(test["date"])[:10]}
        if operator == "before":
            return {"until": str(test["date"])[:10]}
        if operator == "between-static":
            return {"after": str(test["start"])[:10], "until": str(test["end"])[:10]}
        raise Untranslatable("this period is not available")

    # For people

    def describe(self, condition: dict[str, Any]) -> str:
        """One line that shows the condition the way Klaviyo stores it, with names instead of ids."""
        parts = []

        def walk(value: Any, name: str = "") -> None:
            if isinstance(value, dict):
                for key, entry in value.items():
                    walk(entry, key)
            elif isinstance(value, list):
                for entry in value:
                    walk(entry, name)
            elif name == "metric_id":
                parts.append(self.job.metrics.get(value) or str(value))
            elif value is not None and not (name == "type" and value in ("numeric", "string", "date", "existence")):
                parts.append(f"{name} {str(value).lower()}" if isinstance(value, bool) else str(value))

        walk(condition)
        return " ".join(parts)[:300]


KINDS = {
    "profile-property", "profile-group-membership", "profile-metric", "profile-marketing-consent", "profile-region",
    "profile-sample",
}  # fmt: skip
