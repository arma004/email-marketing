"""The web pages: small ones for subscribers, and the administration below /admin."""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable
from threading import Lock
from typing import Any

from flask import Flask, Response, g, request
from flask.sessions import SecureCookieSessionInterface
from pymysql.connections import Connection
from werkzeug.exceptions import HTTPException

from email_marketing import database, tokens
from email_marketing.connectors import Connector
from email_marketing.database import DatabaseError
from email_marketing.settings import Settings

CONTENT_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' https: data:; connect-src 'self';"
    " font-src 'self'; frame-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)

MAX_REQUEST = 6 * 1024 * 1024


class RateLimit:
    """Counts calls per key in the memory. Enough, because the web server is a single process."""

    def __init__(self, limit: int, seconds: int, keys: int = 20_000) -> None:
        self.limit, self.seconds, self.keys = limit, seconds, keys
        self._calls: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        with self._lock:
            started, number = self._calls.pop(key, (0.0, 0))
            if time.monotonic() - started >= self.seconds or number == 0:
                started, number = time.monotonic(), 0
            self._calls[key] = (started, number + 1)
            while len(self._calls) > self.keys:
                self._calls.popitem(last=False)
            return number < self.limit

    def forget(self, key: str) -> None:
        with self._lock:
            self._calls.pop(key, None)


def secure_cookies() -> bool:
    """Cookies only travel encrypted. The exception is a tunnel, where the address is http://localhost."""
    return request.is_secure or request.host.split(":")[0] not in ("localhost", "127.0.0.1")


class Messages(SecureCookieSessionInterface):
    def get_cookie_secure(self, app: Flask) -> bool:
        return secure_cookies()


def db() -> Connection:
    """The connection of this request. Handlers commit, everything else is rolled back."""
    if "connection" not in g:
        g.connection = g.connect()
    return g.connection


def visitor() -> str:
    """The address of the visitor, only for rate limits. It is never stored."""
    address = request.remote_addr or ""
    # A home connection owns a whole /64 network of IPv6 addresses
    return ":".join(address.split(":")[:4]) if ":" in address else address


def create_app(settings: Settings, connect: Callable[[], Connection], connector: Connector) -> Flask:
    from email_marketing.web import admin, public

    app = Flask(__name__, static_url_path="/static")
    app.config.update(
        # Only holds the messages between two pages. Logins have their own cookie, see auth.py.
        SECRET_KEY=tokens.create("flash", 0),
        SESSION_COOKIE_NAME="admin_messages",
        SESSION_COOKIE_PATH="/admin",
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=256 * 1024,
        MAX_FORM_PARTS=200,
        SEND_FILE_MAX_AGE_DEFAULT=3600,
    )
    app.session_interface = Messages()
    app.jinja_env.trim_blocks = app.jinja_env.lstrip_blocks = True
    app.extensions["email_marketing"] = {"settings": settings, "connector": connector}

    @app.before_request
    def prepare() -> None:
        g.connect = connect
        g.settings = settings

    @app.teardown_request
    def finish(error: BaseException | None) -> None:
        connection = g.pop("connection", None)
        if connection is not None:
            connection.close()

    @app.after_request
    def protect(response: Response) -> Response:
        headers = response.headers
        headers.setdefault("Content-Security-Policy", CONTENT_POLICY)
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("X-Robots-Tag", "noindex")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if request.endpoint != "static":
            headers.setdefault("Cache-Control", "no-store")
        if settings.web.public_url.startswith("https://") and request.is_secure:
            headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    @app.errorhandler(HTTPException)
    def problem(error: HTTPException) -> Any:
        if error.response is not None:
            return error.response
        if request.path.startswith("/admin"):
            return admin.error_page(error.code or 500), error.code
        return public.message_page("link_invalid", "link_invalid_help"), error.code

    @app.errorhandler(DatabaseError)
    def no_database(error: DatabaseError) -> Any:
        app.logger.error("Database not available")
        return "Not available at the moment", 503

    app.register_blueprint(public.pages)
    app.register_blueprint(admin.pages, url_prefix="/admin")
    return app


def serve(settings: Settings, password: str, connector: Connector) -> None:
    from waitress import serve as run

    app = create_app(settings, lambda: database.connect(settings.database, password), connector)
    # The largest thing that anybody sends is a picture
    options: dict[str, Any] = {"max_request_body_size": MAX_REQUEST, "max_request_header_size": 32 * 1024}
    if settings.web.behind_proxy:
        # Only a proxy on the same computer may say who the visitor is
        options |= {
            "trusted_proxy": "127.0.0.1",
            "trusted_proxy_count": 1,
            "trusted_proxy_headers": {"x-forwarded-for", "x-forwarded-proto"},
        }
    run(app, host=settings.web.host, port=settings.web.port, threads=8, ident=None, **options)
