"""Groups of contacts, described by rules.

A definition looks like this:

    {"match": "all", "groups": [{"match": "any", "rules": [{"type": "consent", "value": "mailable"}]}]}

Every rule becomes a condition in SQL. Values are always passed as parameters, names always come
from the lists in this file.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from pymysql.connections import Connection

from email_marketing import contacts
from email_marketing.database import row, rows

NUMBER_OPERATORS = {"equals": "=", "not_equals": "<>", "more": ">", "at_least": ">=", "less": "<", "at_most": "<="}
TEXT_OPERATORS = {
    "equals", "not_equals", "contains", "not_contains", "starts_with", "ends_with", "in", "not_in", "known", "unknown",
}  # fmt: skip
FIELDS = {"email", "first_name", "last_name", "language", "country"}
MAIL_EVENTS = {"received": "mail_received", "opened": "mail_opened", "clicked": "mail_clicked"}
MAX_RULES = 60


class SegmentError(Exception):
    """The definition of the segment is wrong. The message is shown to the author."""


class _Sql:
    """Collects conditions together with their parameters, in the right order."""

    def __init__(self, require_double_opt_in: bool) -> None:
        self.require_double_opt_in = require_double_opt_in
        self.values: list[Any] = []
        self.rules = 0

    def definition(self, data: Any) -> str:
        if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
            raise SegmentError("The segment has no groups")
        parts = [self.group(group) for group in data["groups"]]
        return self.join(parts, data.get("match", "all")) if parts else "TRUE"

    def group(self, data: Any) -> str:
        if not isinstance(data, dict) or not isinstance(data.get("rules"), list) or not data["rules"]:
            raise SegmentError("A group has no rules")
        return self.join([self.rule(rule) for rule in data["rules"]], data.get("match", "any"))

    @staticmethod
    def join(parts: list[str], match: Any) -> str:
        if match not in ("all", "any"):
            raise SegmentError("match has to be all or any")
        return "(" + (" AND " if match == "all" else " OR ").join(parts) + ")"

    def rule(self, rule: Any) -> str:
        self.rules += 1
        if self.rules > MAX_RULES:
            raise SegmentError(f"More than {MAX_RULES} rules")
        kind = rule.get("type") if isinstance(rule, dict) else None
        method = getattr(self, f"_{kind}", None) if isinstance(kind, str) and kind in RULES else None
        if method is None:
            raise SegmentError(f"Unknown rule: {kind}")
        return method(rule)

    def add(self, *values: Any) -> None:
        self.values.extend(values)

    # Pieces that several rules share

    def text(self, column: str, rule: dict[str, Any]) -> str:
        operator, value = rule.get("operator"), rule.get("value")
        if operator not in TEXT_OPERATORS:
            raise SegmentError(f"Unknown comparison: {operator}")
        if operator in ("known", "unknown"):
            return f"COALESCE({column}, '') {'<>' if operator == 'known' else '='} ''"
        if operator in ("in", "not_in"):
            if not isinstance(value, list) or not 0 < len(value) <= 500:
                raise SegmentError("The list of values is empty or too long")
            self.add(*[str(entry) for entry in value])
            marks = ", ".join(["%s"] * len(value))
            return f"COALESCE({column}, '') {'IN' if operator == 'in' else 'NOT IN'} ({marks})"
        if isinstance(value, bool):
            value = "true" if value else "false"
        if value is None or str(value) == "":
            raise SegmentError("A value is missing")
        text = str(value)
        if operator in ("equals", "not_equals"):
            self.add(text)
            return f"COALESCE({column}, '') {'=' if operator == 'equals' else '<>'} %s"
        escaped = re.sub(r"([\\%_])", r"\\\1", text)
        patterns = {"starts_with": f"{escaped}%", "ends_with": f"%{escaped}"}
        self.add(patterns.get(operator, f"%{escaped}%"))
        return f"COALESCE({column}, '') {'NOT LIKE' if operator == 'not_contains' else 'LIKE'} %s"

    def compare(self, rule: dict[str, Any], default: tuple[str, float] | None = None) -> str:
        operator = rule.get("operator", default[0] if default else None)
        value = rule.get("value", default[1] if default else None)
        if operator not in NUMBER_OPERATORS:
            raise SegmentError(f"Unknown comparison: {operator}")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SegmentError("A number is missing")
        self.add(value)
        return f"{NUMBER_OPERATORS[operator]} %s"

    def time(self, column: str, rule: dict[str, Any]) -> str:
        """An optional period: the last days, before the last days, or between two dates."""
        parts = []
        for name, operator in (("within_days", ">="), ("before_days", "<")):
            days = rule.get(name)
            if days is None:
                continue
            if type(days) is not int or not 0 <= days <= 36500:
                raise SegmentError("The number of days is wrong")
            self.add(days)
            parts.append(f" AND {column} {operator} UTC_TIMESTAMP() - INTERVAL %s DAY")
        for name, operator in (("after", ">="), ("until", "<")):
            if rule.get(name) is None:
                continue
            try:
                moment = datetime.fromisoformat(str(rule[name])[:10])
            except ValueError:
                raise SegmentError("A date is wrong") from None
            self.add(moment)
            parts.append(f" AND {column} {operator} %s")
        return "".join(parts)

    # Rules

    def _field(self, rule: dict[str, Any]) -> str:
        if rule.get("field") not in FIELDS:
            raise SegmentError(f"Unknown field: {rule.get('field')}")
        return self.text(f"c.{rule['field']}", rule)

    def _property(self, rule: dict[str, Any]) -> str:
        name = rule.get("name")
        if not isinstance(name, str) or not 0 < len(name) <= 200:
            raise SegmentError("The name of the property is missing")
        path = "$." + json.dumps(name, ensure_ascii=False)
        column = "JSON_UNQUOTE(JSON_EXTRACT(c.properties, %s))"
        if rule.get("operator") in ("more", "at_least", "less", "at_most"):
            self.add(path, path)
            condition = self.compare(rule)
            return f"({column} REGEXP '^-?[0-9]+(\\\\.[0-9]+)?$' AND CAST({column} AS DECIMAL(20, 4)) {condition})"
        self.add(path)
        return self.text(f"CONVERT(NULLIF({column}, 'null') USING utf8mb4)", rule)

    def _created(self, rule: dict[str, Any]) -> str:
        return f"(TRUE{self.time('c.created_at', rule)})"

    def _consent(self, rule: dict[str, Any]) -> str:
        value = rule.get("value")
        if value == "mailable":
            return f"({contacts.mailable_condition(self.require_double_opt_in)})"
        if value == "none":
            return "c.consent_state IS NULL"
        if value not in contacts.STATES:
            raise SegmentError(f"Unknown consent: {value}")
        self.add(value)
        return f"(c.consent_state = %s{self.time('c.consent_at', rule)})"

    def _list(self, rule: dict[str, Any]) -> str:
        if type(rule.get("list_id")) is not int:
            raise SegmentError("The list is missing")
        self.add(rule["list_id"])
        negation = "" if rule.get("member", True) else "NOT "
        condition = self.time("lm.joined_at", rule)
        return (
            f"{negation}EXISTS (SELECT 1 FROM list_members lm WHERE lm.contact_id = c.id"
            f" AND lm.list_id = %s{condition})"
        )

    def _orders(self, rule: dict[str, Any]) -> str:
        """Number, sum or average of the paid orders, for all products or for some."""
        measures = {
            "count": "COUNT(*)",
            "sum": "COALESCE(SUM(o.total - o.refunded), 0)",
            "average": "COALESCE(AVG(o.total - o.refunded), 0)",
        }
        measure = measures.get(rule.get("measure", "count"))
        if measure is None:
            raise SegmentError("Unknown measure")
        product = ""
        if rule.get("product"):
            escaped = re.sub(r"([\\%_])", r"\\\1", str(rule["product"]))
            self.add(f"%{escaped}%")
            product = (
                " AND EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.id"
                " AND CONCAT(i.title, ' ', COALESCE(i.variant, '')) LIKE %s)"
            )
        period = self.time("o.placed_at", rule)
        condition = self.compare(rule, ("at_least", 1))
        return (
            f"(SELECT {measure} FROM orders o WHERE o.contact_id = c.id AND o.paid = 1 AND o.cancelled_at IS NULL"
            f"{product}{period}) {condition}"
        )

    def _event(self, rule: dict[str, Any]) -> str:
        name = rule.get("event")
        if not isinstance(name, str) or not name:
            raise SegmentError("The event is missing")
        self.add(name)
        details = ""
        if rule.get("property"):
            path = "$." + json.dumps(str(rule["property"]), ensure_ascii=False)
            self.add(path)
            column = "CONVERT(JSON_UNQUOTE(JSON_EXTRACT(e.properties, %s)) USING utf8mb4)"
            details = " AND " + self.text(
                column, {"operator": rule.get("property_operator", "equals"), "value": rule.get("property_value")}
            )
        period = self.time("e.happened_at", rule)
        condition = self.compare(rule, ("at_least", 1))
        return (
            f"(SELECT COUNT(*) FROM events e WHERE e.contact_id = c.id AND e.type = %s{details}{period}) {condition}"
        )

    def _mail(self, rule: dict[str, Any]) -> str:
        if rule.get("action") not in MAIL_EVENTS:
            raise SegmentError("Unknown action")
        return self._event({**rule, "event": MAIL_EVENTS[rule["action"]], "property": None})

    def _sample(self, rule: dict[str, Any]) -> str:
        """A fixed random part of all contacts. The same people every time."""
        percent = rule.get("percent")
        if type(percent) is not int or not 1 <= percent <= 100:
            raise SegmentError("The percentage is wrong")
        self.add(percent)
        return "CRC32(CONCAT('sample-', c.id)) MOD 100 < %s"



RULES = {"field", "property", "created", "consent", "list", "orders", "event", "mail", "sample"}


def compile_definition(definition: Any, require_double_opt_in: bool = True) -> tuple[str, list[Any]]:
    """Returns an SQL condition for contacts c, and its parameters."""
    sql = _Sql(require_double_opt_in)
    condition = sql.definition(definition)
    return condition, sql.values


def matches(connection: Connection, definition: Any, contact_id: int, require_double_opt_in: bool = True) -> bool:
    condition, values = compile_definition(definition, require_double_opt_in)
    return row(connection, f"SELECT 1 FROM contacts c WHERE c.id = %s AND {condition}", contact_id, *values) is not None


def count(connection: Connection, definition: Any, require_double_opt_in: bool = True) -> dict[str, int]:
    """How many contacts match, and how many of them may be mailed."""
    condition, values = compile_definition(definition, require_double_opt_in)
    mailable = contacts.mailable_condition(require_double_opt_in)
    found = row(
        connection,
        f"SELECT COUNT(*) AS contacts, COALESCE(SUM({mailable}), 0) AS mailable FROM contacts c WHERE {condition}",
        *values,
    )
    return {name: int(value) for name, value in found.items()}


def members(connection: Connection, definition: Any, require_double_opt_in: bool = True, limit: int = 50) -> list:
    condition, values = compile_definition(definition, require_double_opt_in)
    return rows(connection, f"SELECT c.* FROM contacts c WHERE {condition} ORDER BY c.id DESC LIMIT %s", *values, limit)


def audience(
    connection: Connection, data: dict[str, Any], require_double_opt_in: bool = True
) -> tuple[str, list[Any]]:
    """The condition for the recipients of a campaign: in one of the included groups, in no excluded one."""

    def one(entry: Any) -> tuple[str, list[Any]]:
        kind, number = (entry.get("type"), entry.get("id")) if isinstance(entry, dict) else (None, None)
        if kind == "all":
            return "TRUE", []
        if kind == "list" and row(connection, "SELECT 1 FROM lists WHERE id = %s", number):
            return "EXISTS (SELECT 1 FROM list_members lm WHERE lm.contact_id = c.id AND lm.list_id = %s)", [number]
        if kind == "segment":
            segment = row(connection, "SELECT definition FROM segments WHERE id = %s", number)
            if segment:
                return compile_definition(json.loads(segment["definition"]), require_double_opt_in)
        # An excluded group that is gone must not silently let more people in
        raise SegmentError("A chosen list or segment does not exist any more")

    included = [one(entry) for entry in data.get("include") or []]
    excluded = [one(entry) for entry in data.get("exclude") or []]
    if not included:
        raise SegmentError("No recipients are chosen")
    condition = "(" + " OR ".join(part for part, _ in included) + ")"
    values = [value for _, part in included for value in part]
    if excluded:
        condition += " AND NOT (" + " OR ".join(f"COALESCE({part}, FALSE)" for part, _ in excluded) + ")"
        values += [value for _, part in excluded for value in part]
    return f"({condition} AND {contacts.mailable_condition(require_double_opt_in)})", values


def _all(*rules: dict[str, Any]) -> dict[str, Any]:
    return {"match": "all", "groups": [{"match": "any", "rules": [rule]} for rule in rules]}


# Proven groups to start with. name and description are translated in the interface.
PRESETS: dict[str, dict[str, Any]] = {
    "Engaged, 90 days": {
        "description": "Signed up or clicked in the last 90 days. The safest group for a newsletter.",
        "definition": {
            "match": "any",
            "groups": [
                {"match": "any", "rules": [{"type": "consent", "value": "subscribed", "within_days": 90}]},
                {"match": "any", "rules": [{"type": "mail", "action": "clicked", "within_days": 90}]},
                {"match": "any", "rules": [{"type": "orders", "within_days": 90}]},
            ],
        },
    },
    "Never bought": {
        "description": "Subscribers without an order.",
        "definition": _all(
            {"type": "consent", "value": "mailable"}, {"type": "orders", "operator": "equals", "value": 0}
        ),
    },
    "Bought once": {
        "description": "The second order is the hardest one. A reason to come back helps.",
        "definition": _all({"type": "orders", "operator": "equals", "value": 1}),
    },
    "Loyal customers": {
        "description": "Three or more orders.",
        "definition": _all({"type": "orders", "operator": "at_least", "value": 3}),
    },
    "Lapsed customers": {
        "description": "Bought before, but not in the last 180 days.",
        "definition": _all(
            {"type": "orders"}, {"type": "orders", "operator": "equals", "value": 0, "within_days": 180}
        ),
    },
    "Losing interest": {
        "description": "Received five or more mails in 90 days without a click or an order. Mail them less.",
        "definition": _all(
            {"type": "mail", "action": "received", "operator": "at_least", "value": 5, "within_days": 90},
            {"type": "mail", "action": "clicked", "operator": "equals", "value": 0, "within_days": 90},
            {"type": "orders", "operator": "equals", "value": 0, "within_days": 90},
        ),
    },
}
