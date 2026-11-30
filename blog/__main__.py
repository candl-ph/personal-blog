import argparse
from contextlib import closing
import getpass
import json
import os
import secrets
import shlex
import sqlite3
import time
from pathlib import Path

from werkzeug.security import generate_password_hash

from . import create_app
from .automation import process_one, queue_scheduled
from .db import connect, now
from .editorial import publish_due


def main():
    parser = argparse.ArgumentParser(description="Personal blog operations")
    parser.add_argument("command", choices=["setup", "serve", "worker", "tick", "backup"])
    parser.add_argument("--output", help="New backup database path")
    args = parser.parse_args()
    if args.command == "setup":
        destination = Path(".env")
        if destination.exists():
            parser.error(".env already exists; it was not overwritten.")
        password = getpass.getpass("Choose an admin password (12+ characters): ")
        if len(password) < 12:
            parser.error("Use at least 12 characters.")
        if password != getpass.getpass("Confirm password: "):
            parser.error("Passwords did not match.")
        values = {"APP_SECRET": secrets.token_hex(32), "ADMIN_PASSWORD_HASH": generate_password_hash(password), "ADMIN_USERNAME": "bst",
                  "DATABASE_PATH": "var/blog.sqlite3", "SITE_URL": "http://localhost:8080", "COOKIE_SECURE": "false", "AI_PROVIDER": "disabled",
                  "BLOG_UID": str(os.getuid()), "BLOG_GID": str(os.getgid())}
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as output:
            output.write("\n".join(k+"="+shlex.quote(v) for k,v in values.items())+"\n")
        Path("var").mkdir(mode=0o700, exist_ok=True)
        print("Created restricted .env. Load it with: set -a; . ./.env; set +a")
        return
    app = create_app()
    path = app.config["DATABASE"]
    if args.command == "serve":
        app.run(host="127.0.0.1", port=8080, debug=False)
    elif args.command == "backup":
        if not args.output:
            parser.error("--output is required")
        target = Path(args.output)
        if target.exists():
            parser.error("Backup destination already exists; choose a new path.")
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(target)) as destination:
            source.backup(destination)
        print("Database backed up to "+str(target))
    else:
        while True:
            kind = os.environ.get("AI_PROVIDER", "disabled")
            with connect(path) as db:
                db.execute("INSERT INTO worker_heartbeats VALUES (?,?) ON CONFLICT(kind) DO UPDATE SET last_seen=excluded.last_seen", (kind, now()))
            published = publish_due(path)
            if os.environ.get("AI_PROVIDER", "disabled") in ("codex", "cursor"):
                queue_scheduled(path)
                job = process_one(path)
            else:
                job = None
            with connect(path) as db:
                db.execute("UPDATE worker_heartbeats SET last_seen=? WHERE kind=?", (now(), kind))
            print(json.dumps({"published": published, "job": job}), flush=True)
            if args.command == "tick":
                break
            time.sleep(30)


if __name__ == "__main__":
    main()
