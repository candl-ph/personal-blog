import hmac
import io
import json
import os
import secrets
import time
import zipfile
from datetime import timedelta
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element, SubElement, tostring

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, session, url_for
from markupsafe import Markup
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash

from .db import article, connect, initialize, now, settings
from .editorial import (Conflict, Invalid, MARKDOWN, approve, create_article, fingerprint,
                        overlap, publish, schedule_at, sources, text, validate_article, web_url)


def runtime_secret(name):
    path = os.environ.get(name + "_FILE")
    if path:
        try:
            return Path(path).read_text().strip()
        except OSError:
            raise RuntimeError(f"Cannot read the configured {name}_FILE.") from None
    return os.environ.get(name)


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=runtime_secret("APP_SECRET"), ADMIN_PASSWORD_HASH=runtime_secret("ADMIN_PASSWORD_HASH"),
        ADMIN_USERNAME=os.environ.get("ADMIN_USERNAME", "bst"),
        DATABASE=os.environ.get("DATABASE_PATH", "var/blog.sqlite3"), SITE_URL=os.environ.get("SITE_URL", "http://localhost:8080").rstrip("/"),
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "true").lower() == "true",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12), MAX_CONTENT_LENGTH=256 * 1024,
    )
    if config:
        app.config.update(config)
    if not app.config["SECRET_KEY"] or len(app.config["SECRET_KEY"]) < 32 or app.config["SECRET_KEY"].startswith("replace-") or not app.config["ADMIN_PASSWORD_HASH"]:
        raise RuntimeError("Run `python -m blog setup` and load .env before starting. APP_SECRET (32+ characters) and ADMIN_PASSWORD_HASH are required.")
    if not app.config["ADMIN_USERNAME"].strip() or len(app.config["ADMIN_USERNAME"]) > 100:
        raise RuntimeError("ADMIN_USERNAME must contain 1 to 100 characters.")
    web_url(app.config["SITE_URL"])
    site_address = urlsplit(app.config["SITE_URL"])
    if site_address.path or site_address.query or site_address.fragment:
        raise RuntimeError("SITE_URL must be the site's HTTP(S) origin without a path, query or fragment.")
    initialize(app.config["DATABASE"])

    def db():
        return connect(app.config["DATABASE"])

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def check_csrf():
        token = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
        if not token or not hmac.compare_digest(token, session.get("csrf", "")):
            abort(403, "Your session expired. Reload the page and try again.")

    def private(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if not session.get("admin"):
                abort(401)
            if request.method not in ("GET", "HEAD"):
                check_csrf()
            return fn(*args, **kwargs)
        return wrapped

    def payload():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise Invalid("Send a JSON object.")
        return data

    def current(conn, ident, data=None):
        row = conn.execute("SELECT * FROM articles WHERE id=?", (ident,)).fetchone()
        if row is None:
            abort(404)
        if data is not None and data.get("version") != row["version"]:
            raise Conflict("This article changed in another tab. Reload before saving.")
        return row

    def published(conn):
        return [json.loads(r[0]) for r in conn.execute(
            "SELECT published_content FROM articles WHERE published_content IS NOT NULL ORDER BY published_at DESC, id DESC")]

    @app.errorhandler(Invalid)
    def invalid(error):
        return jsonify(error=str(error)), 409 if isinstance(error, Conflict) else 400

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):
            return jsonify(error=error.description), error.code
        return render_template("error.html", code=error.code, message=error.description), error.code

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' https:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if request.path.startswith(("/api/", "/studio", "/login")):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @app.context_processor
    def context():
        with db() as conn:
            return {"site": settings(conn), "csrf": csrf_token, "site_url": app.config["SITE_URL"]}

    @app.get("/")
    def home():
        query, category = request.args.get("q", "").strip()[:200], request.args.get("niche", "")
        with db() as conn:
            posts = published(conn)
        categories = sorted({p["niche"] for p in posts})
        posts = [p for p in posts if (not category or p["niche"] == category)
                 and (not query or query.casefold() in (p["title"]+" "+p["summary"]+" "+p["body"]).casefold())]
        return render_template("home.html", posts=posts, categories=categories, query=query, category=category)

    @app.get("/articles/<slug>")
    def read_article(slug):
        with db() as conn:
            row = conn.execute("SELECT published_content FROM articles WHERE slug=? AND published_content IS NOT NULL", (slug,)).fetchone()
        if row is None:
            abort(404)
        post = json.loads(row[0])
        return render_template("article.html", post=post, content=Markup(MARKDOWN.render(post["body"])))

    @app.get("/feed.xml")
    def feed():
        with db() as conn:
            posts, site = published(conn), settings(conn)
        root = Element("rss", version="2.0")
        channel = SubElement(root, "channel")
        for name, value in (("title", site["title"]), ("link", app.config["SITE_URL"]), ("description", site["description"])):
            SubElement(channel, name).text = value
        for post in posts[:50]:
            item = SubElement(channel, "item")
            link = app.config["SITE_URL"] + "/articles/" + post["slug"]
            for name, value in (("title", post["title"]), ("link", link), ("guid", link), ("description", post["summary"])):
                SubElement(item, name).text = value
        return Response(tostring(root, encoding="utf-8", xml_declaration=True), mimetype="application/rss+xml")

    @app.get("/sitemap.xml")
    def sitemap():
        with db() as conn:
            posts = published(conn)
        root = Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
        for path in [""] + ["/articles/"+p["slug"] for p in posts]:
            SubElement(SubElement(root, "url"), "loc").text = app.config["SITE_URL"] + path
        return Response(tostring(root, encoding="utf-8", xml_declaration=True), mimetype="application/xml")

    @app.get("/robots.txt")
    def robots():
        return Response("User-agent: *\nDisallow: /studio\nDisallow: /api/\nDisallow: /login\nSitemap: "+app.config["SITE_URL"]+"/sitemap.xml\n", mimetype="text/plain")

    @app.get("/health")
    def health():
        with db() as conn:
            conn.execute("SELECT 1").fetchone()
        return jsonify(status="ok")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return render_template("login.html", error=None)
        check_csrf()
        address = request.remote_addr or "unknown"
        stamp = time.time()
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM login_attempts WHERE since<?", (stamp-900,))
            attempt = conn.execute("SELECT * FROM login_attempts WHERE address=?", (address,)).fetchone()
            if attempt and attempt["attempts"] >= 10:
                return render_template("login.html", error="Too many attempts. Try again in 15 minutes."), 429
            password_valid = check_password_hash(app.config["ADMIN_PASSWORD_HASH"], request.form.get("password", "")[:1000])
            username_valid = hmac.compare_digest(request.form.get("username", "").encode(), app.config["ADMIN_USERNAME"].encode())
            if not (username_valid and password_valid):
                conn.execute("INSERT INTO login_attempts VALUES (?,1,?) ON CONFLICT(address) DO UPDATE SET attempts=attempts+1", (address, stamp))
                return render_template("login.html", error="Username or password did not match."), 401
            conn.execute("DELETE FROM login_attempts WHERE address=?", (address,))
        session.clear()
        session.update(admin=True, csrf=secrets.token_urlsafe(32))
        session.permanent = True
        return redirect("/studio")

    @app.get("/studio")
    def studio():
        if not session.get("admin"):
            return redirect("/login")
        return render_template("studio.html")

    @app.post("/api/logout")
    @private
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/state")
    @private
    def state():
        with db() as conn:
            niches = [dict(r) for r in conn.execute("SELECT * FROM niches ORDER BY id")]
            for niche in niches:
                niche["feeds"] = json.loads(niche["feeds"])
            return jsonify(csrf=csrf_token(), site=settings(conn), niches=niches,
                articles=[article(r) for r in conn.execute("SELECT * FROM articles ORDER BY updated_at DESC,id DESC")],
                jobs=[dict(r) for r in conn.execute("SELECT jobs.*, niches.name AS niche FROM jobs JOIN niches ON niches.id=jobs.niche_id ORDER BY jobs.id DESC LIMIT 40")],
                workers=[dict(r) for r in conn.execute("SELECT * FROM worker_heartbeats ORDER BY last_seen DESC")],
                provider=os.environ.get("AI_PROVIDER", "disabled"))

    @app.post("/api/articles")
    @private
    def new_article():
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            ident = create_article(conn, payload())
            return jsonify(article(current(conn, ident))), 201

    @app.put("/api/articles/<int:ident>")
    @private
    def save_article(ident):
        data = payload()
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            old = current(conn, ident, data)
            values = validate_article(conn, data, old)
            if all(values[k] == old[k] for k in values):
                return jsonify(article(old))
            conn.execute(f"UPDATE articles SET {','.join(k+'=?' for k in values)}, status='draft', approved_hash=NULL, scheduled_at=NULL, version=version+1, updated_at=? WHERE id=?",
                         list(values.values())+[now(), ident])
            return jsonify(article(current(conn, ident)))

    @app.post("/api/articles/<int:ident>/<action>")
    @private
    def article_action(ident, action):
        data = payload()
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = current(conn, ident, data)
            if action == "check":
                return jsonify(overlap(conn, row))
            if action == "approve":
                approve(conn, row, data.get("acknowledge") is True)
            elif action == "publish":
                publish(conn, row)
            elif action == "schedule":
                if row["status"] not in ("approved", "scheduled") or row["approved_hash"] != fingerprint(row):
                    raise Invalid("Approve this revision before scheduling.")
                stamp = schedule_at(data.get("scheduled_at"))
                conn.execute("UPDATE articles SET status='scheduled', scheduled_at=? WHERE id=?", (stamp, ident))
            elif action == "unschedule":
                if row["status"] != "scheduled":
                    raise Invalid("This article is not scheduled.")
                conn.execute("UPDATE articles SET status='approved', scheduled_at=NULL WHERE id=?", (ident,))
            else:
                abort(404)
            conn.execute("UPDATE articles SET version=version+1, updated_at=? WHERE id=?", (now(), ident))
            return jsonify(article(current(conn, ident)))

    @app.post("/api/preview")
    @private
    def preview():
        return jsonify(html=MARKDOWN.render(text(payload().get("body", ""), 100000, "Body")))

    @app.put("/api/settings")
    @private
    def save_settings():
        data = payload()
        result = {k: text(data.get(k, ""), n, k, True) for k, n in (("title", 100), ("description", 300), ("author", 100), ("about", 2000))}
        with db() as conn:
            conn.execute("UPDATE settings SET data=? WHERE id=1", (json.dumps(result),))
        return jsonify(result)

    @app.route("/api/niches", methods=["POST"])
    @app.route("/api/niches/<int:ident>", methods=["PUT"])
    @private
    def save_niche(ident=None):
        data = payload()
        values = {k: text(data.get(k, ""), n, k, k == "name") for k, n in (("name", 100), ("audience", 1000), ("tone", 1000), ("exclusions", 2000))}
        feeds = data.get("feeds", [])
        if not isinstance(feeds, list) or len(feeds) > 10:
            raise Invalid("Use up to 10 trusted feed URLs.")
        values["feeds"] = json.dumps(list(dict.fromkeys(web_url(f) for f in feeds)))
        interval = data.get("interval_hours", 168)
        if type(interval) is not int or not 24 <= interval <= 8760:
            raise Invalid("Draft interval must be 24–8760 hours.")
        values.update(interval_hours=interval, enabled=int(data.get("enabled") is True))
        if values["enabled"] and not feeds:
            raise Invalid("Add at least one trusted feed before enabling automation.")
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if ident:
                old = conn.execute("SELECT * FROM niches WHERE id=?", (ident,)).fetchone()
                if not old:
                    abort(404)
                conn.execute(f"UPDATE niches SET {','.join(k+'=?' for k in values)}, next_run_at=? WHERE id=?",
                             list(values.values())+[old["next_run_at"] if old["enabled"] and values["enabled"] else None, ident])
            else:
                conn.execute(f"INSERT INTO niches ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", list(values.values()))
        return jsonify(ok=True)

    @app.post("/api/niches/<int:ident>/generate")
    @private
    def generate(ident):
        from .automation import enqueue
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            niche = conn.execute("SELECT * FROM niches WHERE id=?", (ident,)).fetchone()
            if not niche:
                abort(404)
            if not json.loads(niche["feeds"]):
                raise Invalid("Add a trusted RSS or Atom feed first.")
            if os.environ.get("AI_PROVIDER", "disabled") not in ("codex", "cursor"):
                raise Invalid("Configure AI_PROVIDER and authenticate its CLI on the worker host first.")
            return jsonify(job_id=enqueue(conn, ident)), 202

    @app.get("/api/export")
    @private
    def export():
        output = io.BytesIO()
        with db() as conn, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("settings.json", json.dumps(settings(conn), indent=2))
            archive.writestr("niches.json", json.dumps([dict(r) for r in conn.execute("SELECT * FROM niches")], indent=2))
            for row in conn.execute("SELECT * FROM articles"):
                post = article(row)
                archive.writestr(post["slug"]+".md", "# "+post["title"]+"\n\n"+post["body"]+"\n")
                archive.writestr(post["slug"]+".json", json.dumps(dict(row), indent=2))
        return Response(output.getvalue(), mimetype="application/zip", headers={"Content-Disposition": 'attachment; filename="personal-blog-export.zip"'})

    return app
