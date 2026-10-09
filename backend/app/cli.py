"""Command-line utilities.

python -m app.cli serve                 run the server (uvicorn)
python -m app.cli scanner               run the scan service (use with DISKSCOPE_SCANNER_MODE=external)
python -m app.cli create-user NAME      create a local user (prompts for password)
python -m app.cli set-password NAME     change a user's password
python -m app.cli scan [ROOT_ID]        run a scan in the foreground
python -m app.cli widget-key [--revoke] create (or revoke) the dashboard widget API key
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from app.config import load_config
from app.db.connection import Database
from app.logging_setup import setup_logging


def _password() -> str:
    env = os.environ.get("DISKSCOPE_NEW_PASSWORD")
    if env:
        return env
    first = getpass.getpass("Password: ")
    if first != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match")
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="diskscope")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sub.add_parser("scanner")
    p = sub.add_parser("create-user")
    p.add_argument("username")
    p = sub.add_parser("set-password")
    p.add_argument("username")
    p = sub.add_parser("scan")
    p.add_argument("root_id", nargs="?", type=int)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("widget-key")
    p.add_argument("--revoke", action="store_true")
    args = parser.parse_args(argv)

    config = load_config()
    setup_logging(config.log_level, "text" if args.cmd != "serve" else config.log_format)

    if args.cmd == "serve":
        import uvicorn

        from app.main import create_app

        uvicorn.run(create_app(config), host=config.host, port=config.port, log_config=None,
                    proxy_headers=True, forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"))  # fmt: skip
        return 0

    db = Database(config.db_path)
    db.init()
    if args.cmd == "scanner":
        import signal

        from app.services.scan_worker import ScanWorker
        from app.services.settings_service import SettingsService

        worker = ScanWorker(db, SettingsService(db, config), schedule=config.scan_on_startup,
                            tick=config.scheduler_tick_seconds)  # fmt: skip

        def _shutdown(signum: int, frame: object) -> None:
            worker.stop(timeout=0)

        signal.signal(signal.SIGTERM, _shutdown)
        signal.signal(signal.SIGINT, _shutdown)
        worker.run()
        return 0

    if args.cmd == "widget-key":
        from app.services import widget_key

        if args.revoke:
            print("revoked" if widget_key.revoke(db) else "no widget key was set")
        else:
            print(widget_key.generate(db))
        return 0

    if args.cmd in ("create-user", "set-password"):
        from app.auth.base import AuthError
        from app.auth.local import create_user, set_password

        try:
            if args.cmd == "create-user":
                create_user(db, args.username, _password())
            else:
                with db.session() as conn:
                    row = conn.execute("SELECT id FROM users WHERE username = ?", (args.username,)).fetchone()
                if row is None:
                    sys.exit("No such user")
                set_password(db, row["id"], _password())
        except AuthError as exc:
            sys.exit(exc.message)
        print("ok")
        return 0

    if args.cmd == "scan":
        from app.scanner import ScanAborted, Scanner
        from app.services.scan_manager import ScanManager
        from app.services.settings_service import SettingsService

        queue = ScanManager(db, SettingsService(db, config))
        online = queue.scanner_info()["online"]
        with db.session() as conn:
            rows = conn.execute("SELECT id, name, path FROM roots WHERE enabled = 1").fetchall()
        for row in rows:
            if args.root_id is not None and row["id"] != args.root_id:
                continue
            if online:
                # Never scan alongside the scanner service: hand the job to it instead.
                print(f"{row['name']}: {queue.request(row['id'], 'manual', force=args.force)} (scanner service is running)")
                continue
            print(f"scanning {row['name']} ({row['path']}) ...", flush=True)
            try:
                p = Scanner(db, row["id"], row["path"]).scan(force=args.force)
                print(f"  {p.files:,} files, {p.dirs:,} dirs, {p.errors:,} errors, {p.changes:,} changes")
            except ScanAborted as exc:
                print(f"  aborted: {exc}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
