"""Private runtime bootstrap and live HTTP verification; never print credentials."""
import argparse
import http.cookiejar
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash


def initialize(directory):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    app_secret = directory / "app-secret"
    password_hash = directory / "admin-password-hash"
    if app_secret.exists() or password_hash.exists():
        if not app_secret.exists() or not password_hash.exists():
            raise RuntimeError("Runtime secrets are incomplete. Restore them before deploying; nothing was overwritten.")
        if len(app_secret.read_text().strip()) < 32 or not password_hash.read_text().strip():
            raise RuntimeError("Existing runtime secrets are invalid; nothing was overwritten.")
        print("Existing runtime credentials preserved.")
        return
    password = secrets.token_urlsafe(32)
    values = {"initial-admin-password": password, "app-secret": secrets.token_hex(32),
              "admin-password-hash": generate_password_hash(password)}
    for name, value in values.items():
        descriptor = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as output:
            output.write(value + "\n")
    print("Runtime credentials created in the private volume. No credentials are included in this output.")


class LoginForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.csrf = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("name") == "csrf":
            self.csrf = attrs.get("value")


def verify(url, directory):
    url = url.rstrip("/")
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    with opener.open(url + "/health", timeout=10) as response:
        if json.load(response).get("status") != "ok":
            raise RuntimeError("The live database health check failed.")
    with opener.open(url + "/", timeout=10) as response:
        if b"<!doctype html>" not in response.read().lower():
            raise RuntimeError("The public journal did not return HTML.")
    try:
        opener.open(url + "/api/state", timeout=10)
    except urllib.error.HTTPError as error:
        status = error.code
        error.close()
        if status != 401:
            raise RuntimeError("Unexpected anonymous studio response.") from None
    else:
        raise RuntimeError("The private studio is accessible without authentication.")
    directory = Path(directory)
    initial = directory / "initial-admin-password"
    if not initial.exists() or not check_password_hash((directory / "admin-password-hash").read_text().strip(), initial.read_text().strip()):
        print("Public health and authentication boundary verified. Initial-password login probe skipped after credential rotation.")
        return
    with opener.open(url + "/login", timeout=10) as response:
        form = LoginForm()
        form.feed(response.read().decode())
    if not form.csrf:
        raise RuntimeError("The login page did not provide CSRF protection.")
    data = urllib.parse.urlencode({"csrf": form.csrf, "username": os.environ.get("ADMIN_USERNAME", "bst"),
                                  "password": initial.read_text().strip()}).encode()
    with opener.open(urllib.request.Request(url + "/login", data=data), timeout=10) as response:
        if urllib.parse.urlsplit(response.url).path != "/studio":
            raise RuntimeError("The live studio login did not succeed.")
    with opener.open(url + "/api/state", timeout=10) as response:
        state = json.load(response)
        if not all(key in state for key in ("csrf", "articles", "workers")):
            raise RuntimeError("The authenticated studio did not return its data.")
    print("Live journal, database health, anonymous access protection, and studio login verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "verify"])
    parser.add_argument("--directory", default="/run/blog-config")
    parser.add_argument("--url")
    args = parser.parse_args()
    if args.command == "init":
        initialize(args.directory)
    else:
        if not args.url:
            parser.error("--url is required for verification")
        verify(args.url, args.directory)


if __name__ == "__main__":
    main()
