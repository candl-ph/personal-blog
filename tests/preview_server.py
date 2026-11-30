"""Disposable fixture server for browser tests. Never uses the real blog database."""
import sys
import os
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from werkzeug.security import generate_password_hash

from blog import create_app
from blog.db import connect
from blog.editorial import approve, create_article, publish

temp = tempfile.TemporaryDirectory(prefix="blog-preview-")
app = create_app({"DATABASE":str(Path(temp.name)/"preview.sqlite3"), "SECRET_KEY":"browser-tests-only-secret-32-characters", "ADMIN_PASSWORD_HASH":generate_password_hash("browser-test-password",method="pbkdf2:sha256:1000"), "SESSION_COOKIE_SECURE":False, "SITE_URL":"http://127.0.0.1:8787"})
with connect(app.config["DATABASE"]) as db:
    first = create_article(db, {"title":"When a backup became a recovery plan", "summary":"The useful difference between having a copy and knowing you can restore it.", "body":"## Start with the restore\n\nA backup is a starting point. A recovery exercise is how you discover whether your assumptions hold.\n\n1. Choose an isolated destination.\n2. Restore a recent copy.\n3. Check real records and expected behavior.\n\n```sh\n# Run checks against an isolated test service.\npython -m unittest discover\n```\n\nWrite down what happened, including what surprised you. This is illustrative content for the development preview.", "author":"Chris Tiquis", "niche_id":1})
    row=db.execute("SELECT * FROM articles WHERE id=?",(first,)).fetchone();approve(db,row)
    publish(db,db.execute("SELECT * FROM articles WHERE id=?",(first,)).fetchone())
    create_article(db, {"title":"Small tools, fewer repeated steps", "summary":"An idea for turning everyday friction into something useful.", "body":"An unfinished personal note. This fixture stays private until approved and published.", "author":"Chris Tiquis", "niche_id":1})

if __name__ == "__main__":
    app.run(host=os.environ.get("BROWSER_HOST", "127.0.0.1"),port=8787,debug=False)
