"""Translates the template language of Klaviyo. Whatever is unknown is left out and listed."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any

_TAG = re.compile(r"{{.*?}}|{%.*?%}|{#.*?#}", re.S)
_WORD = r"[A-Za-z_][A-Za-z0-9_]*"
_TEXT = r"'[^']*'|\"[^\"]*\""

# Names that mean the same thing in both tools
_NAMES = {
    "first_name": "first_name",
    "last_name": "last_name",
    "email": "email",
    "person.first_name": "first_name",
    "person.last_name": "last_name",
    "person.email": "email",
    "person.locale": "language",
    "person.country_code": "country",
    "organization.name": "shop.name",
    "organization.url": "shop.url",
    "organization.homepage": "shop.url",
    "organization.full_address": "shop.address",
    "organization.address": "shop.address",
    "event.extra.checkout_url": "checkout.url",
    "event.extra.responsive_checkout_url": "checkout.url",
    "event.extra.abandoned_checkout_url": "checkout.url",
    "event.CheckoutURL": "checkout.url",
    "event.checkout_url": "checkout.url",
    "event.extra.line_items": "items",
    "event.Items": "items",
    "event.extra.order_number": "order.number",
    "event.extra.name": "order.number",
    "event.OrderId": "order.number",
}
_LOOKUPS = {
    "$first_name": "first_name",
    "$last_name": "last_name",
    "$email": "email",
    "$value": "(order.total | default(checkout.total))",
}
# Fields of a line in a list of products
_ITEM = {
    "title": "title", "name": "title", "product.title": "title", "ProductName": "title", "quantity": "quantity",
    "Quantity": "quantity", "price": "unit_price", "line_price": "unit_price", "ItemPrice": "unit_price",
    "variant_title": "variant", "variant.title": "variant", "product.variant.title": "variant",
    "product.images.0.src": "image_url", "ImageURL": "image_url", "image": "image_url",
}  # fmt: skip
_ITEMS = "(checkout['items'] or order['items'] or [])"
_FILTERS = {
    "title": "title", "upper": "upper", "lower": "lower", "capfirst": "capitalize", "striptags": "striptags",
    "length": "length", "first": "first", "last": "last", "trim": "trim", "safe": "", "force_escape": "e",
    "escape": "e", "floatformat": "", "urlencode": "urlencode",
}  # fmt: skip
_LINKS = {
    "unsubscribe_link": "unsubscribe_url",
    "manage_preferences_link": "preferences_url",
    "web_view_link": "browser_url",
    "web_view": "browser_url",
    "view_in_browser_link": "browser_url",
}
_BUTTONS = {
    "unsubscribe": ("unsubscribe_url", "Unsubscribe"),
    "manage_preferences": ("preferences_url", "Preferences"),
    "view_in_browser": ("browser_url", "View in browser"),
}
_OPERATORS = {"and", "or", "not", "in", "==", "!=", ">=", "<=", ">", "<", "(", ")"}


class _Unknown(Exception):
    pass


class _Translator:
    def __init__(self) -> None:
        self.unknown: list[str] = []
        self.pools: list[str] = []
        self.data: list[str] = []
        self.loops: list[str] = []
        # For every open {% if %} or {% for %}: whether it was understood
        self.open: list[tuple[str, bool]] = []

    def run(self, source: str) -> str:
        result = _TAG.sub(self.tag, source)
        # A tag that was never closed would make the whole mail unreadable
        for name, known in reversed(self.open):
            if known:
                result += f"{{% end{name} %}}"
            self.unknown.append(f"{{% {name} %}} without an end")
        return result

    def tag(self, match: re.Match[str]) -> str:
        whole = match[0]
        inner = html.unescape(whole[2:-2]).strip().strip("-").strip()
        if whole.startswith("{#"):
            return ""
        try:
            return f"{{{{ {self.value(inner)} }}}}" if whole.startswith("{{") else self.command(inner)
        except _Unknown:
            self.unknown.append(" ".join(html.unescape(whole).split())[:120])
            return ""

    # {% ... %}

    def command(self, inner: str) -> str:
        name, _, rest = inner.partition(" ")
        rest = rest.strip()
        if name in _LINKS:
            return f"{{{{ {_LINKS[name]} }}}}"
        if name in _BUTTONS:
            variable, fallback = _BUTTONS[name]
            text = re.match(_TEXT, rest)
            return f'<a href="{{{{ {variable} }}}}">{html.escape(text[0][1:-1] if text else fallback)}</a>'
        if name in ("current_year", "current_day", "current_month_name", "current_weekday", "today", "now"):
            if name == "current_year" or rest.strip("'\"") == "%Y":
                return "{{ year }}"
            if name in ("today", "now") and rest.strip("'\"") in ("", "%Y-%m-%d"):
                return "{{ today }}"
            raise _Unknown
        if name in ("coupon_code", "coupon_code_value"):
            pool = re.sub(r"[^A-Za-z0-9_]", "_", rest.strip("'\" "))
            if not pool:
                raise _Unknown
            self.pools.append(pool.upper())
            return f"{{{{ coupon.{pool.upper()} }}}}"
        if name == "currency_format":
            return f"{{{{ {self.value(rest)} | money(order.currency or checkout.currency) }}}}"
        if name == "if":
            return self.begin("if", lambda: self.condition(rest))
        if name in ("elif", "elsif"):
            return f"{{% elif {self.condition(rest)} %}}" if self.inside("if") else ""
        if name == "else":
            return "{% else %}" if self.open and self.open[-1][1] else ""
        if name == "for":
            return self.begin("for", lambda: self.loop(rest))
        if name in ("endif", "endfor"):
            if not self.open or self.open[-1][0] != name[3:]:
                raise _Unknown
            _, known = self.open.pop()
            if name == "endfor":
                self.loops.pop()
            return f"{{% {name} %}}" if known else ""
        raise _Unknown

    def inside(self, name: str) -> bool:
        return bool(self.open) and self.open[-1] == (name, True)

    def begin(self, name: str, content: Any) -> str:
        """An unknown condition is left out together with its end, so that the content stays visible."""
        if name == "for":
            self.loops.append("")
        try:
            result = f"{{% {name} {content()} %}}"
        except _Unknown:
            self.open.append((name, False))
            raise
        self.open.append((name, True))
        return result

    def loop(self, rest: str) -> str:
        match = re.fullmatch(rf"({_WORD})\s+in\s+(.+)", rest)
        if not match:
            raise _Unknown
        source = self.value(match[2])
        if source != _ITEMS:
            raise _Unknown
        self.loops[-1] = match[1]
        return f"{match[1]} in {_ITEMS}"

    def condition(self, text: str) -> str:
        parts = re.findall(
            rf"{_TEXT}|==|!=|>=|<=|[<>()]|[^\s()<>=!]+(?:\s*\|\s*{_WORD}(?::(?:{_TEXT}|[^\s()]+))?)*", text
        )
        if not parts:
            raise _Unknown
        result = []
        for part in parts:
            if part in _OPERATORS:
                result.append(part)
            elif part in ("True", "true", "False", "false", "None"):
                result.append(part.lower())
            else:
                result.append(self.value(part))
        return " ".join(result)

    # {{ ... }}

    def value(self, text: str) -> str:
        parts = re.findall(rf"(?:{_TEXT}|[^|'\"])+", text)
        if not parts:
            raise _Unknown
        base = self.name(parts[0].strip())
        for part in parts[1:]:
            name, _, argument = part.strip().partition(":")
            name, argument = name.strip(), argument.strip()
            if name in ("lookup", "safe_lookup"):
                base = self.lookup(parts[0].strip(), argument, base)
            elif name in ("default", "default_if_none"):
                base = f"{base} | default({self.literal(argument)})"
            elif name in _FILTERS:
                base = f"{base} | {_FILTERS[name]}" if _FILTERS[name] else base
            else:
                raise _Unknown
        if base == "?":
            raise _Unknown
        return base

    @staticmethod
    def literal(text: str) -> str:
        if re.fullmatch(_TEXT, text) and "\\" not in text or re.fullmatch(r"-?\d+(\.\d+)?", text):
            return text
        raise _Unknown

    def name(self, text: str) -> str:
        if re.fullmatch(rf"{_TEXT}|-?\d+(\.\d+)?", text):
            return self.literal(text)
        if text in _NAMES:
            return _ITEMS if _NAMES[text] == "items" else _NAMES[text]
        if text in ("person", "event", "item"):
            # Only together with a lookup
            return "?" if text not in self.loops else text
        parts = text.split(".")
        if parts[0] in self.loops and parts[0]:
            field = _ITEM.get(".".join(parts[1:]))
            if field is None:
                raise _Unknown
            return f"{parts[0]}.{field}"
        if len(parts) == 2 and parts[0] == "event" and re.fullmatch(_WORD, parts[1]):
            self.data.append(parts[1])
            return f"event.{parts[1]}"
        if len(parts) == 2 and parts[0] == "person" and re.fullmatch(_WORD, parts[1]):
            return f"properties.{parts[1]}"
        if parts[0] in ("forloop",) and parts[1:] == ["last"]:
            return "loop.last"
        if parts[0] in ("forloop",) and parts[1:] == ["first"]:
            return "loop.first"
        raise _Unknown

    def lookup(self, source: str, argument: str, base: str) -> str:
        key = argument[1:-1] if re.fullmatch(_TEXT, argument) else ""
        if not key or any(sign in key for sign in "'\"\\"):
            raise _Unknown
        if source == "person":
            return _LOOKUPS.get(key) if key in _LOOKUPS and key != "$value" else f"properties['{key}']"
        if source == "event" and f"event.{key}" in _NAMES:
            return self.name(f"event.{key}")
        if source == "event":
            if key == "$value":
                return _LOOKUPS[key]
            self.data.append(key)
            return f"event['{key}']"
        if source in self.loops and key in _ITEM:
            return f"{base}.{_ITEM[key]}"
        raise _Unknown


@dataclass(frozen=True)
class Translation:
    text: str
    # Tags without a counterpart. They were left out.
    unknown: list[str]
    # Names of the coupon pools, and of the values that the event of a flow has to deliver
    pools: list[str]
    data: list[str]


def translate(source: str | None) -> Translation:
    translator = _Translator()
    text = translator.run(source or "")
    return Translation(
        text, *(list(dict.fromkeys(found)) for found in (translator.unknown, translator.pools, translator.data))
    )
