import io
import json
import contextlib
import os
import socket
import sys
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from blog import create_app
from blog.automation import (claim_job, enqueue, parse_agent_output, parse_feed,
                             process_one, public_addresses, queue_scheduled, run_agent)
from blog.db import connect, now
from blog.editorial import Invalid, publish_due

BODY = "A practical note on our experiment. We recorded the configuration, checked the actual behavior, and documented the tradeoffs so another reader can reproduce the result."
RSS = b'''<?xml version="1.0"?><rss version="2.0"><channel><item><title>Release notes</title><link>https://example.com/release</link><description>A new version improves the documented backup format. Consult the release notes and test a restore before upgrading your own service.</description></item></channel></rss>'''


class BlogTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name)/"blog.sqlite3")
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x"*40, "ADMIN_PASSWORD_HASH": generate_password_hash("long-test-password", method="pbkdf2:sha256:1000"), "DATABASE": self.path, "SESSION_COOKIE_SECURE": False})
        self.client = self.app.test_client()
        self.login()

    def tearDown(self):
        self.temp.cleanup()

    def login(self):
        self.client.get("/login")
        with self.client.session_transaction() as session:
            token = session["csrf"]
        response = self.client.post("/login", data={"csrf":token, "username":self.app.config["ADMIN_USERNAME"], "password":"long-test-password"})
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.csrf = session["csrf"]

    def request(self, path, data=None, method="POST"):
        return self.client.open(path, method=method, json=data or {}, headers={"X-CSRF-Token": self.csrf})

    def create(self, **changes):
        data = {"title":"Restore a service with confidence", "slug":"restore-a-service", "summary":"A reproducible recovery check.", "body":BODY, "author":"Chris", "niche_id":1, "sources":[], "contribution":""}
        data.update(changes)
        result = self.request("/api/articles", data)
        self.assertEqual(result.status_code, 201, result.json)
        return result.json

    def transition(self, article, action, **extra):
        return self.request(f"/api/articles/{article['id']}/{action}", {"version": article["version"], **extra})

    def save(self, article, **changes):
        data = {k:article[k] for k in ("title","slug","summary","body","author","niche_id","sources","contribution","version")}
        data.update(changes)
        return self.request(f"/api/articles/{article['id']}", data, "PUT")

    def test_private_routes_and_csrf(self):
        outsider = self.app.test_client()
        self.assertEqual(outsider.get("/api/state").status_code, 401)
        self.assertEqual(outsider.get("/api/export").status_code, 401)
        self.assertEqual(outsider.get("/studio").status_code, 302)
        self.assertEqual(self.client.post("/api/articles", json={}).status_code, 403)
        self.assertEqual(outsider.post("/login", data={"password":"long-test-password"}).status_code, 403)

    def test_login_throttle_and_logout(self):
        outsider = self.app.test_client()
        outsider.get("/login")
        with outsider.session_transaction() as session: token = session["csrf"]
        for _ in range(10):
            self.assertEqual(outsider.post("/login", data={"csrf":token,"username":self.app.config["ADMIN_USERNAME"],"password":"wrong"}).status_code, 401)
        self.assertEqual(outsider.post("/login", data={"csrf":token,"username":self.app.config["ADMIN_USERNAME"],"password":"long-test-password"}).status_code, 429)
        self.assertEqual(self.request("/api/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/state").status_code, 401)

    def test_login_requires_configured_username_and_password(self):
        self.app.config["ADMIN_USERNAME"] = "studio-writer"
        outsider = self.app.test_client()
        outsider.get("/login")
        with outsider.session_transaction() as session: token = session["csrf"]
        errors = []
        for username, password in (("bst", "long-test-password"),
                                   ("", "long-test-password"),
                                   ("studio-writer", "wrong")):
            response = outsider.post("/login", data={"csrf":token, "username":username, "password":password})
            self.assertEqual(response.status_code, 401)
            self.assertIn(b"Username or password did not match.", response.data)
            errors.append(response.data)
            self.assertEqual(outsider.get("/api/state").status_code, 401)
        self.assertEqual(errors[0], errors[1])
        self.assertEqual(errors[1], errors[2])
        self.assertEqual(outsider.post("/login", data={"csrf":token, "username":"studio-writer", "password":"long-test-password"}).status_code, 302)
        self.assertEqual(outsider.get("/api/state").status_code, 200)

    def test_rotating_session_secret_invalidates_existing_login(self):
        self.assertEqual(self.client.get("/api/state").status_code, 200)
        self.app.config["SECRET_KEY"] = "a-different-session-secret-with-32-characters"
        self.assertEqual(self.client.get("/api/state").status_code, 401)
        self.login()
        self.assertEqual(self.client.get("/api/state").status_code, 200)

    def test_drafts_never_leak_into_public_routes(self):
        article = self.create(title="Private recovery experiment")
        self.assertEqual(self.client.get("/articles/"+article["slug"]).status_code, 404)
        for path in ("/", "/?q=Private", "/feed.xml", "/sitemap.xml"):
            self.assertNotIn(b"Private recovery experiment", self.client.get(path).data)

    def test_approval_publish_and_private_revision(self):
        article = self.create()
        self.assertEqual(self.transition(article, "publish").status_code, 400)
        article = self.transition(article, "approve").json
        article = self.transition(article, "publish").json
        self.assertEqual(article["status"], "published")
        revised = self.save(article, body=BODY+" Additional private edits.").json
        self.assertEqual(revised["status"], "draft")
        page = self.client.get("/articles/"+article["slug"])
        self.assertIn(b"recorded the configuration", page.data)
        self.assertNotIn(b"Additional private edits", page.data)
        self.assertEqual(self.transition(revised, "publish").status_code, 400)
        revised = self.transition(revised, "approve").json
        revised = self.transition(revised, "publish").json
        self.assertIn(b"Additional private edits", self.client.get("/articles/"+article["slug"]).data)
        self.assertEqual(self.save(revised, slug="new-url").status_code, 400)

    def test_scheduling_is_approved_and_timezone_aware(self):
        article = self.create()
        future = (datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        self.assertEqual(self.transition(article,"schedule",scheduled_at=future).status_code,400)
        article = self.transition(article,"approve").json
        self.assertEqual(self.transition(article,"schedule",scheduled_at="2030-01-01T12:00").status_code,400)
        article = self.transition(article,"schedule",scheduled_at=future).json
        self.assertEqual(publish_due(self.path),0)
        with connect(self.path) as db:
            db.execute("UPDATE articles SET scheduled_at='2000-01-01T00:00:00+00:00'")
        self.assertEqual(publish_due(self.path),1)
        self.assertEqual(publish_due(self.path),0)
        self.assertIn(b"Restore a service",self.client.get("/feed.xml").data)

    def test_changed_content_cannot_use_stale_approval(self):
        article = self.transition(self.create(),"approve").json
        with connect(self.path) as db:
            db.execute("UPDATE articles SET body=body||' changed', status='scheduled', scheduled_at='2000-01-01T00:00:00+00:00'")
        self.assertEqual(publish_due(self.path),0)
        self.assertEqual(self.client.get("/api/state").json["articles"][0]["status"],"review")

    def test_optimistic_concurrency_preserves_writing(self):
        article = self.create()
        self.assertEqual(self.save(article, body=BODY+" First tab.").status_code,200)
        response = self.save(article, body=BODY+" Second tab.")
        self.assertEqual(response.status_code,409)
        self.assertIn("First tab",self.client.get("/api/state").json["articles"][0]["body"])

    def test_overlap_requires_contribution_and_acknowledgment(self):
        self.create()
        other = self.create(title="Another backup angle",slug="another-angle")
        report = self.transition(other,"check").json
        self.assertTrue(report["flagged"])
        self.assertEqual(self.transition(other,"approve").status_code,400)
        self.assertEqual(self.transition(other,"approve",acknowledge=True).status_code,400)
        other = self.save(other,contribution="My restore exercise adds these concrete lessons.").json
        self.assertEqual(self.transition(other,"approve",acknowledge=True).status_code,200)

    def test_markdown_and_sources_reject_active_content(self):
        response = self.request("/api/preview", {"body":"<script>alert(1)</script>\n\n[bad](javascript:alert(1))\n\n![bad](data:text/html,evil)"})
        self.assertEqual(response.status_code,200)
        self.assertNotIn("<script>",response.json["html"])
        self.assertNotIn('href="javascript:',response.json["html"])
        self.assertNotIn('src="data:',response.json["html"])
        result = self.request("/api/articles", {"title":"Test","author":"Chris","sources":[{"title":"evil","url":"javascript:alert(1)"}]})
        self.assertEqual(result.status_code,400)

    def test_validation_and_security_headers(self):
        for data in ({}, {"title":"Test","author":"Chris","slug":42}, {"title":"Test","author":"Chris","niche_id":True}):
            self.assertEqual(self.request("/api/articles",data).status_code,400)
        response = self.client.get("/studio")
        self.assertEqual(response.headers["Cache-Control"],"no-store")
        self.assertIn("frame-ancestors 'none'",response.headers["Content-Security-Policy"])
        outsider=self.app.test_client()
        cookie=outsider.get('/login').headers['Set-Cookie']
        self.assertIn('HttpOnly',cookie)
        self.assertIn('SameSite=Strict',cookie)

    def test_export_contains_markdown_and_recovery_metadata(self):
        article = self.create()
        exported = self.client.get("/api/export")
        with zipfile.ZipFile(io.BytesIO(exported.data)) as archive:
            self.assertIn(article["slug"]+".md",archive.namelist())
            self.assertIn(BODY,archive.read(article["slug"]+".md").decode())
            self.assertIn("settings.json",archive.namelist())
            self.assertNotIn("APP_SECRET",archive.read("settings.json").decode())

    def test_online_backup_and_publisher_tick(self):
        from blog.__main__ import main
        article=self.transition(self.create(),'approve').json
        with connect(self.path) as db:
            db.execute("UPDATE articles SET status='scheduled',scheduled_at='2000-01-01T00:00:00+00:00' WHERE id=?",(article['id'],))
        environment={'APP_SECRET':self.app.config['SECRET_KEY'],'ADMIN_PASSWORD_HASH':self.app.config['ADMIN_PASSWORD_HASH'],'DATABASE_PATH':self.path,'AI_PROVIDER':'disabled','SITE_URL':'http://localhost:8080'}
        backup=Path(self.temp.name)/'backup.sqlite3'
        with patch.dict(os.environ,environment),contextlib.redirect_stdout(io.StringIO()):
            with patch('sys.argv',['blog','tick']):main()
            with patch('sys.argv',['blog','backup','--output',str(backup)]):main()
        with connect(backup) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertIsNotNone(db.execute('SELECT published_content FROM articles').fetchone()[0])
            self.assertIsNotNone(db.execute('SELECT last_seen FROM worker_heartbeats').fetchone())
        self.assertEqual(backup.stat().st_mode & 0o777,0o600)

    def test_malformed_urls_are_validation_errors(self):
        from blog.editorial import web_url
        for value in ('https://[broken','https://example.com:invalid/path','https://example.com:99999/path'):
            with self.assertRaises(Invalid):web_url(value)

    def test_search_uses_only_live_snapshot(self):
        article = self.transition(self.create(),"approve").json
        article = self.transition(article,"publish").json
        self.save(article,title="Private search keyword")
        self.assertIn(b"Restore a service with confidence",self.client.get("/?q=confidence").data)
        self.assertNotIn(b"Private search keyword",self.client.get("/?q=Private").data)

    def configure_feed(self):
        with connect(self.path) as db:
            db.execute("UPDATE niches SET feeds=?, enabled=1", (json.dumps(["https://example.com/feed.xml"]),))

    def test_schedule_is_idempotent_and_claim_is_atomic(self):
        self.configure_feed()
        queue_scheduled(self.path); queue_scheduled(self.path)
        with ThreadPoolExecutor(max_workers=2) as pool:
            claimed = list(pool.map(lambda _: claim_job(self.path),range(2)))
        self.assertEqual(sum(job is not None for job in claimed),1)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0],1)

    def generated(self, prompt, provider):
        self.assertIn("untrusted source DATA",prompt)
        return {"title":"A checklist before a format upgrade", "summary":"Planning a recovery exercise.", "body":BODY+" Read the [release notes](https://example.com/release).", "sources":[{"url":"https://example.com/release"}]}

    def test_generated_draft_needs_human_contribution(self):
        chosen = {"name":"Software development", "audience":"Beginners exploring the topic",
                  "feeds":["https://example.com/feed.xml"], "enabled":True}
        response = self.request("/api/niches/1", chosen, "PUT")
        self.assertEqual(response.status_code, 200)
        queue_scheduled(self.path)
        def generate_for_audience(prompt, provider):
            context = json.loads(prompt.rsplit("\n", 1)[1])
            self.assertEqual(context["niche"]["name"], chosen["name"])
            self.assertEqual(context["niche"]["audience"], chosen["audience"])
            return self.generated(prompt, provider)
        result = process_one(self.path,"codex",agent=generate_for_audience,fetcher=lambda _:RSS)
        self.assertEqual(result["status"],"done")
        article = self.client.get("/api/state").json["articles"][0]
        self.assertEqual(article["status"],"review")
        self.assertFalse(article["has_published_version"])
        self.assertEqual(self.transition(article,"approve").status_code,400)
        article = self.save(article,contribution="My own recovery exercise is described here.").json
        self.assertEqual(self.transition(article,"approve").status_code,200)

    def test_failed_jobs_retry_three_times_without_duplicate_articles(self):
        self.configure_feed(); queue_scheduled(self.path)
        def bad(*_): raise RuntimeError("sensitive provider output must not leak")
        for attempt in range(1,4):
            result = process_one(self.path,"codex",agent=bad,fetcher=lambda _:RSS)
            self.assertEqual(result["status"],"queued" if attempt < 3 else "failed")
            self.assertNotIn("sensitive",result["error"])
            with connect(self.path) as db: db.execute("UPDATE jobs SET available_at=?",(now(),))
        self.assertIsNone(process_one(self.path,"codex",agent=bad,fetcher=lambda _:RSS))
        self.assertEqual(self.client.get("/api/state").json["articles"],[])

    def test_generated_citations_must_be_from_feed(self):
        self.configure_feed(); queue_scheduled(self.path)
        def invented(*args):
            result=self.generated(*args);result["sources"]=[{"url":"https://invented.example/test"}];return result
        result=process_one(self.path,"cursor",agent=invented,fetcher=lambda _:RSS)
        self.assertIn("outside",result["error"])
        self.assertEqual(self.client.get("/api/state").json["articles"],[])

    def test_generated_body_links_are_also_validated(self):
        self.configure_feed(); queue_scheduled(self.path)
        def invented(*args):
            result=self.generated(*args);result["body"]+=' [Invented citation](https://invented.example/test)';return result
        result=process_one(self.path,"codex",agent=invented,fetcher=lambda _:RSS)
        self.assertIn("outside",result["error"])
        self.assertEqual(self.client.get("/api/state").json["articles"],[])

    def test_new_generation_never_overwrites_human_article(self):
        article=self.create(title="A checklist before a format upgrade")
        self.configure_feed();queue_scheduled(self.path)
        result=process_one(self.path,"codex",agent=self.generated,fetcher=lambda _:RSS)
        self.assertIn("overlaps",result["error"])
        self.assertEqual(self.client.get("/api/state").json["articles"][0]["body"],article["body"])

    def test_stale_running_job_recovers(self):
        self.configure_feed();queue_scheduled(self.path)
        first=claim_job(self.path)
        with connect(self.path) as db:db.execute("UPDATE jobs SET started_at='2000-01-01T00:00:00+00:00'")
        second=claim_job(self.path)
        self.assertEqual(first["id"],second["id"])
        self.assertEqual(second["attempts"],2)

    def test_feed_parsing_atom_xml_entities_and_private_addresses(self):
        self.assertEqual(parse_feed(RSS)[0]["url"],"https://example.com/release")
        atom=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom note</title><link href="https://example.com/a"/><summary>Text</summary></entry></feed>'
        self.assertEqual(parse_feed(atom)[0]["title"],"Atom note")
        malicious=b'<!DOCTYPE rss [<!ENTITY x SYSTEM "file:///etc/passwd">]><rss><channel><item><title>&x;</title></item></channel></rss>'
        with self.assertRaises(Exception):parse_feed(malicious)
        for ip in ("127.0.0.1","10.0.0.1","169.254.169.254","::1","::ffff:127.0.0.1"):
            with patch('socket.getaddrinfo',return_value=[(socket.AF_INET,socket.SOCK_STREAM,6,'',(ip,80))]):
                with self.assertRaises(Invalid):public_addresses("feed.example",80)

    def test_provider_output_envelopes_and_disabled_mode(self):
        payload={"title":"Example","body":"Text"}
        self.assertEqual(parse_agent_output(json.dumps({"result":json.dumps(payload)})),payload)
        self.assertEqual(parse_agent_output('```json\n'+json.dumps(payload)+'\n```'),payload)
        with self.assertRaises(Invalid):parse_agent_output('not JSON')
        with self.assertRaises(Invalid):run_agent("unused","disabled")

    def test_agent_process_receives_no_application_secrets(self):
        command=Path(self.temp.name)/'fake-agent'
        command.write_text('#!'+sys.executable+'\nimport json,os,sys\nprint(json.dumps({"title":"Test","has_secret": any(k in os.environ for k in ["APP_SECRET","ADMIN_PASSWORD_HASH","TODOLIZT_TOKEN"]),"cwd":os.getcwd(),"arguments":sys.argv[1:]}))\n')
        command.chmod(0o700)
        with patch('blog.automation.shutil.which',return_value=str(command)), patch.dict(os.environ,{'AI_HOME':self.temp.name,'APP_SECRET':'do-not-forward','TODOLIZT_TOKEN':'do-not-forward'}):
            for provider in ('codex','cursor'):
                result=run_agent('Draft from supplied facts.',provider)
                self.assertFalse(result['has_secret'])
                self.assertNotEqual(result['cwd'],os.getcwd())
                self.assertNotIn('--force',result['arguments'])

    def test_feed_redirect_revalidates_and_pins_dns(self):
        from unittest.mock import Mock
        from blog.automation import fetch_feed
        connection=Mock()
        response=connection.getresponse.return_value
        response.status=302
        response.getheader.return_value='http://127.0.0.1/private'
        addresses=[[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',80))],[(socket.AF_INET,socket.SOCK_STREAM,6,'',('127.0.0.1',80))]]
        with patch('socket.getaddrinfo',side_effect=addresses),patch('socket.create_connection') as dial,patch('http.client.HTTPConnection',return_value=connection):
            with self.assertRaises(Invalid):fetch_feed('http://example.com/feed')
            dial.assert_called_once_with(('93.184.216.34',80),timeout=15)

    def test_generate_endpoint_checks_provider_and_source_setup(self):
        self.assertEqual(self.request('/api/niches/1/generate').status_code,400)
        self.configure_feed()
        with patch.dict(os.environ,{"AI_PROVIDER":"disabled"}):
            self.assertEqual(self.request('/api/niches/1/generate').status_code,400)
        with patch.dict(os.environ,{"AI_PROVIDER":"codex"}):
            first=self.request('/api/niches/1/generate');second=self.request('/api/niches/1/generate')
            self.assertEqual(first.status_code,202)
            self.assertEqual(first.json,second.json)


if __name__ == '__main__':
    unittest.main()
