import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from starlette.testclient import TestClient

from server import create_app, create_mcp_app, create_web_app
from settings import Settings


class SetupTest(TestCase):
    def test_claim_login_expiry_logout_and_recovery(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {
            "VIDEO_SETTINGS_FILE": str(Path(directory) / "emby.json"),
        }, clear=True):
            config = Settings()
            code = config.read()["claim_code"]
            password = "correct-horse-cinema"
            with TestClient(create_app(), base_url="https://media.test") as client:
                def post(action, **fields):
                    return client.post("/setup", json={"action": action, **fields})

                self.assertEqual(post("token").status_code, 403)
                self.assertEqual(post("session").json(), {"claimed": False, "claim_code_in_logs": False, "authenticated": False})
                self.assertEqual(client.post("/setup", headers={"origin": "https://other.test"},
                                             json={"action": "claim", "code": code, "password": password}).status_code, 403)
                response = post("claim", code=code, password=password)
                self.assertEqual(response.status_code, 200)
                self.assertIn("HttpOnly", response.headers["set-cookie"])
                self.assertIn("Secure", response.headers["set-cookie"])
                self.assertNotIn(code, config.path.read_text())
                self.assertNotIn(password, config.path.read_text())
                self.assertEqual(post("claim", code=code, password=password).status_code, 401)
                self.assertEqual(post("token").json(), {"token": config.token})
                self.assertIn("./setup", client.get("/mcp", headers={"accept": "text/html"}).text)
                self.assertEqual(client.get("/mcp", headers={"accept": "text/event-stream"}).status_code, 401)
                self.assertEqual(post("logout").status_code, 200)
                self.assertEqual(post("token").status_code, 403)
                self.assertEqual(post("login", password="wrong").status_code, 401)
                self.assertEqual(post("login", password=password).status_code, 200)
                with patch("settings.time.time", return_value=10**12):
                    self.assertEqual(post("token").status_code, 403)
                new_code = Settings().reset_admin()
                self.assertEqual(post("token").status_code, 403)
                self.assertEqual(post("claim", code=new_code, password=password).status_code, 200)
                self.assertEqual(post("token").json(), {"token": config.token})
                self.assertEqual(config.path.stat().st_mode & 0o777, 0o600)

    def test_legacy_settings_and_insecure_access(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {
            "VIDEO_SETTINGS_FILE": str(Path(directory) / "emby.json"),
            "VIDEO_SETUP_TOKEN": "old-admin",
            "VIDEO_MCP_TOKEN": "mcp-test",
            "MOVIEPILOT_MCP_URL": "http://moviepilot.test/api/v1/mcp",
            "MOVIEPILOT_API_KEY": "moviepilot-test",
            "EMBY_TOKEN": "env-test",
        }, clear=True):
            config = Settings()
            legacy = {"url": "http://emby.test/emby", "user": "household", "token": "legacy-test"}
            config.state.write_text(json.dumps(legacy))
            self.assertEqual(config.connection("emby"), legacy)
            self.assertEqual(config.read()["claim_code"], "old-admin")
            with TestClient(create_app(), base_url="http://media.test") as client:
                self.assertEqual(client.post("/setup", headers={"x-forwarded-proto": "https"},
                                             json={"action": "session"}).status_code, 403)
            with TestClient(create_app(), base_url="http://127.0.0.1") as client:
                result = client.post("/setup", json={"action": "claim", "code": "old-admin",
                                                     "password": "long-test-password"})
                self.assertTrue(result.json()["moviepilot"]["configured"])
                self.assertTrue(result.json()["emby"]["configured"])
                self.assertNotIn("legacy-test", result.text)
                self.assertNotIn("moviepilot-test", result.text)
            with patch.dict(os.environ, {"VIDEO_SETUP_MODE": "disabled"}):
                self.assertFalse(Settings().enabled)
                self.assertEqual(Settings().connection("emby")["token"], "env-test")

    def test_split_listeners_expose_only_their_own_routes(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {
            "VIDEO_SETTINGS_FILE": str(Path(directory) / "emby.json"),
            "VIDEO_WEB_URL": "https://admin.example.test/setup",
            "VIDEO_ALLOW_INSECURE_WEB": "true",
        }, clear=True):
            with TestClient(create_web_app(), base_url="http://media.test") as web:
                self.assertEqual(web.get("/", follow_redirects=False).headers["location"], "setup")
                self.assertEqual(web.post("/setup", json={"action": "session"}).status_code, 200)
                self.assertEqual(web.get("/mcp").status_code, 404)
            with TestClient(create_mcp_app()) as mcp:
                self.assertEqual(mcp.get("/setup").status_code, 404)
                self.assertEqual(mcp.post("/mcp").status_code, 401)
                guide = mcp.get("/mcp", headers={"accept": "text/html"})
                self.assertIn("https://admin.example.test/setup", guide.text)

    def test_optional_startup_code_is_emitted_once(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {
            "VIDEO_SETTINGS_FILE": str(Path(directory) / "emby.json"),
        }, clear=True), patch("builtins.print") as output:
            config = Settings()
            code = config.read()["claim_code"]
            create_web_app()
            output.assert_not_called()
            with patch.dict(os.environ, {"VIDEO_LOG_SETUP_CODE": "true"}):
                create_web_app()
                output.assert_any_call(f"一次性初始化码：{code}", flush=True)
                with TestClient(create_web_app(), base_url="https://media.test") as web:
                    state = web.post("/setup", json={"action": "session"})
                    self.assertTrue(state.json()["claim_code_in_logs"])
                    self.assertNotIn(code, state.text)
                    self.assertNotIn(code, web.get("/setup").text)
                output.reset_mock()
                create_web_app()
                config.reset_admin()
                create_web_app()
                self.assertNotIn("claim_code_in_logs", config.read())
                output.assert_not_called()
