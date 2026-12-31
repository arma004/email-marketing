"""Command line: python -m email_marketing <command>"""

from __future__ import annotations

import argparse
import logging
import secrets
import signal
import sys
import threading
from collections.abc import Callable
from contextlib import closing

from pymysql.connections import Connection

from email_marketing import __version__, connectors, contacts, database, demo, sync, tokens, web, worker
from email_marketing.connectors import Connector, ConnectorError
from email_marketing.database import DatabaseError
from email_marketing.settings import Settings, SettingsError, credential, load
from email_marketing.web import auth
from email_marketing.web.auth import AuthError


def _connect(settings: Settings) -> Connection:
    return database.connect(settings.database, credential("DATABASE_PASSWORD"))


def _connector(settings: Settings) -> Connector:
    return connectors.create(settings.connector.type, settings.connector.options)


def check(settings: Settings, args: argparse.Namespace) -> int:
    """Check the settings, the credentials, the database and the shop"""
    print(f"OK  Settings of {settings.shop.name}")
    if settings.sending.test_mode:
        print(f"OK  Test mode is on, {len(settings.sending.test_recipients)} allowed recipient(s)")
    else:
        print("!!  Test mode is off, mails go to real contacts")
    with closing(_connect(settings)) as connection:
        missing = database.pending(connection)
    if missing:
        raise DatabaseError(f"The database is not up to date, {len(missing)} migration(s) missing. Run: migrate")
    print("OK  Database")
    print(f"OK  Shop: {_connector(settings).ping()}")
    return 0


def migrate(settings: Settings, args: argparse.Namespace) -> int:
    """Create the tables or bring them up to date"""
    with closing(_connect(settings)) as connection:
        done = database.migrate(connection)
    print("\n".join(f"OK  {name}" for name in done) or "OK  Nothing to do")
    return 0


def stats(settings: Settings, args: argparse.Namespace) -> int:
    """Show how many contacts there are and how many may be mailed"""
    with closing(_connect(settings)) as connection:
        for name, number in contacts.counts(connection, settings.consent.require_double_opt_in).items():
            print(f"{name:<13}{number:>9}")
    return 0


def sync_shop(settings: Settings, args: argparse.Namespace) -> int:
    """Copy customers, orders, products and checkouts from the shop"""
    with closing(_connect(settings)) as connection:
        result = sync.run(connection, settings.connector.type, _connector(settings), args.full)
    for kind, (saved, skipped) in result.items():
        print(f"OK  {kind:<10}{saved:>8} saved" + (f", {skipped} without a usable address" if skipped else ""))
    return 0


def fill_demo(settings: Settings, args: argparse.Namespace) -> int:
    """Invent campaigns, flows and results, only for the sample shop"""
    if settings.connector.type != "sample":
        raise demo.DemoError("The demo only works with the connector sample")
    with closing(_connect(settings)) as connection:
        print(f"OK  {demo.create(connection, settings)} invented mails")
    return 0


def secret(settings: Settings | None, args: argparse.Namespace) -> int:
    """Print a new random value, for example for EMAIL_MARKETING_SECRET_KEY"""
    print(secrets.token_urlsafe(48))
    return 0


def user(settings: Settings, args: argparse.Namespace) -> int:
    """Invite a person to the administration, or reset a password"""
    with closing(_connect(settings)) as connection:
        token = auth.invite(connection, args.email, args.role)
        connection.commit()
    print("This link works once, within 48 hours:")
    print(f"{args.url or settings.web.public_url}/admin/invitation/{token}")
    return 0


def run_worker(settings: Settings, args: argparse.Namespace) -> int:
    """Read the shop, start flows and send what is due, until it is stopped"""
    stop = threading.Event()
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name) and threading.current_thread() is threading.main_thread():
            signal.signal(getattr(signal, name), lambda *_: stop.set())
    # Checked now and not with the first mail
    tokens.create("start", 1)
    problems = worker.run(settings, credential("DATABASE_PASSWORD"), _connector(settings), stop, args.once)
    for problem in problems:
        print(f"!!  {problem}")
    return 1 if problems else 0


def run_web(settings: Settings, args: argparse.Namespace) -> int:
    """Start the web pages"""
    tokens.create("start", 1)
    print(f"Listening on http://{settings.web.host}:{settings.web.port}")
    web.serve(settings, credential("DATABASE_PASSWORD"), _connector(settings))
    return 0


COMMANDS: dict[str, Callable[..., int]] = {
    "check": check,
    "migrate": migrate,
    "sync": sync_shop,
    "stats": stats,
    "demo": fill_demo,
    "secret": secret,
    "user": user,
    "worker": run_worker,
    "web": run_web,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="email-marketing", description="Email marketing for online shops")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--settings", default="settings.toml", help="path of the settings file")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, function in COMMANDS.items():
        commands.add_parser(name, help=function.__doc__)
    commands.choices["sync"].add_argument("--full", action="store_true", help="read everything again")
    commands.choices["user"].add_argument("email")
    commands.choices["user"].add_argument("--role", choices=auth.ROLES, default="admin")
    commands.choices["user"].add_argument("--url", help="address of the web pages, if it is not web.public_url")
    commands.choices["worker"].add_argument("--once", action="store_true", help="do one round and stop")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        # A secret is needed before the settings are complete
        return COMMANDS[args.command](None if args.command == "secret" else load(args.settings), args)
    except (SettingsError, DatabaseError, ConnectorError, AuthError, demo.DemoError) as error:
        print(f"ERROR  {error}", file=sys.stderr)
        return 1
