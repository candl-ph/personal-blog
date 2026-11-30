import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlsplit

from markdown_it import MarkdownIt

from .db import article, now

MARKDOWN = MarkdownIt("js-default", {"html": False})
CONTENT_FIELDS = ("title", "slug", "summary", "body", "niche_id", "author", "sources", "contribution")


class Invalid(ValueError):
    pass


class Conflict(Invalid):
    pass


def text(value, limit, label, required=False):
    if not isinstance(value, str):
        raise Invalid(f"{label} must be text.")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise Invalid(f"{label} must contain {'1' if required else '0'}–{limit} characters.")
    return value


def web_url(value):
    value = text(value, 2000, "URL", True)
    try:
        parsed = urlsplit(value)
        parsed.port
    except ValueError:
        raise Invalid("Use a valid HTTP or HTTPS URL and port.") from None
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise Invalid("Use a complete HTTP or HTTPS URL without embedded credentials.")
    return value


def slugify(value):
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:100] or "untitled"


def sources(value):
    if not isinstance(value, list) or len(value) > 20:
        raise Invalid("Use up to 20 sources.")
    result = []
    for entry in value:
        if not isinstance(entry, dict):
            raise Invalid("Each source needs a title and URL.")
        result.append({"title": text(entry.get("title", ""), 300, "Source title", True),
                       "url": web_url(entry.get("url", "")),
                       "excerpt": text(entry.get("excerpt", ""), 5000, "Source excerpt")})
    return result


def validate_article(db, data, old=None):
    if not isinstance(data, dict):
        raise Invalid("Expected an article object.")
    result = {}
    for key, limit in (("title", 200), ("summary", 500), ("body", 100000), ("author", 100), ("contribution", 5000)):
        result[key] = text(data.get(key, ""), limit, key.capitalize(), key in ("title", "author"))
    result["slug"] = slugify(text(data.get("slug") or result["title"], 200, "Slug", True))
    if old and old["published_content"] and result["slug"] != old["slug"]:
        raise Invalid("A published article keeps its URL. Create a new article to use another URL.")
    existing = db.execute("SELECT id FROM articles WHERE slug=?", (result["slug"],)).fetchone()
    if existing and (not old or existing["id"] != old["id"]):
        raise Invalid("That URL is already in use. Choose a different slug.")
    niche_id = data.get("niche_id")
    if niche_id is not None and (type(niche_id) is not int or not db.execute("SELECT 1 FROM niches WHERE id=?", (niche_id,)).fetchone()):
        raise Invalid("Choose an existing niche.")
    result["niche_id"] = niche_id
    result["sources"] = json.dumps(sources(data.get("sources", [])))
    return result


def create_article(db, data, origin="manual"):
    values = validate_article(db, data)
    stamp = now()
    cols = list(values) + ["origin", "status", "created_at", "updated_at"]
    cur = db.execute(f"INSERT INTO articles ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                     list(values.values()) + [origin, "review" if origin != "manual" else "draft", stamp, stamp])
    return cur.lastrowid


def fingerprint(row):
    return hashlib.sha256(json.dumps({k: row[k] for k in CONTENT_FIELDS}, sort_keys=True).encode()).hexdigest()


def tokens(value):
    return re.findall(r"\w+", value.lower())


def cosine(a, b):
    x, y = Counter(a), Counter(b)
    denominator = math.sqrt(sum(v*v for v in x.values()) * sum(v*v for v in y.values()))
    return sum(v*y[k] for k, v in x.items()) / denominator if denominator else 0


def compare(a, b):
    def shingles(words):
        return {tuple(words[i:i+5]) for i in range(max(0, len(words)-4))}
    x, y = tokens(a), tokens(b)
    xs, ys = shingles(x), shingles(y)
    # A long reused passage in a much longer source is still a useful warning.
    phrase = len(xs & ys) / min(len(xs), len(ys)) if xs and ys else 0
    return max(phrase, cosine(x, y)), x == y and bool(x)


def overlap(db, row):
    candidate = f"{row['title']} {row['summary']} {row['body']}"
    matches = []
    for other in db.execute("SELECT * FROM articles WHERE id != ?", (row["id"],)):
        score, exact = compare(candidate, f"{other['title']} {other['summary']} {other['body']}")
        title_score, _ = compare(row["title"], other["title"])
        if score >= .4 or title_score >= .7:
            matches.append({"id": other["id"], "title": other["title"], "score": round(score, 3),
                            "kind": "exact" if exact else "article", "flagged": exact or score >= .78 or title_score >= .9})
    for source in json.loads(row["sources"]):
        if len(tokens(source.get("excerpt", ""))) < 15:
            continue
        score, exact = compare(row["body"], source["excerpt"])
        if score >= .4:
            matches.append({"title": source["title"], "score": round(score, 3), "kind": "source",
                            "flagged": exact or score >= .78})
    return {"matches": sorted(matches, key=lambda m: m["score"], reverse=True),
            "flagged": any(m["flagged"] for m in matches),
            "note": "Checks wording against your article archive and saved source excerpts. This is not a web-wide plagiarism or semantic uniqueness guarantee."}


def approve(db, row, acknowledged=False):
    if len(row["body"].strip()) < 80:
        raise Invalid("Write at least 80 characters before approving this article.")
    if row["origin"] != "manual" and (not row["contribution"].strip() or not json.loads(row["sources"])):
        raise Invalid("Add your original contribution and at least one source before approving an AI draft.")
    report = overlap(db, row)
    if report["flagged"] and (not acknowledged or not row["contribution"].strip()):
        raise Invalid("Review the overlap report, add your original contribution, and acknowledge the flagged overlap.")
    db.execute("UPDATE articles SET status='approved', approved_hash=?, scheduled_at=NULL WHERE id=?",
               (fingerprint(row), row["id"]))
    return report


def schedule_at(value):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError()
        stamp = stamp.astimezone(timezone.utc)
        if stamp <= datetime.now(timezone.utc):
            raise ValueError()
        return stamp.isoformat(timespec="seconds")
    except (ValueError, TypeError, AttributeError):
        raise Invalid("Choose a future date and time with a timezone.") from None


def publish(db, row):
    if row["status"] not in ("approved", "scheduled") or row["approved_hash"] != fingerprint(row):
        raise Invalid("Approve the current revision before publishing.")
    result = article(row)
    result["status"] = "published"
    result["published_at"] = row["published_at"] or now()
    niche = db.execute("SELECT name FROM niches WHERE id=?", (row["niche_id"],)).fetchone()
    result["niche"] = niche[0] if niche else "Notes"
    db.execute("UPDATE articles SET published_content=?, published_at=?, status='published', scheduled_at=NULL WHERE id=?",
               (json.dumps(result), result["published_at"], row["id"]))


def publish_due(path):
    from .db import connect
    count = 0
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        for row in db.execute("SELECT * FROM articles WHERE status='scheduled' AND scheduled_at<=?", (now(),)).fetchall():
            try:
                publish(db, row)
                count += 1
            except Invalid:
                db.execute("UPDATE articles SET status='review', scheduled_at=NULL WHERE id=?", (row["id"],))
    return count
