#!/usr/bin/env python3
"""Create unpublished Ghost drafts from Hashnode Markdown or the public API."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import jwt
from markdown_it import MarkdownIt

HASHNODE_HOST = "christiquis.hashnode.dev"
HASHNODE_GQL = "https://gql.hashnode.com"
HASHNODE_SITE = f"https://{HASHNODE_HOST}"
FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?(.*)\Z", re.S)
DATE_RE = re.compile(
    r"[A-Za-z]{3} ([A-Za-z]{3} \d{1,2} \d{4} \d{2}:\d{2}:\d{2}) GMT([+-]\d{4})"
)
MARKDOWN = MarkdownIt("commonmark", {"html": True})

TAG_NICHES = {
    "reactjs": "React",
    "react": "React",
    "protected-routes": "React",
    "redux": "React",
    "usestate": "React",
    "optimization": "React",
    "controlled-and-uncontrolled-components": "React",
    "crud-operations": "React",
    "javascript": "JavaScript",
    "interview": "Interview practice",
    "leetcode": "Interview practice",
    "nodejs": "Node.js",
    "graphql": "APIs",
    "sequelize": "Node.js",
    "mysql": "APIs",
    "slack": "APIs",
    "tutorial": "Node.js",
    "aws": "DevOps",
    "vite": "DevOps",
    "ec2-instance": "AWS",
    "raspberry-pi": "Raspberry Pi",
    "raspberrypi": "Raspberry Pi",
    "docker": "DevOps",
    "day1": "Learning",
    "hashnode": "Learning",
}

NICHE_PRIORITY = (
    "React",
    "JavaScript",
    "Interview practice",
    "Node.js",
    "APIs",
    "DevOps",
    "AWS",
    "Raspberry Pi",
    "Learning",
)


class ImportErrorMessage(RuntimeError):
    pass


def parse_frontmatter(text_value):
    match = FRONTMATTER.match(text_value)
    if not match:
        raise ImportErrorMessage("Expected Hashnode frontmatter delimited by ---.")
    fields, body = {}, match.group(2).strip("\n")
    for line in match.group(1).splitlines():
        if ":" not in line or line[:1] in " \t":
            continue
        key, _, value = line.partition(":")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        fields[key.strip()] = value
    tags = [item.strip() for item in fields.get("tags", "").split(",") if item.strip()]
    slug = slugify(fields.get("slug") or fields.get("title") or "")
    if not fields.get("title") or not slug or not body:
        raise ImportErrorMessage("Hashnode file is missing title, slug, or body.")
    return {
        "title": fields["title"].strip(),
        "slug": slug,
        "cuid": (fields.get("cuid") or "").strip(),
        "tags": tags,
        "published_at": parse_hashnode_date(fields.get("datePublished", "")),
        "body": body,
        "hashnode_url": f"{HASHNODE_SITE}/{slug}",
    }


def slugify(value):
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return slug[:191]


def parse_hashnode_date(value):
    value = (value or "").strip()
    if not value:
        return None
    match = DATE_RE.search(value)
    if match:
        return datetime.strptime(match.group(1) + match.group(2), "%b %d %Y %H:%M:%S%z").astimezone(
            timezone.utc
        ).isoformat(timespec="seconds")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ImportErrorMessage("datePublished must be a Hashnode or ISO-8601 timestamp.") from error
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).isoformat(timespec="seconds")


def ghost_tags(tags):
    mapped = []
    for tag in tags:
        mapped.append(tag)
        pretty = TAG_NICHES.get(tag.casefold())
        if pretty:
            mapped.append(pretty)
    # Keep niche-style names first, then original slugs, unique and stable.
    ordered = [name for name in NICHE_PRIORITY if name in mapped]
    for name in mapped:
        if name not in ordered:
            ordered.append(name)
    return [{"name": name} for name in ordered]


def posts_from_directory(source):
    source = Path(source)
    if not source.is_dir():
        raise ImportErrorMessage(f"Hashnode import folder not found: {source}")
    files = sorted(source.glob("*.md"))
    if not files:
        raise ImportErrorMessage(f"No Markdown files found in {source}")
    return [parse_frontmatter(path.read_text(encoding="utf-8")) for path in files]


def posts_from_hashnode_api(host=HASHNODE_HOST):
    posts, cursor = [], None
    query = """
    query Posts($host: String!, $after: String) {
      publication(host: $host) {
        posts(first: 20, after: $after) {
          pageInfo { hasNextPage endCursor }
          edges {
            node {
              title slug cuid publishedAt
              tags { name slug }
              content { markdown }
            }
          }
        }
      }
    }
    """
    while True:
        payload = json.dumps({
            "query": query,
            "variables": {"host": host, "after": cursor},
        }).encode()
        request = urllib.request.Request(
            HASHNODE_GQL, data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "personal-blog-hashnode-import"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.load(response)
        if body.get("errors"):
            raise ImportErrorMessage("Hashnode GraphQL error: " + json.dumps(body["errors"]))
        publication = (body.get("data") or {}).get("publication")
        if not publication:
            raise ImportErrorMessage(f"No Hashnode publication found for host {host}.")
        connection = publication["posts"]
        for edge in connection["edges"]:
            node = edge["node"]
            tags = [item.get("slug") or item.get("name") for item in (node.get("tags") or []) if item]
            markdown = ((node.get("content") or {}).get("markdown") or "").strip()
            if not markdown:
                continue
            posts.append({
                "title": node["title"],
                "slug": slugify(node.get("slug") or node["title"]),
                "cuid": node.get("cuid") or "",
                "tags": tags,
                "published_at": parse_hashnode_date(node.get("publishedAt") or ""),
                "body": markdown,
                "hashnode_url": f"{HASHNODE_SITE}/{slugify(node.get('slug') or node['title'])}",
            })
        if not connection["pageInfo"]["hasNextPage"]:
            break
        cursor = connection["pageInfo"]["endCursor"]
    if not posts:
        raise ImportErrorMessage("Hashnode API returned no posts with Markdown.")
    return posts


def admin_token(api_key):
    if ":" not in api_key:
        raise ImportErrorMessage("GHOST_ADMIN_API_KEY must be the Admin API Key id:secret pair.")
    key_id, secret = api_key.split(":", 1)
    try:
        raw = bytes.fromhex(secret)
    except ValueError as error:
        raise ImportErrorMessage("GHOST_ADMIN_API_KEY secret must be hex.") from error
    now = int(time.time())
    return jwt.encode(
        {"iat": now, "exp": now + 5 * 60, "aud": "/admin/"},
        raw,
        algorithm="HS256",
        headers={"alg": "HS256", "kid": key_id, "typ": "JWT"},
    )


def ghost_request(url, api_key, method="GET", payload=None):
    headers = {
        "Authorization": "Ghost " + admin_token(api_key),
        "Accept": "application/json",
        "Accept-Version": "v5.0",
        "User-Agent": "personal-blog-hashnode-import",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status == 204:
                return {}
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")
        raise ImportErrorMessage(f"Ghost Admin API {error.code} for {url}: {detail}") from None


def existing_slugs(ghost_url, api_key, request=ghost_request):
    slugs, page = set(), 1
    while True:
        query = urllib.parse.urlencode({"limit": 100, "page": page, "fields": "slug"})
        body = request(f"{ghost_url}/ghost/api/admin/posts/?{query}", api_key)
        posts = body.get("posts") or []
        slugs.update(post["slug"] for post in posts if post.get("slug"))
        pages = ((body.get("meta") or {}).get("pagination") or {}).get("pages") or 1
        if page >= pages:
            return slugs
        page += 1


def html_from_markdown(body):
    return MARKDOWN.render(body)


def ghost_post_payload(post):
    html = html_from_markdown(post["body"])
    source_note = (
        f'<p><em>Originally published on '
        f'<a href="{post["hashnode_url"]}">{post["hashnode_url"]}</a>'
    )
    if post.get("cuid"):
        source_note += f' (Hashnode cuid {post["cuid"]})'
    source_note += ".</em></p>"
    payload = {
        "title": post["title"][:255],
        "slug": post["slug"],
        "status": "draft",
        "tags": ghost_tags(post["tags"]),
        "html": html + source_note,
        "canonical_url": post["hashnode_url"],
    }
    if post.get("published_at"):
        payload["created_at"] = post["published_at"]
        payload["published_at"] = post["published_at"]
    return {"posts": [payload]}


def import_posts(posts, ghost_url, api_key, request=ghost_request, slugs=None):
    ghost_url = ghost_url.rstrip("/")
    known = slugs if slugs is not None else existing_slugs(ghost_url, api_key, request=request)
    imported, skipped = [], []
    for post in posts:
        if post["slug"] in known:
            skipped.append({"slug": post["slug"], "title": post["title"]})
            continue
        body = request(
            f"{ghost_url}/ghost/api/admin/posts/?source=html",
            api_key,
            method="POST",
            payload=ghost_post_payload(post),
        )
        created = (body.get("posts") or [{}])[0]
        if created.get("status") and created["status"] != "draft":
            raise ImportErrorMessage(
                f"Refusing to continue: Ghost stored {post['slug']} as {created['status']}, not draft."
            )
        known.add(post["slug"])
        imported.append({"slug": post["slug"], "title": post["title"], "id": created.get("id")})
    return {"imported": imported, "skipped": skipped}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="Folder of Hashnode Markdown files. Omit to use the public Hashnode API.")
    parser.add_argument("--ghost-url", default=os.environ.get("GHOST_URL", "https://blog.christiquis.pw"))
    parser.add_argument("--host", default=HASHNODE_HOST, help="Hashnode publication host for the API fallback.")
    args = parser.parse_args(argv)
    api_key = os.environ.get("GHOST_ADMIN_API_KEY", "").strip()
    if not api_key:
        parser.error("Set GHOST_ADMIN_API_KEY to a Ghost Admin API Key (id:secret).")
    try:
        posts = posts_from_directory(args.source) if args.source else posts_from_hashnode_api(args.host)
        result = import_posts(posts, args.ghost_url, api_key)
    except ImportErrorMessage as error:
        parser.error(str(error))
    print(json.dumps({
        "imported": len(result["imported"]),
        "skipped": len(result["skipped"]),
        "slugs": [item["slug"] for item in result["imported"]],
        "skipped_slugs": [item["slug"] for item in result["skipped"]],
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
