"""Pages for subscribers. They work without a login, but only with a signed link from a mail."""

from __future__ import annotations

import base64
import hmac
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from flask import Blueprint, Response, abort, current_app, g, redirect, render_template, request, send_from_directory

from email_marketing import bounces, contacts, events, queue, signup, tokens, tracking, worker
from email_marketing.database import execute, from_json, now, row, update
from email_marketing.settings import SettingsError, credential, is_address
from email_marketing.texts import texts
from email_marketing.tokens import TokenError
from email_marketing.web import RateLimit, db, visitor

pages = Blueprint("public", __name__)

PIXEL = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
# The mail in the browser may show its styles and pictures, but never run anything
MAIL_POLICY = "default-src 'none'; img-src https: http: data:; style-src 'unsafe-inline'; sandbox allow-popups"
MEDIA = re.compile(r"[0-9a-f]{32}\.(png|jpg|gif|webp)")

signups = RateLimit(8, 3600)
all_signups = RateLimit(500, 3600)
lookups = RateLimit(120, 60)
notices = RateLimit(600, 60)


def language() -> str:
    known = [g.settings.shop.default_language, *g.settings.shop.languages]
    return request.accept_languages.best_match([name[:2] for name in known]) or known[0][:2]


def page(name: str, wanted: str | None = None, **values: Any) -> str:
    chosen = wanted or language()
    words = texts(chosen, g.settings.shop.name)
    return render_template(f"public/{name}.html", t=words, lang=chosen[:2], settings=g.settings, **values)


def message_page(title: str, text: str = "", wanted: str | None = None) -> str:
    return page("message", wanted, title=title, text=text)


# Large mail providers fetch pictures and unsubscribe for all of their readers from a few addresses
UNLIMITED = {"public.media", "public.opened", "public.form_script", "public.unsubscribe"}


@pages.before_request
def slow_down() -> None:
    if request.endpoint in UNLIMITED:
        return
    limit = notices if request.endpoint in ("public.hook_mail", "public.api_event") else lookups
    if not limit.allow(visitor()):
        abort(429)


@pages.errorhandler(TokenError)
def wrong_link(error: TokenError) -> tuple[str, int]:
    return message_page("link_invalid", "link_invalid_help"), 404


# Links in mails


@pages.get("/c/<token>")
def click(token: str) -> Any:
    agent = request.user_agent.string if request.method == "GET" else ""
    url = tracking.click(db(), token, agent)
    db().commit()
    return redirect(url, 302)


@pages.get("/o/<token>.gif")
def opened(token: str) -> Response:
    try:
        tracking.open_(db(), token, request.user_agent.string)
        db().commit()
    except TokenError:
        pass
    return Response(PIXEL, mimetype="image/gif")


@pages.get("/b/<token>")
def browser(token: str) -> Response:
    content = queue.view(db(), g.settings, tokens.read("view", token))
    if content is None:
        raise TokenError
    return Response(content, headers={"Content-Security-Policy": MAIL_POLICY})


@pages.get("/u/<token>")
def ask_unsubscribe(token: str) -> str:
    """Only asks. Security scanners open every link, and that must not unsubscribe anybody."""
    contact, _ = signup.person(db(), token)
    return page("unsubscribe", contact["language"], token=token)


@pages.post("/u/<token>")
def unsubscribe(token: str) -> str:
    contact = signup.unsubscribe(db(), token)
    db().commit()
    return message_page("unsubscribed", "unsubscribed_help", contact["language"])


@pages.route("/p/<token>", methods=["GET", "POST"])
def preferences(token: str) -> str:
    contact, _ = signup.person(db(), token)
    saved = False
    languages = list(dict.fromkeys([g.settings.shop.default_language, *g.settings.shop.languages]))
    if request.method == "POST":
        changes = {"first_name": request.form.get("first_name", "").strip()[:100] or None, "updated_at": now()}
        if request.form.get("language") in languages:
            changes["language"] = request.form["language"]
        update(db(), "contacts", contact["id"], **changes)
        db().commit()
        contact, saved = {**contact, **changes}, True
    # The link can be forwarded by mistake, so the address is not shown in full
    name, domain = contact["email"].split("@")
    masked = f"{name[0]}***@{domain}"
    return page(
        "preferences",
        contact["language"],
        token=token,
        contact=contact,
        masked=masked,
        saved=saved,
        languages=languages,
    )


@pages.get("/confirm/<token>")
def ask_confirm(token: str) -> str:
    data = tokens.read_timed("confirm", token, signup.CONFIRM_SECONDS)
    contact = row(db(), "SELECT language FROM contacts WHERE id = %s", data["c"])
    if contact is None:
        raise TokenError
    return page("confirm", contact["language"], token=token)


@pages.post("/confirm/<token>")
def confirm(token: str) -> str:
    contact = signup.confirm(db(), token)
    db().commit()
    return message_page("confirmed", "", contact["language"])


# Signup forms


def _form(public_id: str) -> dict[str, Any]:
    form = row(db(), "SELECT * FROM forms WHERE public_id = %s", public_id[:16])
    if form is None or not form["active"]:
        abort(404)
    return form


def _origins() -> set[str]:
    shop = urlsplit(g.settings.shop.url)
    host = shop.netloc.removeprefix("www.")
    own = {f"{shop.scheme}://{host}", f"{shop.scheme}://www.{host}"}
    return {*own, *g.settings.web.allowed_origins, g.settings.web.public_url}


def _share(response: Response) -> Response:
    """Lets the pages of the shop use the form. All other pages are refused by the browser."""
    origin = request.headers.get("Origin", "")
    if origin in _origins():
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Vary"] = "Origin"
    return response


@pages.get("/forms/<public_id>.js")
def form_script(public_id: str) -> Response:
    form = _form(public_id)
    options = from_json(form["settings"])
    languages = [name[:2] for name in (g.settings.shop.default_language, *g.settings.shop.languages)]
    data = {
        "id": form["public_id"],
        "url": g.settings.web.public_url,
        "style": options.get("style", "popup"),
        "delay": options.get("delay_seconds", 8),
        "firstName": bool(options.get("ask_first_name")),
        "color": g.settings.design.primary_color,
        "privacy": g.settings.web.privacy_url,
        "texts": {name: signup.form_texts(g.settings, form, name) for name in dict.fromkeys(languages)},
    }
    code = Path(current_app.static_folder or "", "form.js").read_text(encoding="utf-8")
    script = code.replace("__FORM__", json.dumps(data).replace("<", "\\u003c"), 1)
    return Response(
        script,
        mimetype="text/javascript",
        headers={"Cache-Control": "public, max-age=300", "Cross-Origin-Resource-Policy": "cross-origin"},
    )


@pages.get("/signup/<public_id>")
def signup_page(public_id: str) -> str:
    form = _form(public_id)
    options = from_json(form["settings"])
    chosen = (request.args.get("lang") or language())[:2]
    words = signup.form_texts(g.settings, form, chosen)
    return page("signup", chosen, form=form, options=options, words=words, state="")


@pages.route("/signup/<public_id>", methods=["OPTIONS"])
def signup_options(public_id: str) -> Response:
    return _share(Response(status=204))


@pages.post("/signup/<public_id>")
def do_signup(public_id: str) -> Any:
    form = _form(public_id)
    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    data = data if isinstance(data, dict) else {}
    chosen = str(data.get("language") or language())[:2]
    words = signup.form_texts(g.settings, form, chosen)
    state = _signup(form, data, chosen, words)
    db().commit()
    code = {"done": 200, "later": 429}.get(state, 400)
    if request.is_json:
        response = Response(json.dumps({"state": state, "text": words[state]}), code, mimetype="application/json")
        return _share(response)
    options = from_json(form["settings"])
    return page("signup", chosen, form=form, options=options, words=words, state=state), code


def _signup(form: dict[str, Any], data: dict[str, Any], chosen: str, words: dict[str, str]) -> str:
    email = str(data.get("email") or "").strip()
    if not is_address(email):
        return "invalid"
    if not data.get("consent"):
        return "missing"
    if data.get("website"):
        # Nobody sees this field, only robots fill it in. They get the same answer as everybody else.
        return "done"
    if not signups.allow(visitor()) or not all_signups.allow("all"):
        return "later"
    first_name = str(data.get("first_name") or "")
    if re.search(r"https?:|www\.|[<>{}]", first_name):
        # Otherwise somebody could send their own text to strangers through the name
        first_name = ""
    signup.request(
        db(),
        g.settings,
        email,
        f"form: {form['name']}"[:100],
        words["consent"],
        chosen,
        first_name.strip(),
        form["list_id"],
    )
    return "done"


@pages.post("/forms/<public_id>/view")
def form_view(public_id: str) -> Response:
    execute(db(), "UPDATE forms SET views = views + 1 WHERE public_id = %s AND active = 1", public_id[:16])
    db().commit()
    return Response(status=204)


# Pictures


@pages.get("/media/<name>")
def media(name: str) -> Response:
    if not MEDIA.fullmatch(name):
        abort(404)
    response = send_from_directory(Path("media").resolve(), name, max_age=31536000)
    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    response.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
    return response


# Notices from other programs


def _secret(name: str, given: str) -> None:
    try:
        expected = credential(name)
    except SettingsError:
        abort(404)
    if len(expected) < 20 or not hmac.compare_digest(expected.encode(), given.encode()):
        abort(403)


@pages.post("/hooks/shop")
def hook_shop() -> Response:
    """The shop reports a change. Its content is ignored, it only starts the next sync earlier."""
    connector = current_app.extensions["email_marketing"]["connector"]
    if not connector.verify_webhook(request.headers, request.get_data()):
        abort(403)
    worker.ask_for_sync(db())
    db().commit()
    return Response(status=200)


@pages.post("/hooks/mail/<secret>")
def hook_mail(secret: str) -> Response:
    _secret("WEBHOOK_SECRET", secret)
    provider = g.settings.mail.provider
    if provider == "none":
        abort(404)
    try:
        reports = bounces.read(provider, request.get_data())
    except bounces.ReportError as error:
        current_app.logger.warning("Report of the mail provider refused: %s", error)
        abort(400)
    bounces.apply(db(), reports)
    db().commit()
    return Response(status=200)


@pages.post("/api/events")
def api_event() -> Any:
    """Other programs can report events, which can then start flows."""
    _secret("API_KEY", request.headers.get("Authorization", "").removeprefix("Bearer "))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {"error": "The body has to be a JSON object"}, 400
    name, properties = data.get("event"), data.get("properties") or {}
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_]{1,100}", name) or name in events.KNOWN:
        return {"error": "event has to be an own name of small letters, digits and _"}, 400
    if not isinstance(properties, dict):
        return {"error": "properties has to be an object"}, 400
    moment = None
    if data.get("happened_at"):
        try:
            moment = datetime.fromisoformat(str(data["happened_at"]).replace("Z", "+00:00"))
        except ValueError:
            return {"error": "happened_at has to look like 2026-01-31T12:00:00Z"}, 400
        moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    email = str(data.get("email") or "")
    if not is_address(email.strip()):
        return {"error": "email is missing or wrong"}, 400
    if contacts.is_erased(db(), email):
        return {"saved": False}
    contact = contacts.save(db(), email)
    number = str(data["id"]) if data.get("id") else None
    saved = events.record(db(), contact, name, "api", number, moment, properties)
    db().commit()
    return {"saved": saved}


@pages.get("/health")
def health() -> Any:
    """For a monitoring program. Says nothing about the content."""
    found = worker.recall(db(), "worker")
    alive = bool(found and (now() - found["at"]).total_seconds() < 1800)
    return {"ok": alive}, 200 if alive else 503
