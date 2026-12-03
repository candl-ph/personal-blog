import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import import_hashnode as importer

SAMPLE = """---
title: "Day 1 of Creating a blog"
datePublished: Sun May 04 2025 10:40:10 GMT+0000 (Coordinated Universal Time)
cuid: cma9iswm2000x09jr6k8h3erk
slug: day-1-of-creating-a-blog
tags: day1, raspberry-pi

---

Today marked the beginning of my project.

The rest of the post stays in Markdown.
"""

QUOTED = """---
title: "How to Deploy a Vite "Hello World" App on AWS EC2 Step-by-Step"
datePublished: Sun May 18 2025 14:18:40 GMT+0000 (Coordinated Universal Time)
cuid: cmatqrtal000d09ld2gfggire
slug: how-to-deploy-a-vite-hello-world-app-on-aws-ec2-step-by-step
tags: aws, vite, ec2-instance

---

Vite on EC2.
"""


class FakeResponse(io.BytesIO):
    def __init__(self, payload, status=201):
        super().__init__(json.dumps(payload).encode())
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ImportHashnodeTest(unittest.TestCase):
    def test_frontmatter_and_tag_mapping(self):
        post = importer.parse_frontmatter(SAMPLE)
        self.assertEqual(post["slug"], "day-1-of-creating-a-blog")
        self.assertEqual(post["published_at"], "2025-05-04T10:40:10+00:00")
        names = [tag["name"] for tag in importer.ghost_tags(post["tags"])]
        self.assertEqual(names[0], "Raspberry Pi")
        self.assertIn("Learning", names)
        self.assertIn("day1", names)
        quoted = importer.parse_frontmatter(QUOTED)
        self.assertIn("Hello World", quoted["title"])
        self.assertIn("AWS", [tag["name"] for tag in importer.ghost_tags(quoted["tags"])])

    def test_html_payload_is_draft_with_original_date(self):
        post = importer.parse_frontmatter(SAMPLE)
        payload = importer.ghost_post_payload(post)["posts"][0]
        self.assertEqual(payload["status"], "draft")
        self.assertEqual(payload["published_at"], "2025-05-04T10:40:10+00:00")
        self.assertEqual(payload["canonical_url"], "https://christiquis.hashnode.dev/day-1-of-creating-a-blog")
        self.assertIn("<p>", payload["html"])
        self.assertIn("beginning of my project", payload["html"])
        self.assertNotIn("---", payload["html"])

    def test_import_skips_existing_slugs_and_never_sends_published_status(self):
        post = importer.parse_frontmatter(SAMPLE)
        calls = []

        def fake_request(url, api_key, method="GET", payload=None):
            calls.append((url, method, payload))
            if method == "POST":
                created = payload["posts"][0]
                self.assertEqual(created["status"], "draft")
                return {"posts": [{"id": "1", "slug": created["slug"], "status": "draft"}]}
            return {"posts": [{"slug": "already-there"}], "meta": {"pagination": {"pages": 1}}}

        first = importer.import_posts([post], "https://blog.christiquis.pw", "id:" + "ab" * 32, request=fake_request)
        self.assertEqual(len(first["imported"]), 1)
        second = importer.import_posts(
            [post], "https://blog.christiquis.pw", "id:" + "ab" * 32,
            request=fake_request, slugs={post["slug"]},
        )
        self.assertEqual(second["imported"], [])
        self.assertEqual(second["skipped"][0]["slug"], post["slug"])
        self.assertTrue(any(method == "POST" and "/posts/?source=html" in url for url, method, _ in calls))

    def test_directory_and_api_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "cma9iswm2000x09jr6k8h3erk.md").write_text(SAMPLE, encoding="utf-8")
            posts = importer.posts_from_directory(path)
            self.assertEqual(len(posts), 1)
        gql = {
            "data": {
                "publication": {
                    "posts": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "edges": [{
                            "node": {
                                "title": "Day 1 of Creating a blog",
                                "slug": "day-1-of-creating-a-blog",
                                "cuid": "cma9iswm2000x09jr6k8h3erk",
                                "publishedAt": "2025-05-04T10:40:10.000Z",
                                "tags": [{"name": "day1", "slug": "day1"}],
                                "content": {"markdown": "Today marked the beginning of my project."},
                            }
                        }],
                    }
                }
            }
        }
        with patch("urllib.request.urlopen", return_value=FakeResponse(gql, 200)):
            api_posts = importer.posts_from_hashnode_api()
        self.assertEqual(api_posts[0]["slug"], "day-1-of-creating-a-blog")
        self.assertEqual(api_posts[0]["published_at"], "2025-05-04T10:40:10+00:00")

    def test_admin_key_format(self):
        with self.assertRaises(importer.ImportErrorMessage):
            importer.admin_token("not-a-pair")

    def test_cli_requires_admin_key(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(SystemExit):
                importer.main(["--ghost-url", "https://blog.christiquis.pw"])


class DeployGuardTest(unittest.TestCase):
    def test_deploy_script_preserves_fieldnotes_volumes(self):
        root = Path(__file__).resolve().parents[1]
        deploy = (root / "scripts/deploy.sh").read_text(encoding="utf-8")
        compose = (root / "compose.production.yaml").read_text(encoding="utf-8")
        self.assertIn("personal-blog-data", deploy)
        self.assertIn("personal-blog-config", deploy)
        self.assertIn("Refusing --volumes", deploy)
        self.assertNotIn("down --volumes", deploy)
        self.assertNotIn("volume rm", deploy)
        self.assertNotIn("personal-blog-data", compose)
        self.assertIn("ghost:6-alpine", compose)
        self.assertIn("https://blog.christiquis.pw", compose)
        self.assertIn("${BLOG_PORT:-9106}:2368", compose)
        self.assertIn("start_period: ${GHOST_BOOT_START_PERIOD:-1200s}", compose)
        self.assertIn("shared-db", compose)
        self.assertIn("database__connection__host: ${MYSQL_HOST:?Set MYSQL_HOST}", compose)
        self.assertIn("database__connection__port: ${MYSQL_PORT:-3306}", compose)
        self.assertNotIn("image: mysql:", compose)
        self.assertNotIn("ghost-mysql", compose)
        self.assertNotIn("personal-blog-ghost-mysql", compose)
        self.assertIn("/home/bst/infra/personal-blog/ghost-db.env", deploy)
        self.assertIn("Ghost DB env file is missing or unreadable", deploy)
        self.assertIn("Keeping unused bundled MySQL volume personal-blog-ghost-mysql", deploy)
        self.assertIn("stop_bundled_db", deploy)
        self.assertIn("personal-blog_default", deploy)
        self.assertIn("restore_fieldnotes", deploy)
        self.assertIn("docker network connect", deploy)
        self.assertIn("Fieldnotes rollback failed", deploy)
        self.assertIn("http://127.0.0.1:${BLOG_PORT}/", deploy)
        self.assertIn("docker update --restart=no", deploy)
        self.assertNotIn("up -d db --wait", deploy)
        self.assertNotIn("--wait-timeout", deploy)
        self.assertIn("GHOST_BOOT_TIMEOUT", deploy)
        self.assertIn("refuse_half_initialized_ghost_db", deploy)
        self.assertIn("wait_for_ghost_boot", deploy)
        self.assertIn("half-initialized", deploy)
        self.assertIn("Creating table", deploy)
        self.assertNotIn("DROP DATABASE", deploy)
        self.assertNotIn("DROP TABLE", deploy)
        self.assertIn("logs --no-color --tail 150 ghost", deploy)
        self.assertNotIn("BLOG_IMAGE", deploy)
        ci_deploy = (root / ".github/workflows/deploy.yml").read_text(encoding="utf-8")
        self.assertIn("timeout-minutes: 40", ci_deploy)

    def test_deploy_script_fails_when_db_env_missing(self):
        root = Path(__file__).resolve().parents[1]
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GHOST_DB_ENV": str(root / "does-not-exist.env"),
        }
        result = subprocess.run(
            ["bash", str(root / "scripts/deploy.sh")],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Ghost DB env file is missing or unreadable", result.stderr)
        self.assertIn("uid=", result.stderr)

    def test_ci_does_not_use_docker_run_rm_or_network_none(self):
        ci = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("docker run --name personal-blog-ci", ci)
        self.assertNotIn("docker run --rm", ci)
        self.assertNotIn("--network none", ci)


if __name__ == "__main__":
    unittest.main()
