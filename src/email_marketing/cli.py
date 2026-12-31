"""Command line: python -m email_marketing <command>"""

from __future__ import annotations

import argparse
import sys
from contextlib import closing

from pymysql.connections import Connection

from email_marketing import __version__, contacts, database
from email_marketing.database import DatabaseError
from email_marketing.settings import Settings, SettingsError, credential, load


def _connect(settings: Settings) -> Connection:
    return database.connect(settings.database, credential("DATABASE_PASSWORD"))


def check(settings: Settings, args: argparse.Namespace) -> int:
    """Check the settings, the credentials and the database"""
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


COMMANDS = {"check": check, "migrate": migrate, "stats": stats}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="email-marketing", description="Email marketing for online shops")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--settings", default="settings.toml", help="path of the settings file")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, function in COMMANDS.items():
        commands.add_parser(name, help=function.__doc__)
    args = parser.parse_args(argv)
    try:
        return COMMANDS[args.command](load(args.settings), args)
    except (SettingsError, DatabaseError) as error:
        print(f"ERROR  {error}", file=sys.stderr)
        return 1
