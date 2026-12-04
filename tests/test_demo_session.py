import importlib.util
import json
import threading
import tempfile
import unittest
from http.cookiejar import CookieJar
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from unittest.mock import patch


VIEWER_DIR = Path(__file__).resolve().parents[2] / "adp-web-components"
if not VIEWER_DIR.exists():
    raise unittest.SkipTest("The demo integration tests require the sibling adp-web-components checkout.")
EXAMPLE = VIEWER_DIR / "examples" / "python-html" / "server.py"
spec = importlib.util.spec_from_file_location("adp_demo_sessions", EXAMPLE)
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


def fake_client(key):
    apps = SimpleNamespace(list=lambda **_: {"data": {"list": [{"id": "app-" + key, "ai_function": 1425}]}})
    return SimpleNamespace(applications=apps, _key=key)


class DemoSessionTests(unittest.TestCase):
    def setUp(self):
        self.server = demo.DemoServer(0, host="127.0.0.1", client_factory=fake_client)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.a = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        self.b = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, opener, path, method="GET", data=None):
        headers = {"Content-Type": "application/json"} if data is not None else {}
        request = Request(self.base + path, data=json.dumps(data).encode() if data is not None else None,
                          headers=headers, method=method)
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            return error.code, error.headers, error.read()

    def test_configuration_isolation_replacement_and_resources(self):
        status, _, payload = self.request(self.a, "/api/session")
        self.assertEqual((status, json.loads(payload)), (200, {"configured": False}))
        for path in ("/api/apps", "/adp-sdk?asset=abc"):
            self.assertEqual(self.request(self.a, path)[0], 401)
        self.assertEqual(self.request(self.a, "/api/session", "POST", {"api_key": ""})[0], 400)
        status, headers, payload = self.request(self.a, "/api/session", "POST", {"api_key": "first"})
        self.assertEqual((status, json.loads(payload)), (200, {"configured": True}))
        cookie = headers["Set-Cookie"]
        self.assertTrue(cookie.startswith(f"adp_demo_session_{self.server.server_port}="))
        for flag in ("Path=/", "HttpOnly", "SameSite=Strict"):
            self.assertIn(flag, cookie)
        self.assertNotIn("first", cookie + payload.decode())
        token = cookie.split("=", 1)[1].split(";", 1)[0]
        old = self.server.sessions[token]
        preview = demo.Preview(content=b"old preview", mime="image/png", name="test.png")
        ref = old.store.register_task(owner=demo.OWNER, kind="parse", preview=preview, task_id="task1")
        asset = "/adp-sdk?asset=" + ref["id"]
        self.assertEqual(self.request(self.a, asset)[2], b"old preview")
        self.assertEqual(self.request(self.b, asset)[0], 401)
        self.request(self.b, "/api/session", "POST", {"api_key": "second"})
        self.assertEqual(self.request(self.b, asset)[0], 404)
        self.assertEqual(json.loads(self.request(self.a, "/api/apps")[2])["apps"][0]["id"], "app-first")
        self.assertEqual(json.loads(self.request(self.b, "/api/apps")[2])["apps"][0]["id"], "app-second")

        self.request(self.a, "/api/session", "POST", {"api_key": "third"})
        self.assertNotIn(token, self.server.sessions)
        self.assertEqual(self.request(self.a, asset)[0], 404)
        self.assertEqual(json.loads(self.request(self.a, "/api/apps")[2])["apps"][0]["id"], "app-third")
        self.assertEqual(json.loads(self.request(self.b, "/api/apps")[2])["apps"][0]["id"], "app-second")
        old_cookie = Request(self.base + "/api/apps", headers={"Cookie": self.server.cookie_name + "=" + token})
        with self.assertRaises(HTTPError) as result:
            build_opener(ProxyHandler({})).open(old_cookie, timeout=5)
        self.assertEqual(result.exception.code, 401)

        status, headers, payload = self.request(self.a, "/api/session", "DELETE")
        self.assertEqual((status, json.loads(payload)), (200, {"configured": False}))
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(self.request(self.a, "/api/apps")[0], 401)
        self.assertEqual(json.loads(self.request(self.b, "/api/session")[2]), {"configured": True})

    def test_sessions_on_different_ports_do_not_overwrite_each_other(self):
        other_server = demo.DemoServer(0, host="127.0.0.1", client_factory=fake_client)
        other_thread = threading.Thread(target=other_server.serve_forever, daemon=True)
        other_thread.start()
        other_base = f"http://127.0.0.1:{other_server.server_port}"
        try:
            status, headers, _ = self.request(self.a, "/api/session", "POST", {"api_key": "first"})
            self.assertEqual(status, 200)
            token = headers["Set-Cookie"].split("=", 1)[1].split(";", 1)[0]
            # A legacy unscoped cookie must not authenticate the new server.
            request = Request(self.base + "/api/session", headers={"Cookie": "adp_demo_session=" + token})
            with build_opener(ProxyHandler({})).open(request, timeout=5) as response:
                self.assertEqual(json.load(response), {"configured": False})

            request = Request(other_base + "/api/session", data=b'{"api_key":"second"}',
                              headers={"Content-Type": "application/json"}, method="POST")
            with self.a.open(request, timeout=5) as response:
                self.assertTrue(response.headers["Set-Cookie"].startswith(other_server.cookie_name + "="))
                self.assertEqual(json.load(response), {"configured": True})
            self.assertNotEqual(self.server.cookie_name, other_server.cookie_name)
            self.assertEqual(json.loads(self.request(self.a, "/api/session")[2]), {"configured": True})
            with self.a.open(other_base + "/api/session", timeout=5) as response:
                self.assertEqual(json.load(response), {"configured": True})

            request = Request(other_base + "/api/session", method="DELETE")
            with self.a.open(request, timeout=5) as response:
                self.assertEqual(json.load(response), {"configured": False})
            self.assertEqual(json.loads(self.request(self.a, "/api/session")[2]), {"configured": True})
        finally:
            other_server.shutdown()
            other_server.server_close()
            other_thread.join(timeout=5)

    def test_component_documentation_is_public_static_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "components.md").write_bytes(b"# Component reference\n")
            (root / "llms.txt").write_bytes(b"# AI entry\n")
            (root / "backend.html").write_bytes(b"<!doctype html><title>Backend SDK</title>")
            (root / "backend.md").write_bytes(b"# Backend SDK\n")
            with patch.object(demo, "EXAMPLE", root):
                for path, expected_type, body in (
                    ("/components.md", "text/markdown; charset=utf-8", b"# Component reference\n"),
                    ("/llms.txt", "text/plain; charset=utf-8", b"# AI entry\n"),
                    ("/backend.html", "text/html; charset=utf-8", b"<!doctype html><title>Backend SDK</title>"),
                    ("/backend.md", "text/markdown; charset=utf-8", b"# Backend SDK\n"),
                ):
                    status, headers, content = self.request(self.a, path)
                    self.assertEqual(status, 200)
                    self.assertEqual(headers["Content-Type"], expected_type)
                    self.assertEqual(content, body)
                    self.assertEqual(headers["Cache-Control"], "private, no-store")
                    self.assertNotIn("Set-Cookie", headers)
                    head_status, head_headers, head_body = self.request(self.a, path, "HEAD")
                    self.assertEqual(head_status, 200)
                    self.assertEqual(head_headers["Content-Type"], expected_type)
                    self.assertEqual(int(head_headers["Content-Length"]), len(body))
                    self.assertEqual(head_body, b"")
                self.assertEqual(self.request(self.a, "/api/apps")[0], 401)
                self.assertEqual(json.loads(self.request(self.a, "/api/session")[2]), {"configured": False})


if __name__ == "__main__":
    unittest.main()
