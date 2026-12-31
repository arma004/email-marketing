"""The administration. Every page needs a login, every change needs the role editor or admin."""

from __future__ import annotations

import csv
import io
import json
import re
import secrets
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import segno
from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for
from markupsafe import Markup

from email_marketing import (
    campaigns,
    contacts,
    events,
    flows,
    health,
    mails,
    pictures,
    presets,
    privacy,
    queue,
    render,
    reports,
    segments,
    signup,
    worker,
)
from email_marketing.campaigns import CampaignError
from email_marketing.database import execute, from_json, insert, now, row, rows, update
from email_marketing.flows import FlowError
from email_marketing.render import RenderError
from email_marketing.segments import SegmentError
from email_marketing.tokens import TokenError
from email_marketing.web import RateLimit, auth, db, secure_cookies, visitor
from email_marketing.web.auth import AuthError
from email_marketing.web.german import GERMAN
from email_marketing.web.remarks import in_german

pages = Blueprint("admin", __name__)

COOKIE = "admin_session"
OPEN = {"admin.login", "admin.do_login", "admin.invitation", "admin.accept_invitation"}
PER_PAGE = 50
PREVIEW_POLICY = (
    "default-src 'none'; img-src https: http: data: 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'; sandbox"
)

tries_by_visitor = RateLimit(20, 900)
tries_by_account = RateLimit(8, 900)

# Rendered previews wait here for a moment, because a preview needs its own strict page
_previews: OrderedDict[str, tuple[int, str]] = OrderedDict()


# Frame


def tr(text: str, **values: Any) -> str:
    """The text in the language of the user."""
    if g.get("lang") == "de":
        text = GERMAN.get(text, text)
    return text.format(**values) if values else text


def local(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(g.settings.shop.timezone))


def show_time(moment: datetime | None) -> str:
    here = local(moment)
    if here is None:
        return "–"
    return here.strftime("%d.%m.%Y %H:%M" if g.lang == "de" else "%d %b %Y, %H:%M")


def show_number(value: Any) -> str:
    text = f"{int(value or 0):,}"
    return text.replace(",", ".") if g.lang == "de" else text


def show_rate(value: float) -> str:
    text = f"{value * 100:.1f} %"
    return text.replace(".", ",") if g.lang == "de" else text


def show_money(values: dict[str, Any]) -> str:
    entries = sorted(values.items()) or [("EUR", 0)]
    return " + ".join(render._money(amount, currency) for currency, amount in entries)


@pages.app_context_processor
def tools() -> dict[str, Any]:
    if not request.path.startswith("/admin"):
        return {}
    return {
        "_": tr,
        "csrf": lambda: Markup('<input type="hidden" name="csrf" value="{}">').format(g.user["csrf"]),
        "time": show_time,
        "number": show_number,
        "rate": show_rate,
        "money": show_money,
        "user": g.get("user"),
        "lang": g.get("lang", "en"),
        "remark": lambda text: in_german(text) if g.lang == "de" else text,
        "may": lambda role: bool(g.get("user")) and auth.ROLES.index(g.user["role"]) >= auth.ROLES.index(role),
        "script_words": GERMAN if g.get("lang") == "de" else {},
        "settings": g.settings,
    }


def show(name: str, **values: Any) -> str:
    return render_template(f"admin/{name}.html", **values)


def error_page(code: int) -> str:
    g.setdefault("lang", _browser_language())
    return show("error", code=code)


def _browser_language() -> str:
    return request.accept_languages.best_match(["en", "de"]) or "en"


@pages.before_request
def guard() -> Any:
    g.lang = _browser_language()
    g.user = None
    token = request.cookies.get(COOKIE, "")
    if token:
        g.user = auth.session(db(), token)
    if g.user:
        g.lang = g.user["language"]
    if request.endpoint == "admin.upload":
        request.max_content_length = 5 * 1024 * 1024
    if request.method not in ("GET", "HEAD"):
        _check_origin()
    if request.endpoint in OPEN:
        return None
    if g.user is None:
        if request.method != "GET":
            abort(401)
        return redirect(url_for("admin.login", next=request.full_path.rstrip("?")))
    if request.method not in ("GET", "HEAD"):
        given = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
        if not secrets.compare_digest(given.encode(), g.user["csrf"].encode()):
            abort(403)
        own = {"admin.logout", "admin.save_account", "admin.save_password", "admin.start_totp", "admin.save_totp"}
        if request.endpoint not in own | {"admin.preview", "admin.count_segment"} and g.user["role"] == "viewer":
            abort(403)
    return None


def _check_origin() -> None:
    """A change may only come from a page of the tool itself."""
    site = request.headers.get("Sec-Fetch-Site")
    if site and site not in ("same-origin", "none"):
        abort(403)
    origin = request.headers.get("Origin")
    if origin and origin != "null" and urlsplit(origin).netloc != request.host:
        abort(403)


def only(role: str) -> None:
    if auth.ROLES.index(g.user["role"]) < auth.ROLES.index(role):
        abort(403)


def note(action: str, target: Any = None) -> None:
    """Writes the change into the log. Without content and without data of contacts."""
    insert(db(), "audit_log", user_email=g.user["email"], action=action, target=str(target)[:191] if target else None)


def done(text: str, endpoint: str, **values: Any) -> Any:
    db().commit()
    flash(text, "good")
    return redirect(url_for(endpoint, **values))


def failed(text: str, endpoint: str, **values: Any) -> Any:
    db().rollback()
    flash(text, "bad")
    return redirect(url_for(endpoint, **values))


def get(table: str, number: int) -> dict[str, Any]:
    found = row(db(), f"SELECT * FROM {table} WHERE id = %s", number)
    if found is None:
        abort(404)
    return found


def body() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


def name_of(value: Any) -> str:
    return " ".join(str(value or "").split())[:191]


# Login


def _cookie(response: Response, token: str) -> Response:
    if token:
        response.set_cookie(
            COOKIE, token, max_age=int(auth.LONGEST.total_seconds()), httponly=True, samesite="Lax", path="/admin",
            secure=secure_cookies(),
        )  # fmt: skip
    else:
        response.delete_cookie(COOKIE, path="/admin")
    return response


@pages.get("/login")
def login() -> Any:
    if g.user:
        return redirect(url_for("admin.dashboard"))
    return show("login", email="", need_code=False)


@pages.post("/login")
def do_login() -> Any:
    email = request.form.get("email", "").strip().lower()[:254]
    if not tries_by_visitor.allow(visitor()) or not tries_by_account.allow(email):
        flash(tr("Too many tries. Please wait 15 minutes."), "bad")
        return show("login", email=email, need_code=False), 429
    code = request.form.get("code", "")
    user, need_code = auth.login(db(), email, request.form.get("password", ""), code)
    if user is None:
        if not need_code:
            flash(tr("The address or the password is wrong."), "bad")
        elif code:
            flash(tr("The code is wrong or was used already."), "bad")
        return show("login", email=email, need_code=need_code), 401 if not need_code or code else 200
    tries_by_account.forget(email)
    token = auth.start_session(db(), user["id"])
    g.user = user
    note("login")
    db().commit()
    target = request.form.get("next", "")
    # Only pages of the administration, never another website
    if not re.fullmatch(r"/admin(/[A-Za-z0-9/_?=&%.-]*)?", target) or "//" in target:
        target = url_for("admin.dashboard")
    return _cookie(redirect(target), token)  # type: ignore[arg-type]


@pages.post("/logout")
def logout() -> Any:
    execute(db(), "DELETE FROM sessions WHERE token_hash = %s", g.user["token_hash"])
    db().commit()
    return _cookie(redirect(url_for("admin.login")), "")  # type: ignore[arg-type]


@pages.get("/invitation/<token>")
def invitation(token: str) -> Any:
    try:
        return show("invitation", person=auth.invited(db(), token))
    except TokenError:
        return show("error", code=410), 410


@pages.post("/invitation/<token>")
def accept_invitation(token: str) -> Any:
    try:
        person = auth.invited(db(), token)
    except TokenError:
        return show("error", code=410), 410
    password = request.form.get("password", "")
    try:
        if password != request.form.get("again", ""):
            raise AuthError("The two passwords are different")
        auth.check_new_password(password, person["email"])
    except AuthError as error:
        flash(tr(str(error)), "bad")
        return show("invitation", person=person), 400
    auth.set_password(db(), person["id"], password)
    update(db(), "users", person["id"], language=g.lang)
    return done(tr("Your password is saved. Please log in."), "admin.login")


# Dashboard


@pages.get("/")
def dashboard() -> str:
    days = 90 if request.args.get("days") == "90" else 30
    numbers = reports.overview(db(), days)
    people = contacts.counts(db(), g.settings.consent.require_double_opt_in)
    recent = rows(
        db(),
        "SELECT id, name, started_at FROM campaigns WHERE state IN ('sent', 'sending')"
        " ORDER BY started_at DESC LIMIT 5",
    )
    for campaign in recent:
        campaign["numbers"] = reports.messages(db(), "m.campaign_id = %s", campaign["id"])
    live = rows(db(), "SELECT id, name FROM flows WHERE state = 'live' ORDER BY name")
    since = now() - timedelta(days=days)
    for flow in live:
        flow["numbers"] = reports.messages(db(), "m.flow_id = %s AND m.sent_at >= %s", flow["id"], since)
    return show(
        "dashboard",
        days=days,
        report=numbers,
        people=people,
        recent=recent,
        live=live,
        state=health.state(db(), g.settings),
    )


# Mails


@pages.get("/mails")
def mail_list() -> str:
    found = rows(
        db(),
        "SELECT m.id, m.name, m.kind, m.updated_at, m.notes, m.content,"
        " (SELECT COUNT(*) FROM campaigns c WHERE m.id IN (c.mail_id, c.mail_b_id)) AS campaigns"
        " FROM mails m ORDER BY m.updated_at DESC LIMIT 500",
    )
    for mail in found:
        content = from_json(mail.pop("content"))
        mail["languages"] = sorted(content)
        first = content.get(g.settings.shop.default_language) or next(iter(content.values()), {})
        mail["subject"] = first.get("subject", "")
    return show("mails", mails=found)


@pages.post("/mails")
def create_mail() -> Any:
    kind = "html" if request.form.get("kind") == "html" else "blocks"
    empty: dict[str, Any] = {"subject": "", "preheader": ""}
    empty |= (
        {"html": ""} if kind == "html" else {"blocks": [{"type": "heading", "text": ""}, {"type": "text", "text": ""}]}
    )
    name = name_of(request.form.get("name")) or tr("New mail")
    number = mails.create(db(), name, {g.settings.shop.default_language: empty}, kind)
    note("mail created", name)
    db().commit()
    return redirect(url_for("admin.edit_mail", number=number))


@pages.get("/mails/<int:number>")
def edit_mail(number: int) -> str:
    mail = get("mails", number)
    pools = rows(db(), "SELECT DISTINCT pool FROM coupons ORDER BY pool")
    goods = rows(db(), "SELECT external_id AS id, title FROM products WHERE active = 1 ORDER BY title LIMIT 500")
    data = {
        "id": mail["id"],
        "kind": mail["kind"],
        "content": from_json(mail["content"]),
        "languages": list(dict.fromkeys([g.settings.shop.default_language, *g.settings.shop.languages])),
        "pools": [entry["pool"] for entry in pools],
        "products": goods,
        "canSave": g.user["role"] != "viewer",
    }
    return show("mail", mail=mail, data=data)


def _content(kind: str, data: Any) -> dict[str, Any]:
    """Takes only the known parts of a mail."""
    if not isinstance(data, dict) or not 0 < len(data) <= 20:
        abort(400)
    result = {}
    for language, part in data.items():
        if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?", language) or not isinstance(part, dict):
            abort(400)
        result[language] = {name: str(part.get(name) or "")[:1000] for name in ("subject", "preheader")}
        if kind == "html":
            result[language]["html"] = str(part.get("html") or "")
            result[language]["text"] = str(part.get("text") or "")
        else:
            blocks = part.get("blocks")
            if not isinstance(blocks, list) or len(blocks) > 100:
                abort(400)
            result[language]["blocks"] = blocks
    return result


@pages.put("/mails/<int:number>")
def save_mail(number: int) -> Any:
    mail, data = get("mails", number), body()
    content = _content(mail["kind"], data.get("content"))
    update(db(), "mails", number, name=name_of(data.get("name")) or mail["name"], content=content, updated_at=now())
    note("mail saved", mail["name"])
    db().commit()
    try:
        for language in content:
            mails.build(
                db(), g.settings, mail["kind"], content, mails.SAMPLE_CONTACT, SAMPLE_CONTEXT, language=language
            )
    except RenderError as error:
        return {"saved": True, "problem": f"{language}: {error}"}
    return {"saved": True}


SAMPLE_CONTEXT = {
    "order": {"number": "#1001", "total": "24.90", "currency": "EUR", "items": []},
    "checkout": {"url": "https://shop.example.com/checkout", "total": "24.90", "currency": "EUR"},
    "event": {},
}


def _sample_context() -> dict[str, Any]:
    """A real product looks better in a preview than an invented one."""
    goods = rows(db(), "SELECT external_id, title, price, currency FROM products WHERE active = 1 ORDER BY id LIMIT 2")
    items = [
        {"title": p["title"], "quantity": 1, "unit_price": str(p["price"] or 0), "product_id": p["external_id"]}
        for p in goods
    ]
    context = {name: dict(value) for name, value in SAMPLE_CONTEXT.items()}
    context["order"]["items"] = context["checkout"]["items"] = items
    return context


@pages.post("/preview")
def preview() -> Any:
    data = body()
    kind = "html" if data.get("kind") == "html" else "blocks"
    content = _content(kind, data.get("content"))
    try:
        _, result = mails.build(
            db(), g.settings, kind, content, mails.SAMPLE_CONTACT, _sample_context(), language=data.get("language")
        )
    except RenderError as error:
        return {"problem": str(error)}
    key = secrets.token_urlsafe(16)
    _previews[key] = (g.user["id"], result.html)
    while len(_previews) > 100:
        _previews.popitem(last=False)
    url = url_for("admin.show_preview", key=key)
    return {"url": url, "subject": result.subject, "preheader": result.preheader, "text": result.text}


@pages.get("/preview/<key>")
def show_preview(key: str) -> Response:
    owner, content = _previews.get(key, (0, ""))
    if owner != g.user["id"]:
        abort(404)
    return Response(content, headers={"Content-Security-Policy": PREVIEW_POLICY})


@pages.post("/mails/<int:number>/copy")
def copy_mail(number: int) -> Any:
    mail = get("mails", number)
    copy = insert(db(), "mails", name=f"{mail['name']} (2)"[:191], kind=mail["kind"], content=mail["content"])
    note("mail copied", mail["name"])
    return done(tr("Copied."), "admin.edit_mail", number=copy)


@pages.post("/checked/<table>/<int:number>")
def checked(table: str, number: int) -> Any:
    """Somebody looked at the remarks of an import."""
    page = {"mails": "admin.edit_mail", "segments": "admin.edit_segment", "flows": "admin.edit_flow"}.get(table)
    if page is None:
        abort(404)
    entry = get(table, number)
    execute(db(), f"UPDATE {table} SET notes = NULL WHERE id = %s", number)
    note("import checked", entry["name"])
    return done(tr("Saved."), page, number=number)


@pages.post("/mails/<int:number>/delete")
def delete_mail(number: int) -> Any:
    mail = get("mails", number)
    if row(
        db(),
        "SELECT 1 FROM campaigns WHERE %s IN (mail_id, mail_b_id) AND state IN ('scheduled', 'sending')",
        number,
    ) or any(
        number in (step.get("mail_id"), step.get("mail_b_id"))
        for flow in rows(db(), "SELECT definition FROM flows")
        for step, _ in flows._index(from_json(flow["definition"]).get("steps") or []).values()
    ):
        return failed(tr("This mail is still used by a campaign or a flow."), "admin.mail_list")
    execute(db(), "DELETE FROM mails WHERE id = %s", number)
    note("mail deleted", mail["name"])
    return done(tr("Deleted."), "admin.mail_list")


@pages.post("/mails/<int:number>/test")
def test_mail(number: int) -> Any:
    """Sends a mail to the address of the user, or to one of the test recipients from the settings."""
    mail, data = get("mails", number), body()
    email = str(data.get("email") or g.user["email"]).strip().lower()
    if email != g.user["email"] and email not in {entry.lower() for entry in g.settings.sending.test_recipients}:
        return {"problem": tr("A test can only go to you or to the test recipients from the settings.")}
    contact = contacts.save(db(), email)
    version = mails.snapshot(db(), number)
    key = f"test:{secrets.token_hex(8)}"
    language = str(data.get("language") or "")[:20] or None
    queue.enqueue(db(), contact, key, "test", version, context=_sample_context(), language=language)
    note("test mail", mail["name"])
    db().commit()
    if g.settings.sending.test_mode and email not in {entry.lower() for entry in g.settings.sending.test_recipients}:
        return {"problem": tr("Test mode is on and your address is not in test_recipients. The mail will be skipped.")}
    return {"text": tr("The mail is on its way to {email}.", email=email)}


@pages.post("/upload")
def upload() -> Any:
    file = request.files.get("file")
    content = file.read() if file else b""
    name = pictures.save(content)
    if name is None:
        return {"problem": tr("Only PNG, JPG, GIF and WebP pictures are possible.")}, 400
    return {"url": f"{g.settings.web.public_url}/media/{name}"}


# Segments and lists


@pages.get("/segments")
def segment_list() -> str:
    found = rows(db(), "SELECT * FROM segments ORDER BY name")
    for segment in found:
        try:
            double = g.settings.consent.require_double_opt_in
            segment["numbers"] = segments.count(db(), from_json(segment["definition"]), double)
        except SegmentError as error:
            segment["problem"] = str(error)
    lists = rows(
        db(),
        "SELECT l.*, (SELECT COUNT(*) FROM list_members m WHERE m.list_id = l.id) AS members"
        " FROM lists l ORDER BY l.name",
    )
    used = {segment["name"] for segment in found}
    ideas = {name: preset for name, preset in segments.PRESETS.items() if not {name, tr(name)} & used}
    return show("segments", segments=found, lists=lists, ideas=ideas)


@pages.post("/segments")
def create_segment() -> Any:
    preset = segments.PRESETS.get(request.form.get("preset", ""))
    name = tr(request.form["preset"]) if preset else name_of(request.form.get("name")) or tr("New segment")
    definition = preset["definition"] if preset else {"match": "all", "groups": []}
    number = insert(db(), "segments", name=name, definition=definition)
    note("segment created", name)
    db().commit()
    return redirect(url_for("admin.edit_segment", number=number))


def _choices() -> dict[str, Any]:
    """What the rule editor can offer."""
    kinds = {entry["type"] for entry in rows(db(), "SELECT DISTINCT type FROM events LIMIT 300")}
    keys = rows(db(), "SELECT properties FROM contacts WHERE properties IS NOT NULL ORDER BY id DESC LIMIT 300")
    return {
        "events": sorted(kinds | set(events.KNOWN)),
        "lists": rows(db(), "SELECT id, name FROM lists ORDER BY name"),
        "segments": rows(db(), "SELECT id, name FROM segments ORDER BY name"),
        "mails": rows(db(), "SELECT id, name FROM mails ORDER BY name"),
        "properties": sorted({key for entry in keys for key in from_json(entry["properties"])})[:200],
        "canSave": g.user["role"] != "viewer",
    }


@pages.get("/segments/<int:number>")
def edit_segment(number: int) -> str:
    segment = get("segments", number)
    definition = from_json(segment["definition"])
    people = []
    try:
        people = segments.members(db(), definition, g.settings.consent.require_double_opt_in, 20)
    except SegmentError as error:
        flash(str(error), "bad")
    data = {"id": number, "definition": definition, **_choices()}
    return show("segment", segment=segment, data=data, people=people)


@pages.post("/segments/count")
def count_segment() -> Any:
    try:
        return segments.count(db(), body().get("definition"), g.settings.consent.require_double_opt_in)
    except SegmentError as error:
        return {"problem": tr(str(error))}


@pages.put("/segments/<int:number>")
def save_segment(number: int) -> Any:
    segment, data = get("segments", number), body()
    try:
        segments.compile_definition(data.get("definition"))
    except SegmentError as error:
        return {"problem": tr(str(error))}
    changes = {"name": name_of(data.get("name")) or segment["name"], "definition": data["definition"]}
    update(db(), "segments", number, updated_at=now(), **changes)
    note("segment saved", changes["name"])
    db().commit()
    return {"saved": True}


@pages.post("/segments/<int:number>/delete")
def delete_segment(number: int) -> Any:
    segment = get("segments", number)
    if _is_used("segment", number):
        return failed(tr("This segment is still used by a campaign or a flow."), "admin.segment_list")
    execute(db(), "DELETE FROM segments WHERE id = %s", number)
    note("segment deleted", segment["name"])
    return done(tr("Deleted."), "admin.segment_list")


def _is_used(kind: str, number: int) -> bool:
    for campaign in rows(db(), "SELECT audience FROM campaigns WHERE state IN ('draft', 'scheduled')"):
        audience = from_json(campaign["audience"])
        if {"type": kind, "id": number} in [*audience.get("include", []), *audience.get("exclude", [])]:
            return True
    text = f'"{kind}_id": {number}'
    for flow in rows(db(), "SELECT definition FROM flows"):
        if re.search(rf"{text}\b", json.dumps(from_json(flow["definition"]))):
            return True
    return False


@pages.post("/lists")
def create_list() -> Any:
    name = name_of(request.form.get("name"))
    if not name:
        return failed(tr("Please enter a name."), "admin.segment_list")
    insert(db(), "lists", name=name)
    note("list created", name)
    return done(tr("Saved."), "admin.segment_list")


@pages.post("/lists/<int:number>/delete")
def delete_list(number: int) -> Any:
    entry = get("lists", number)
    if _is_used("list", number):
        return failed(tr("This list is still used by a campaign or a flow."), "admin.segment_list")
    execute(db(), "DELETE FROM lists WHERE id = %s", number)
    note("list deleted", entry["name"])
    return done(tr("Deleted. The contacts are still there."), "admin.segment_list")


# Campaigns


@pages.get("/campaigns")
def campaign_list() -> str:
    found = rows(
        db(),
        "SELECT id, name, state, scheduled_at, started_at, created_at, source FROM campaigns"
        " ORDER BY COALESCE(started_at, scheduled_at, created_at) DESC LIMIT 300",
    )
    for campaign in found:
        if campaign["state"] in ("sending", "sent", "cancelled"):
            campaign["numbers"] = reports.messages(db(), "m.campaign_id = %s", campaign["id"])
    return show("campaigns", campaigns=found)


@pages.post("/campaigns")
def create_campaign() -> Any:
    name = name_of(request.form.get("name")) or tr("New campaign")
    number = insert(db(), "campaigns", name=name, audience={"include": [], "exclude": []})
    note("campaign created", name)
    db().commit()
    return redirect(url_for("admin.campaign", number=number))


@pages.get("/campaigns/<int:number>")
def campaign(number: int) -> str:
    entry = get("campaigns", number)
    names = {m["id"]: m["name"] for m in rows(db(), "SELECT id, name FROM mails ORDER BY name")}
    audience = from_json(entry["audience"])
    if entry["state"] != "draft":
        return show(
            "campaign_report",
            campaign=entry,
            mails=names,
            report=reports.campaign(db(), number),
            old=reports.archive(db(), entry) if entry["state"] == "archived" else None,
            groups=_groups(audience),
        )
    ready, problem = 0, ""
    try:
        ready = campaigns.check(db(), g.settings, entry)
    except CampaignError as error:
        problem = str(error)
    return show("campaign", campaign=entry, mails=names, audience=audience, ready=ready, problem=problem, **_people())


def _people() -> dict[str, Any]:
    return {
        "lists": rows(db(), "SELECT id, name FROM lists ORDER BY name"),
        "segments": rows(db(), "SELECT id, name FROM segments ORDER BY name"),
    }


def _groups(audience: dict[str, Any]) -> dict[str, list[str]]:
    result = {}
    for side in ("include", "exclude"):
        result[side] = []
        for entry in audience.get(side) or []:
            if entry["type"] == "all":
                result[side].append(tr("Everybody who may be mailed"))
                continue
            table = "lists" if entry["type"] == "list" else "segments"
            found = row(db(), f"SELECT name FROM {table} WHERE id = %s", entry["id"])
            result[side].append(found["name"] if found else tr("deleted"))
    return result


@pages.post("/campaigns/<int:number>")
def save_campaign(number: int) -> Any:
    entry, form = get("campaigns", number), request.form
    if entry["state"] != "draft":
        abort(409)
    audience: dict[str, list[dict[str, Any]]] = {"include": [], "exclude": []}
    for side, chosen in audience.items():
        for value in form.getlist(side):
            kind, _, text = value.partition(":")
            if kind == "all" and side == "include":
                chosen.append({"type": "all"})
            elif kind in ("list", "segment") and text.isdigit():
                chosen.append({"type": kind, "id": int(text)})
    metric = form.get("ab_metric")
    changes = {
        "name": name_of(form.get("name")) or entry["name"],
        "mail_id": form.get("mail_id", type=int),
        "mail_b_id": form.get("mail_b_id", type=int),
        "audience": audience,
        "ab_percent": min(max(form.get("ab_percent", 20, type=int), 2), 100),
        "ab_metric": metric if metric in ("clicks", "opens", "revenue") else "clicks",
        "ab_hours": min(max(form.get("ab_hours", 4, type=int), 1), 168),
        "ignore_limit": bool(form.get("ignore_limit")),
        "updated_at": now(),
    }
    for name in ("mail_id", "mail_b_id"):
        if changes[name] and not row(db(), "SELECT 1 FROM mails WHERE id = %s", changes[name]):
            abort(400)
    update(db(), "campaigns", number, **changes)
    note("campaign saved", changes["name"])
    return done(tr("Saved."), "admin.campaign", number=number)


@pages.post("/campaigns/<int:number>/send")
def send_campaign(number: int) -> Any:
    entry, when = get("campaigns", number), None
    text = request.form.get("when", "").strip()
    try:
        if text:
            zone = ZoneInfo(g.settings.shop.timezone)
            when = datetime.fromisoformat(text).replace(tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)
        campaigns.schedule(db(), g.settings, number, when, request.form.get("expected", 0, type=int))
    except (CampaignError, ValueError) as error:
        return failed(tr(str(error)), "admin.campaign", number=number)
    note("campaign released", entry["name"])
    return done(
        tr("The campaign is scheduled.") if when else tr("The campaign is on its way."), "admin.campaign", number=number
    )


@pages.post("/campaigns/<int:number>/cancel")
def cancel_campaign(number: int) -> Any:
    entry = get("campaigns", number)
    try:
        campaigns.cancel(db(), number)
    except CampaignError as error:
        return failed(tr(str(error)), "admin.campaign", number=number)
    note("campaign cancelled", entry["name"])
    return done(tr("Stopped. Mails that were already sent cannot be called back."), "admin.campaign", number=number)


@pages.post("/campaigns/<int:number>/copy")
def copy_campaign(number: int) -> Any:
    entry = get("campaigns", number)
    names = ("audience", "mail_id", "mail_b_id", "ab_percent", "ab_metric", "ab_hours", "ignore_limit")
    copy = insert(db(), "campaigns", name=f"{entry['name']} (2)"[:191], **{name: entry[name] for name in names})
    note("campaign copied", entry["name"])
    return done(tr("Copied."), "admin.campaign", number=copy)


@pages.post("/campaigns/<int:number>/delete")
def delete_campaign(number: int) -> Any:
    entry = get("campaigns", number)
    if entry["state"] != "draft":
        abort(409)
    execute(db(), "DELETE FROM campaigns WHERE id = %s", number)
    note("campaign deleted", entry["name"])
    return done(tr("Deleted."), "admin.campaign_list")


# Flows


@pages.get("/flows")
def flow_list() -> str:
    found = rows(db(), "SELECT id, name, state, preset, notes, definition FROM flows ORDER BY state = 'draft', name")
    for flow in found:
        flow["numbers"] = reports.messages(db(), "m.flow_id = %s", flow["id"])
        flow["trigger"] = (from_json(flow.pop("definition")).get("trigger") or {}).get("event")
    return show("flows", flows=found, presets=presets.PRESETS)


@pages.post("/flows")
def create_flow() -> Any:
    key = request.form.get("preset", "")
    if key in presets.PRESETS:
        number, name = presets.create(db(), g.settings, key), key
        update(db(), "flows", number, name=tr(presets.PRESETS[key]["name"]))
    else:
        name = name_of(request.form.get("name")) or tr("New flow")
        empty = {"trigger": {"type": "event", "event": "signup_confirmed"}, "repeat": {"mode": "once"}, "steps": []}
        number = insert(db(), "flows", name=name, definition=empty)
    note("flow created", name)
    db().commit()
    return redirect(url_for("admin.edit_flow", number=number))


@pages.get("/flows/<int:number>")
def edit_flow(number: int) -> str:
    flow = get("flows", number)
    report = reports.flow(db(), number)
    steps = {
        key: {
            "sent": show_number(n["sent"]),
            "clicks": show_rate(n["clicks_rate"]),
            "revenue": show_money(n["revenue"]),
        }
        for key, n in report["steps"].items()
    }
    data = {
        "id": number,
        "state": flow["state"],
        "definition": from_json(flow["definition"]),
        "report": steps,
        **_choices(),
    }
    return show("flow", flow=flow, data=data, report=report)


@pages.put("/flows/<int:number>")
def save_flow(number: int) -> Any:
    flow, data = get("flows", number), body()
    definition = data.get("definition")
    live = flow["state"] != "draft"
    try:
        flows.validate(db(), definition, complete=live)
        if live and definition["trigger"] != from_json(flow["definition"])["trigger"]:
            raise FlowError("Stop the flow before you change its trigger")
    except FlowError as error:
        return {"problem": tr(str(error))}
    name = name_of(data.get("name")) or flow["name"]
    update(db(), "flows", number, name=name, definition=definition, updated_at=now())
    note("flow saved", name)
    db().commit()
    return {"saved": True}


@pages.post("/flows/<int:number>/<action>")
def change_flow(number: int, action: str) -> Any:
    flow = get("flows", number)
    try:
        if action == "start":
            flows.activate(db(), g.settings, number)
            text = tr("The flow is live. New contacts start from now on.")
        elif action == "pause" and flow["state"] == "live":
            update(db(), "flows", number, state="paused")
            text = tr("Paused. Contacts inside of the flow wait.")
        elif action == "stop":
            flows.stop(db(), number)
            text = tr("Stopped. All contacts left the flow.")
        elif action == "delete" and flow["state"] == "draft":
            execute(db(), "DELETE FROM flows WHERE id = %s", number)
            note("flow deleted", flow["name"])
            return done(tr("Deleted."), "admin.flow_list")
        else:
            abort(409)
    except (FlowError, SegmentError) as error:
        return failed(tr(str(error)), "admin.edit_flow", number=number)
    note(f"flow {action}", flow["name"])
    return done(text, "admin.edit_flow", number=number)


# Contacts


@pages.get("/contacts")
def contact_list() -> str:
    search, state = request.args.get("q", "").strip()[:254], request.args.get("state", "")
    page = max(1, request.args.get("page", 1, type=int))
    where, values = ["TRUE"], []
    if search:
        escaped = re.sub(r"([\\%_])", r"\\\1", search)
        where.append("(c.email LIKE %s OR CONCAT_WS(' ', c.first_name, c.last_name) LIKE %s)")
        values += [f"%{escaped.lower()}%", f"%{escaped}%"]
    if state == "mailable":
        where.append(contacts.mailable_condition(g.settings.consent.require_double_opt_in))
    elif state in contacts.STATES:
        where.append("c.consent_state = %s")
        values.append(state)
    condition = " AND ".join(where)
    total = row(db(), f"SELECT COUNT(*) AS number FROM contacts c WHERE {condition}", *values)["number"]
    found = rows(
        db(),
        f"SELECT c.*, {contacts.mailable_condition(g.settings.consent.require_double_opt_in)} AS mailable,"
        " (SELECT COUNT(*) FROM orders o WHERE o.contact_id = c.id AND o.paid = 1) AS orders"
        f" FROM contacts c WHERE {condition} ORDER BY c.id DESC LIMIT %s OFFSET %s",
        *values,
        PER_PAGE,
        (page - 1) * PER_PAGE,
    )
    return show(
        "contacts",
        contacts=found,
        total=total,
        page=page,
        pages=max(1, -(-total // PER_PAGE)),
        search=search,
        state=state,
    )


@pages.get("/contacts/<int:number>")
def contact(number: int) -> str:
    person = get("contacts", number)
    person["properties"] = from_json(person["properties"])
    double = g.settings.consent.require_double_opt_in
    return show(
        "contact",
        contact=person,
        mailable=contacts.may_receive_marketing(db(), number, double),
        blocked=contacts._suppression(db(), person["email"]),
        log=rows(db(), "SELECT * FROM consent_log WHERE contact_id = %s ORDER BY id DESC", number),
        lists=rows(
            db(),
            "SELECT l.name FROM list_members m JOIN lists l ON l.id = m.list_id"
            " WHERE m.contact_id = %s ORDER BY l.name",
            number,
        ),
        orders=rows(db(), "SELECT * FROM orders WHERE contact_id = %s ORDER BY placed_at DESC LIMIT 50", number),
        events=rows(
            db(),
            "SELECT type, happened_at, properties FROM events WHERE contact_id = %s"
            " ORDER BY happened_at DESC LIMIT 100",
            number,
        ),
        messages=rows(
            db(),
            "SELECT m.*, COALESCE(c.name, f.name) AS name FROM messages m LEFT JOIN campaigns c ON c.id = m.campaign_id"
            " LEFT JOIN flows f ON f.id = m.flow_id WHERE m.contact_id = %s ORDER BY m.id DESC LIMIT 100",
            number,
        ),
    )


@pages.post("/contacts/<int:number>/unsubscribe")
def unsubscribe_contact(number: int) -> Any:
    get("contacts", number)
    contacts.withdraw(db(), number, "administration")
    note("contact unsubscribed", number)
    return done(tr("Unsubscribed."), "admin.contact", number=number)


@pages.get("/contacts/<int:number>/export")
def export_contact(number: int) -> Response:
    only("admin")
    data = privacy.export(db(), number)
    if data is None:
        abort(404)
    note("contact exported", number)
    db().commit()
    text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    return Response(
        text,
        mimetype="application/json",
        headers={"Content-Disposition": f"attachment; filename=contact_{number}.json"},
    )


@pages.post("/contacts/<int:number>/delete")
def delete_contact(number: int) -> Any:
    only("admin")
    person = get("contacts", number)
    if request.form.get("confirm", "").strip().lower() != person["email"]:
        return failed(tr("Please type the address exactly to delete the contact."), "admin.contact", number=number)
    privacy.erase(db(), number)
    note("contact deleted", number)
    return done(tr("The contact is deleted and will not come back with an import."), "admin.contact_list")


# Forms


@pages.get("/forms")
def form_list() -> str:
    found = rows(db(), "SELECT f.*, l.name AS list FROM forms f LEFT JOIN lists l ON l.id = f.list_id ORDER BY f.name")
    for form in found:
        form["signups"] = row(
            db(),
            "SELECT COUNT(DISTINCT contact_id) AS number FROM consent_log WHERE source = %s AND state = 'subscribed'",
            f"form: {form['name']}"[:100],
        )["number"]
    return show("forms", forms=found)


@pages.post("/forms")
def create_form() -> Any:
    name = name_of(request.form.get("name")) or tr("New form")
    number = insert(db(), "forms", name=name, public_id=secrets.token_hex(8), settings=signup.DEFAULT_FORM)
    note("form created", name)
    db().commit()
    return redirect(url_for("admin.edit_form", number=number))


FORM_TEXTS = ("title", "text", "consent", "button")


def _languages() -> list[str]:
    return list(dict.fromkeys(name[:2] for name in (g.settings.shop.default_language, *g.settings.shop.languages)))


@pages.get("/forms/<int:number>")
def edit_form(number: int) -> str:
    form = get("forms", number)
    options = from_json(form["settings"])
    words = {name: signup.form_texts(g.settings, form, name) for name in _languages()}
    lists = rows(db(), "SELECT id, name FROM lists ORDER BY name")
    return show("form", form=form, options=options, words=words, lists=lists, names=FORM_TEXTS)


@pages.post("/forms/<int:number>")
def save_form(number: int) -> Any:
    form, data = get("forms", number), request.form
    own: dict[str, dict[str, str]] = {}
    for language in _languages():
        # Only what differs from the built in text, so that improvements of those still arrive
        standard = signup.form_texts(g.settings, {"settings": "{}"}, language)
        given = {name: data.get(f"{language}.{name}", "").strip()[:2000] for name in FORM_TEXTS}
        own[language] = {name: text for name, text in given.items() if text != standard[name]}
    options = {
        "style": "inline" if data.get("style") == "inline" else "popup",
        "delay_seconds": min(max(data.get("delay_seconds", 8, type=int), 0), 300),
        "ask_first_name": bool(data.get("ask_first_name")),
        "texts": own,
    }
    list_id = data.get("list_id", type=int)
    if list_id and not row(db(), "SELECT 1 FROM lists WHERE id = %s", list_id):
        abort(400)
    update(
        db(), "forms", number, name=name_of(data.get("name")) or form["name"], active=bool(data.get("active")),
        list_id=list_id, settings=options, updated_at=now(),
    )  # fmt: skip
    note("form saved", form["name"])
    return done(tr("Saved."), "admin.edit_form", number=number)


@pages.post("/forms/<int:number>/delete")
def delete_form(number: int) -> Any:
    form = get("forms", number)
    execute(db(), "DELETE FROM forms WHERE id = %s", number)
    note("form deleted", form["name"])
    return done(tr("Deleted."), "admin.form_list")


# Coupons


@pages.get("/coupons")
def coupon_list() -> str:
    pools = rows(
        db(),
        "SELECT pool, COUNT(*) AS total, SUM(given_at IS NULL AND contact_id IS NULL) AS free FROM coupons"
        " GROUP BY pool ORDER BY pool",
    )
    return show("coupons", pools=pools)


@pages.post("/coupons")
def add_coupons() -> Any:
    pool = request.form.get("pool", "").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,49}", pool):
        return failed(tr("The name of a pool needs letters, digits and _ only."), "admin.coupon_list")
    lines = csv.reader(io.StringIO(request.form.get("codes", "")))
    codes = list(dict.fromkeys(line[0].strip() for line in lines if line and line[0].strip()))
    if not codes or len(codes) > 20_000 or any(len(code) > 100 for code in codes):
        return failed(tr("Please enter one code per line."), "admin.coupon_list")
    added = 0
    for code in codes:
        added += execute(
            db(),
            "INSERT INTO coupons (pool, code) VALUES (%s, %s) ON DUPLICATE KEY UPDATE code = coupons.code",
            pool,
            code,
        )
    note("coupons added", f"{pool}: {added}")
    return done(tr("{number} new codes saved.", number=added), "admin.coupon_list")


@pages.post("/coupons/<pool>/delete")
def delete_coupons(pool: str) -> Any:
    removed = execute(db(), "DELETE FROM coupons WHERE pool = %s AND contact_id IS NULL AND given_at IS NULL", pool)
    note("coupons deleted", f"{pool}: {removed}")
    return done(tr("{number} unused codes deleted.", number=removed), "admin.coupon_list")


# Settings


@pages.get("/settings")
def settings_page() -> str:
    people = rows(
        db(),
        "SELECT id, email, role, active, totp_secret IS NOT NULL AS has_totp,"
        " (SELECT MAX(seen_at) FROM sessions s WHERE s.user_id = users.id) AS seen_at FROM users ORDER BY email",
    )
    log = rows(db(), "SELECT * FROM audit_log ORDER BY id DESC LIMIT 100") if g.user["role"] == "admin" else []
    checks = health.checks(db(), g.settings) if request.args.get("check") else None
    return show("settings", people=people, log=log, state=health.state(db(), g.settings), checks=checks)


@pages.post("/pause")
def pause() -> Any:
    queue.pause(db(), "stopped by hand")
    note("sending stopped")
    return done(tr("All sending is stopped."), "admin.settings_page")


@pages.post("/resume")
def resume() -> Any:
    only("admin")
    queue.resume(db())
    note("sending resumed")
    return done(tr("Sending continues."), "admin.settings_page")


@pages.post("/users")
def invite_user() -> Any:
    only("admin")
    email = request.form.get("email", "").strip().lower()
    if email == g.user["email"]:
        return failed(tr("You cannot invite yourself."), "admin.settings_page")
    try:
        token = auth.invite(db(), email, request.form.get("role", ""))
    except AuthError as error:
        return failed(tr(str(error)), "admin.settings_page")
    note("user invited", email)
    db().commit()
    return show("invited", email=email, link=url_for("admin.invitation", token=token, _external=True))


@pages.post("/users/<int:number>/remove")
def remove_user(number: int) -> Any:
    only("admin")
    person = get("users", number)
    if number == g.user["id"]:
        return failed(tr("You cannot remove yourself."), "admin.settings_page")
    execute(db(), "DELETE FROM users WHERE id = %s", number)
    note("user removed", person["email"])
    return done(tr("Deleted."), "admin.settings_page")


# Own account


@pages.get("/account")
def account() -> str:
    return show("account", totp=None)


@pages.post("/account")
def save_account() -> Any:
    language = "de" if request.form.get("language") == "de" else "en"
    update(db(), "users", g.user["id"], language=language)
    g.lang = language
    return done(tr("Saved."), "admin.account")


def _confirmed(check: Callable[[], None] | None = None) -> None:
    """Changes of the login need the current password again."""
    user = row(db(), "SELECT password_hash FROM users WHERE id = %s", g.user["id"])
    if not tries_by_account.allow(g.user["email"]):
        raise AuthError("Too many tries. Please wait 15 minutes.")
    if not auth.check_password(request.form.get("current", ""), user["password_hash"]):
        raise AuthError("The current password is wrong")
    tries_by_account.forget(g.user["email"])
    if check:
        check()


@pages.post("/account/password")
def save_password() -> Any:
    new = request.form.get("password", "")
    try:
        _confirmed(lambda: auth.check_new_password(new, g.user["email"]))
        if new != request.form.get("again", ""):
            raise AuthError("The two passwords are different")
    except AuthError as error:
        return failed(tr(str(error)), "admin.account")
    auth.set_password(db(), g.user["id"], new, g.user["token_hash"])
    note("password changed")
    return done(tr("Your password is changed. Other devices are logged out."), "admin.account")


@pages.post("/account/totp/start")
def start_totp() -> Any:
    try:
        _confirmed()
    except AuthError as error:
        return failed(tr(str(error)), "admin.account")
    if g.user["has_totp"]:
        execute(db(), "UPDATE users SET totp_secret = NULL, totp_last_step = NULL WHERE id = %s", g.user["id"])
        note("second factor removed")
        return done(tr("The second factor is switched off."), "admin.account")
    secret = auth.new_totp_secret()
    label = f"{g.settings.shop.name}:{g.user['email']}"
    address = f"otpauth://totp/{label}?secret={secret}&issuer={g.settings.shop.name}".replace(" ", "%20")
    picture = segno.make(address, error="m").svg_data_uri(scale=5, border=2)
    sealed = auth.lock_secret(secret).decode()
    return show("account", totp={"secret": secret, "picture": picture, "sealed": sealed})


@pages.post("/account/totp")
def save_totp() -> Any:
    sealed = request.form.get("sealed", "").encode()
    try:
        secret = auth._box().decrypt(sealed, ttl=900).decode()
    except Exception:
        abort(400)
    step = auth.check_totp(secret, request.form.get("code", ""))
    if step is None:
        return failed(tr("The code is wrong. Please start again."), "admin.account")
    update(db(), "users", g.user["id"], totp_secret=sealed, totp_last_step=step)
    auth.end_sessions(db(), g.user["id"], g.user["token_hash"])
    note("second factor added")
    return done(tr("The second factor is switched on."), "admin.account")


@pages.post("/sync")
def sync_now() -> Any:
    worker.ask_for_sync(db())
    return done(tr("The shop is read again in a few seconds."), "admin.settings_page")
