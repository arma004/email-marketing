"""Command line: python -m email_marketing <command>"""

from __future__ import annotations

import argparse
import sys

from email_marketing import __version__
from email_marketing.settings import Settings, SettingsError, credential, load


def check(settings: Settings, args: argparse.Namespace) -> int:
    """Check the settings and credentials"""
    credential("DATABASE_PASSWORD")
    print(f"OK  Settings of {settings.shop.name}")
    if settings.sending.test_mode:
        print(f"OK  Test mode is on, {len(settings.sending.test_recipients)} allowed recipient(s)")
    else:
        print("!!  Test mode is off, mails go to real contacts")
    return 0


COMMANDS = {"check": check}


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
    except SettingsError as error:
        print(f"ERROR  {error}", file=sys.stderr)
        return 1
