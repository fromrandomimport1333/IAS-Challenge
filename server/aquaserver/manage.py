"""Manage the staff accounts.

    python -m aquaserver.manage add-user --email tech@example.com --name "Technician" --role operator
    python -m aquaserver.manage list-users
    python -m aquaserver.manage set-password --email tech@example.com
    python -m aquaserver.manage set-role --email tech@example.com --role viewer

Without --password, the password is asked for (and not shown) in the terminal.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from .auth import ROLES, Users
from .config import ConfigError, load_config
from .db import Database


def _ask_password() -> str:
    first = getpass.getpass("Password (at least 8 characters): ")
    if getpass.getpass("Same password again: ") != first:
        raise ValueError("the two passwords are different")
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m aquaserver.manage", description="Manage staff accounts.")
    parser.add_argument("--config", default="config.toml")
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add-user", help="create an account")
    add.add_argument("--email", required=True)
    add.add_argument("--name", required=True)
    add.add_argument("--role", required=True, choices=ROLES)
    add.add_argument("--password", help="omit to type it hidden")

    sub.add_parser("list-users", help="show every account")

    pw = sub.add_parser("set-password", help="change a password (logs the user out)")
    pw.add_argument("--email", required=True)
    pw.add_argument("--password", help="omit to type it hidden")

    role = sub.add_parser("set-role", help="change a role")
    role.add_argument("--email", required=True)
    role.add_argument("--role", required=True, choices=ROLES)

    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"Config problem: {exc}", file=sys.stderr)
        return 2

    db = Database(cfg.server.database)
    users = Users(db, cfg.server.token_hours)
    try:
        if args.command == "add-user":
            user = users.add(args.email, args.name, args.role, args.password or _ask_password())
            print(f"Added {user['name']} <{user['email']}> as {user['role']}.")
        elif args.command == "list-users":
            for u in users.list():
                print(f"{u['id']:>3}  {u['role']:<8}  {u['email']:<30}  {u['name']}")
            if users.count() == 0:
                print("No users yet.")
        elif args.command == "set-password":
            users.set_password(args.email, args.password or _ask_password())
            print("Password changed.")
        elif args.command == "set-role":
            users.set_role(args.email, args.role)
            print("Role changed.")
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
