import contextlib
import io
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from werkzeug.security import check_password_hash
from werkzeug.serving import make_server

from blog import create_app, runtime_secret
from blog.runtime import initialize, verify


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / "config"

    def tearDown(self):
        self.temp.cleanup()

    def initialize(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            initialize(self.directory)
        return output.getvalue()

    def test_bootstrap_is_private_and_preserves_credentials(self):
        output = self.initialize()
        first = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        for p in self.directory.iterdir():
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(p.read_text().strip(), output)
        self.assertTrue(check_password_hash(first["admin-password-hash"].decode().strip(), first["initial-admin-password"].decode().strip()))
        self.initialize()
        self.assertEqual(first, {p.name: p.read_bytes() for p in self.directory.iterdir()})

    def test_partial_configuration_is_not_silently_replaced(self):
        self.initialize()
        secret = (self.directory / "app-secret").read_bytes()
        (self.directory / "admin-password-hash").unlink()
        with self.assertRaises(RuntimeError):
            self.initialize()
        self.assertEqual((self.directory / "app-secret").read_bytes(), secret)

    def test_file_configuration_and_missing_file_failure(self):
        self.initialize()
        env = {"APP_SECRET_FILE": str(self.directory / "app-secret"),
               "ADMIN_PASSWORD_HASH_FILE": str(self.directory / "admin-password-hash")}
        with patch.dict(os.environ, env):
            app = create_app({"TESTING":True, "DATABASE":str(Path(self.temp.name)/"blog.sqlite3"), "SITE_URL":"http://localhost:8080"})
            self.assertEqual(app.config["SECRET_KEY"], (self.directory / "app-secret").read_text().strip())
        with patch.dict(os.environ, {"APP_SECRET_FILE": str(self.directory / "missing")}):
            with self.assertRaises(RuntimeError):
                runtime_secret("APP_SECRET")

    def test_real_http_login_smoke_does_not_expose_password(self):
        self.initialize()
        app = create_app({"TESTING":True, "DATABASE":str(Path(self.temp.name)/"blog.sqlite3"),
                          "SECRET_KEY":(self.directory/"app-secret").read_text().strip(),
                          "ADMIN_PASSWORD_HASH":(self.directory/"admin-password-hash").read_text().strip(),
                          "SESSION_COOKIE_SECURE":False, "SITE_URL":"http://localhost:8080"})
        server = make_server("127.0.0.1", 0, app)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with contextlib.redirect_stdout(io.StringIO()) as output:
                verify(f"http://127.0.0.1:{server.server_port}", self.directory)
            self.assertIn("studio login verified", output.getvalue())
            self.assertNotIn((self.directory/"initial-admin-password").read_text().strip(), output.getvalue())
        finally:
            server.shutdown()
            thread.join()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
