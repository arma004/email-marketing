"""Turns the content of a mail into HTML and plain text.

A mail is a list of blocks or a piece of HTML, once per language. Both may contain variables such
as {{ first_name | default("there") }}. They are filled in a sandbox: a template can show values,
but it cannot reach into the program.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

import nh3
from jinja2 import ChainableUndefined, TemplateError
from jinja2.sandbox import ImmutableSandboxedEnvironment

from email_marketing.settings import Design

BLOCKS = {
    "heading", "text", "image", "button", "products", "coupon", "columns", "divider", "spacer", "social", "html",
}  # fmt: skip
INLINE = {"a", "b", "strong", "i", "em", "u", "s", "br", "span"}
RICH = INLINE | {"p", "ul", "ol", "li", "h2", "h3", "blockquote"}
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
MAX_OUTPUT = 1_000_000

_TAG = re.compile(r"({[{%#].*?[}%#]})", re.S)
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


class RenderError(Exception):
    """The mail contains a mistake. The message is shown to the author."""


@dataclass(frozen=True)
class Rendered:
    subject: str
    preheader: str
    html: str
    text: str


@dataclass(frozen=True)
class Look:
    """Everything the frame around a mail needs."""

    shop_name: str
    shop_url: str
    postal_address: str
    design: Design
    texts: dict[str, str] = field(default_factory=dict)


def _default(value: Any, fallback: Any = "") -> Any:
    """Like the filter of Jinja, but empty texts count as missing. That is what authors expect."""
    return fallback if value is None or value == "" or isinstance(value, ChainableUndefined) else value


def _money(value: Any, currency: str = "") -> str:
    try:
        number = f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return ""
    if currency == "EUR":
        return number.replace(",", " ").replace(".", ",").replace(" ", ".") + " €"
    return f"{number} {currency}".strip()


class _Sandbox(ImmutableSandboxedEnvironment):
    # Without this, {{ "a" * 10**9 }} would fill the memory
    intercepted_binops = frozenset(["*", "**"])

    def call_binop(self, context: Any, operator: str, left: Any, right: Any) -> Any:
        if operator == "**" or not all(isinstance(value, (int, float)) for value in (left, right)):
            raise RenderError("This calculation is not possible in a mail")
        return super().call_binop(context, operator, left, right)


def _environment(autoescape: bool) -> ImmutableSandboxedEnvironment:
    environment = _Sandbox(autoescape=autoescape, undefined=ChainableUndefined)
    environment.filters["default"] = environment.filters["d"] = _default
    environment.filters["money"] = _money
    environment.globals = {}
    return environment


_HTML, _TEXT = _environment(True), _environment(False)


def fill(source: str, values: dict[str, Any], as_html: bool = False) -> str:
    """Replaces the variables in a text."""
    if "{" not in source:
        return source
    try:
        result = (_HTML if as_html else _TEXT).from_string(source).render(values)
    except (TemplateError, TypeError, ValueError, ArithmeticError, LookupError, AttributeError) as error:
        raise RenderError(f"Mistake in a variable: {error}") from None
    if len(result) > MAX_OUTPUT:
        raise RenderError("The mail is too long")
    return result


def one_line(value: str) -> str:
    """For headers: a line break in a name must not start a new header."""
    return " ".join(value.split())


# Cleaning. Runs before the variables are filled in.


def clean(source: str, tags: set[str] = RICH) -> str:
    """Removes everything from a text block that does not belong into a mail."""
    kept: list[str] = []

    def keep(match: re.Match[str]) -> str:
        kept.append(html.unescape(match[1]))
        return f"\x02{len(kept) - 1}\x03".replace("\x02", "vrbl-").replace("\x03", "-lbrv")

    # Variables would be damaged by the cleaner, so they step aside for a moment
    result = nh3.clean(
        _TAG.sub(keep, source),
        tags=tags,
        attributes={"a": {"href"}, "span": {"style"}, "p": {"style"}},
        url_schemes={"https", "http", "mailto", "tel"},
        filter_style_properties={"color", "text-align", "font-weight", "font-style", "text-decoration", "font-size"},
        link_rel=None,
    )
    return re.sub(r"vrbl-(\d+)-lbrv", lambda match: kept[int(match[1])], result)


def color(value: Any, fallback: str) -> str:
    return value if isinstance(value, str) and _COLOR.fullmatch(value) else fallback


def number(value: Any, fallback: int, low: int, high: int) -> int:
    return min(max(value, low), high) if type(value) is int else fallback


def safe_url(value: str) -> str:
    """Only links that a mail may contain. Everything else becomes empty."""
    value = html.unescape(value).strip()
    return value if re.match(r"(https?://|mailto:|tel:)", value, re.I) else ""


# Blocks


class _Blocks:
    def __init__(self, look: Look, values: dict[str, Any], products: Callable[[dict[str, Any]], list[dict[str, Any]]]):
        self.look, self.values, self.products = look, values, products
        self.design = look.design
        self.side = "32px"

    def rich(self, source: Any, tags: set[str] = RICH) -> str:
        text = fill(clean(str(source or ""), tags), self.values, as_html=True)
        text = re.sub(r'(<a href=")([^"]*)(")', lambda m: m[1] + html.escape(safe_url(m[2])) + m[3], text)
        link = f"color:{self.design.primary_color};text-decoration:underline"
        text = re.sub(r"<a (?=href)", f'<a style="{link}" ', text)
        text = re.sub(r"<p(?: style=\"([^\"]*)\")?>", lambda m: f'<p style="margin:0 0 14px;{m[1] or ""}">', text)
        text = re.sub(r"<(ul|ol)>", r'<\1 style="margin:0 0 14px;padding-left:22px">', text)
        return text.replace("<li>", '<li style="margin:0 0 6px">')

    def plain(self, source: Any) -> str:
        return html.escape(fill(str(source or ""), self.values))

    def url(self, source: Any) -> str:
        return html.escape(safe_url(fill(str(source or ""), self.values)))

    def row(self, content: str, block: dict[str, Any], top: int = 0, bottom: int = 0, side: str | None = None) -> str:
        background = color(block.get("background"), "")
        side = self.side if side is None else side
        style = f"padding:{top}px {side} {bottom}px;" + (f"background-color:{background};" if background else "")
        align = block.get("align") if block.get("align") in ("left", "center", "right") else "left"
        return f'<tr><td class="cell" align="{align}" style="{style}text-align:{align}">{content}</td></tr>'

    def render(self, blocks: Any) -> str:
        if not isinstance(blocks, list):
            raise RenderError("The mail has no blocks")
        return "".join(self.block(block) for block in blocks)

    def block(self, block: Any) -> str:
        if not isinstance(block, dict) or block.get("type") not in BLOCKS:
            raise RenderError("The mail contains an unknown block")
        if block.get("if") and not self.shown(str(block["if"])):
            return ""
        return getattr(self, f"_{block['type']}")(block)

    def shown(self, name: str) -> bool:
        """A block can depend on one value, for example on a name being known."""
        value: Any = self.values
        for part in name.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return bool(value)

    def _heading(self, block: dict[str, Any]) -> str:
        size = number(block.get("size"), 28, 16, 48)
        style = f"margin:0;font-size:{size}px;line-height:1.25;font-weight:700;color:" + color(
            block.get("color"), self.design.text_color
        )
        return self.row(f'<h1 style="{style}">{self.rich(block.get("text"), INLINE)}</h1>', block, 24, 10)

    def _text(self, block: dict[str, Any]) -> str:
        size = number(block.get("size"), 16, 12, 24)
        style = f"font-size:{size}px;line-height:1.6;color:{color(block.get('color'), self.design.text_color)}"
        return self.row(f'<div style="{style}">{self.rich(block.get("text"))}</div>', block, 8, 2)

    def _image(self, block: dict[str, Any]) -> str:
        source = self.url(block.get("url"))
        if not source.startswith("https:"):
            return ""
        full = bool(block.get("full"))
        width = 600 if full else number(block.get("width"), 536, 20, 536)
        image = (
            f'<img src="{source}" alt="{self.plain(block.get("alt"))}" width="{width}" class="fluid"'
            f' style="display:block;width:100%;max-width:{width}px;height:auto;border:0;margin:0 auto;'
            f'border-radius:{0 if full else 8}px">'
        )
        link = self.url(block.get("link"))
        if link:
            image = f'<a href="{link}">{image}</a>'
        return self.row(image, {**block, "align": "center"}, *((0, 0, "0") if full else (12, 12)))

    def _button(self, block: dict[str, Any]) -> str:
        link = self.url(block.get("url"))
        if not link:
            return ""
        block = {"align": "center", **block}
        return self.row(self.button(link, self.plain(block.get("text")), block), block, 14, 18)

    def button(self, link: str, text: str, block: dict[str, Any], small: bool = False) -> str:
        fill_color = color(block.get("color"), self.design.primary_color)
        space, size = ("10px 18px", 14) if small else ("15px 30px", 16)
        return (
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="display:inline-table">'
            f'<tr><td bgcolor="{fill_color}" style="border-radius:8px;background-color:{fill_color}">'
            f'<a href="{link}" style="display:inline-block;padding:{space};font-size:{size}px;font-weight:600;'
            f'color:{contrast(fill_color)};text-decoration:none;border-radius:8px">{text}</a></td></tr></table>'
        )

    def _products(self, block: dict[str, Any]) -> str:
        items = self.products(block)[: number(block.get("count"), 3, 1, 12)]
        cells = []
        for item in items:
            url, image = self.url_value(item.get("url")), self.url_value(item.get("image_url"))
            picture = (
                f'<img src="{image}" alt="" width="250" class="fluid" style="display:block;width:100%;'
                'max-width:250px;height:auto;border:0;border-radius:8px;margin:0 auto 10px">'
                if image.startswith("https:")
                else ""
            )
            price = html.escape(_money(item.get("price"), item.get("currency") or "")) if item.get("price") else ""
            note = f"{item['quantity']} × " if item.get("quantity") else ""
            title = (
                f'<div style="font-size:15px;line-height:1.4;font-weight:600;color:{self.design.text_color}">'
                f"{html.escape(note + str(item.get('title') or ''))}</div>"
                + (f'<div style="font-size:15px;padding-top:4px;color:#4b5563">{price}</div>' if price else "")
            )
            content = picture + title
            if url:
                content = f'<a href="{url}" style="text-decoration:none;color:inherit">{content}</a>'
                if block.get("button"):
                    label = self.plain(block["button"])
                    content += f'<div style="padding-top:10px">{self.button(url, label, block, small=True)}</div>'
            cells.append(content)
        return "".join(
            self.pair(cells[start : start + 2], block, center=True) for start in range(0, len(cells), 2)
        )

    @staticmethod
    def url_value(value: Any) -> str:
        return html.escape(safe_url(str(value or "")))

    def pair(self, cells: list[str], block: dict[str, Any], center: bool = False) -> str:
        """Two cells next to each other, below each other on a phone."""
        align = "center" if center else "left"
        columns = "".join(
            f'<td class="stack" width="{100 // len(cells)}%" valign="top" align="{align}"'
            f' style="padding:10px;text-align:{align}">{cell}</td>'
            for cell in cells
        )
        table = (
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            f"<tr>{columns}</tr></table>"
        )
        return self.row(table, block, 8, 8, "22px" if self.side != "0" else "0")

    def _columns(self, block: dict[str, Any]) -> str:
        cells = []
        for side in (block.get("left"), block.get("right")):
            inner = side if isinstance(side, list) else []
            if any(isinstance(entry, dict) and entry.get("type") in ("columns", "products") for entry in inner):
                raise RenderError("Columns cannot contain columns or products")
            self.side = "0"
            content = self.render(inner)
            self.side = "32px"
            cells.append(
                '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
                f"{content}</table>"
            )
        return self.pair(cells, block)

    def _coupon(self, block: dict[str, Any]) -> str:
        code = self.plain(block.get("code"))
        if not code.strip():
            return ""
        main = self.design.primary_color
        content = (
            f'<div style="display:inline-block;border:2px dashed {main};border-radius:8px;padding:14px 28px;'
            f"font-size:22px;letter-spacing:2px;font-weight:700;color:{main};font-family:Menlo,Consolas,monospace"
            f'">{code}</div>'
        )
        if block.get("note"):
            content += f'<div style="font-size:13px;color:#6b7280;padding-top:8px">{self.plain(block["note"])}</div>'
        return self.row(content, {**block, "align": "center"}, 14, 14)

    def _divider(self, block: dict[str, Any]) -> str:
        line = color(block.get("color"), "#e5e7eb")
        rule = f'<div style="border-top:1px solid {line};font-size:0;line-height:0">&nbsp;</div>'
        return self.row(rule, block, 14, 14)

    def _spacer(self, block: dict[str, Any]) -> str:
        height = number(block.get("height"), 24, 4, 120)
        return self.row(f'<div style="height:{height}px;line-height:{height}px;font-size:0">&nbsp;</div>', block)

    def _social(self, block: dict[str, Any]) -> str:
        links = []
        for entry in block.get("links") or []:
            url = self.url(entry.get("url")) if isinstance(entry, dict) else ""
            if url:
                style = f"color:{self.design.primary_color};font-size:14px;font-weight:600;text-decoration:none"
                links.append(f'<a href="{url}" style="{style}">{self.plain(entry.get("name"))}</a>')
        joined = '<span style="color:#d1d5db">&nbsp;&nbsp;|&nbsp;&nbsp;</span>'.join(links)
        return self.row(joined, {**block, "align": "center"}, 14, 14) if links else ""

    def _html(self, block: dict[str, Any]) -> str:
        return self.row(fill(str(block.get("html") or ""), self.values, as_html=True), block, 8, 8)


def contrast(background: str) -> str:
    """Black or white, whichever is easier to read on the colour."""
    parts = [int(background[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4 for part in parts]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    return "#ffffff" if 1.05 / (luminance + 0.05) >= (luminance + 0.05) / 0.05 else "#111827"


# The whole mail


def footer(look: Look, values: dict[str, Any], marketing: bool) -> str:
    texts = look.texts
    link = "color:#6b7280;text-decoration:underline"
    parts = []
    if marketing:
        parts.append(html.escape(texts["reason"]))
        parts.append(
            f'<a href="{html.escape(values["unsubscribe_url"])}" style="{link}">{html.escape(texts["unsubscribe"])}</a>'
            f' &nbsp;·&nbsp; <a href="{html.escape(values["preferences_url"])}" style="{link}">'
            f"{html.escape(texts['preferences'])}</a>"
        )
    parts.append(html.escape(look.postal_address))
    return "<br>".join(parts)


def render(
    kind: str,
    content: dict[str, Any],
    language: str,
    values: dict[str, Any],
    look: Look,
    marketing: bool = True,
    products: Callable[[dict[str, Any]], list[dict[str, Any]]] = lambda block: [],
) -> Rendered:
    """Renders one language of a mail. Marketing mails always get a way to unsubscribe."""
    subject = one_line(fill(str(content.get("subject") or ""), values))
    preheader = one_line(fill(str(content.get("preheader") or ""), values))
    if not subject:
        raise RenderError("The mail has no subject")
    if kind == "html":
        body = fill(str(content.get("html") or ""), values, as_html=True)
        if marketing and values["unsubscribe_url"] not in html.unescape(body):
            block = (
                f'<div style="padding:24px;text-align:center;font:13px/1.6 {html.escape(FONT)};color:#6b7280">'
                f"{footer(look, values, marketing)}</div>"
            )
            start = body.lower().rfind("</body>")
            body = body[:start] + block + body[start:] if start >= 0 else body + block
    else:
        inner = _Blocks(look, values, products).render(content.get("blocks"))
        body = _frame(inner, preheader, language, look, values, marketing)
    text = str(content.get("text") or "")
    text = fill(text, values) if text.strip() else to_text(body)
    if marketing and values["unsubscribe_url"] not in text:
        text += f"\n\n--\n{look.texts['unsubscribe']}: {values['unsubscribe_url']}\n{look.postal_address}\n"
    return Rendered(subject, preheader, body, text)


def _frame(inner: str, preheader: str, language: str, look: Look, values: dict[str, Any], marketing: bool) -> str:
    design = look.design
    name, home = html.escape(look.shop_name), html.escape(look.shop_url)
    if design.logo_url:
        top = (
            f'<img src="{html.escape(design.logo_url)}" alt="{name}" height="44"'
            ' style="display:block;height:44px;width:auto;max-width:260px;border:0;margin:0 auto">'
        )
    else:
        top = f'<span style="font-size:20px;font-weight:700;color:{design.text_color}">{name}</span>'
    # The invisible characters keep the mail program from showing the first words of the mail as well
    hidden = html.escape(preheader) + "&#847;&zwnj;&nbsp;" * 60 if preheader else ""
    return f"""<!DOCTYPE html>
<html lang="{html.escape(language)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{name}</title>
<style>
@media (max-width: 620px) {{
  .frame {{ width: 100% !important; border-radius: 0 !important; }}
  .outer {{ padding: 0 !important; }}
  .cell {{ padding-left: 20px !important; padding-right: 20px !important; }}
  .stack {{ display: block !important; width: 100% !important; box-sizing: border-box; }}
  .stack .cell {{ padding-left: 0 !important; padding-right: 0 !important; }}
  .fluid {{ max-width: 100% !important; }}
}}
</style>
</head>
<body style="margin:0;padding:0;background-color:{design.background_color};font-family:{html.escape(FONT)}">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all">{hidden}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{design.background_color}">
<tr><td class="outer" align="center" style="padding:28px 12px">
<table role="presentation" class="frame" width="600" cellpadding="0" cellspacing="0" border="0" bgcolor="#ffffff" \
style="width:600px;max-width:100%;background-color:#ffffff;border-radius:12px;overflow:hidden">
<tr><td align="center" style="padding:26px 32px 14px"><a href="{home}" style="text-decoration:none">{top}</a></td></tr>
{inner}
<tr><td style="height:24px;line-height:24px;font-size:0">&nbsp;</td></tr>
</table>
<table role="presentation" class="frame" width="600" cellpadding="0" cellspacing="0" border="0" \
style="width:600px;max-width:100%">
<tr><td class="cell" align="center" style="padding:22px 32px;font-size:13px;line-height:1.8;color:#6b7280">
{footer(look, values, marketing)}
</td></tr></table>
</td></tr></table>
</body>
</html>"""


class _Text(HTMLParser):
    """HTML to readable plain text, with the addresses of the links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[tuple[str, int]] = []
        self.silent = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag in ("style", "title", "script", "head") or "display:none" in (values.get("style") or ""):
            self.silent += 1
        elif self.silent and tag == "div":
            self.silent += 1
        elif tag == "a":
            self.links.append((values.get("href") or "", len(self.parts)))
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "br":
            self.parts.append("\n")
        elif tag in ("p", "tr", "h1", "h2", "h3", "table", "div"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("style", "title", "script", "head") or (tag == "div" and self.silent):
            self.silent = max(0, self.silent - 1)
        elif tag == "a" and self.links:
            url, start = self.links.pop()
            words = "".join(self.parts[start:]).strip()
            if url.startswith("http") and words and url != words:
                self.parts.append(f" ({url})")
        elif tag in ("p", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.silent:
            self.parts.append(re.sub(r"\s+", " ", data))


def to_text(source: str) -> str:
    parser = _Text()
    parser.feed(source)
    text = "".join(parser.parts).replace("\u034f", "").replace("\u200c", "").replace("\xa0", " ")
    lines = [line.strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def rewrite_links(source: str, change: Callable[[str], str]) -> str:
    """Changes every web address in links, for counting clicks."""

    def replace(match: re.Match[str]) -> str:
        url = html.unescape(match[3]).strip()
        return f'{match[1]}"{html.escape(change(url))}"' if re.match(r"https?://", url, re.I) else match[0]

    return re.sub(r"""(<a\b[^>]*?\bhref\s*=\s*)(["'])(.*?)\2""", replace, source, flags=re.I | re.S)

