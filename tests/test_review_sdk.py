import json
import importlib.util
import struct
import threading
import unittest
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPCookieProcessor
from http.cookiejar import CookieJar
from pathlib import Path

from adp_sdk import ViewerHandler, ViewerStore


PNG = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + struct.pack(">II", 100, 120) + b"rest"
BASE = "https://adp.example/web/agentic_doc_processor/laiye/file/"


class Response(BytesIO):
    status = 200


class Opener:
    def __init__(self, files):
        self.files = files
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request.full_url)
        if request.full_url not in self.files:
            raise OSError("missing")
        return Response(self.files[request.full_url])


class ReviewProtocolTests(unittest.TestCase):
    def setUp(self):
        self.task = {"id": "review-1", "app_id": "app-1", "file_id": "file-1", "file_name": "invoice.png",
                     "task_state": 2, "collaboration_result": [
                         {"field_key": "number", "field_name": "number", "field_type": "string",
                          "field_values": [{"field_value": "A", "references": [{"page_no": 1,
                              "points": [[10, 10], [50, 10], [50, 30], [10, 30]]}]}]},
                     ]}
        self.files = {BASE + "file-1": PNG}
        self.opener = Opener(self.files)
        self.submissions = []
        self.calls = []
        collaboration = SimpleNamespace(get_task=lambda _task: {"data": deepcopy(self.task)},
                                        submit_result=self.submit)
        applications = SimpleNamespace(config=lambda _app: {"data": {"app_id": "app-1"}})
        self.client = SimpleNamespace(collaboration=collaboration, applications=applications, _origin="https://adp.example",
                                      _tenant="laiye", _key="test-key", _timeout=5, _opener=self.opener)
        self.handler = ViewerHandler(ViewerStore(), client=self.client,
                                     authorize_review=lambda owner, task, action:
                                     self.calls.append((owner, task, action)) is None and owner == "alice")
        self.ref = {"kind": "collaboration", "id": "review-1"}

    def submit(self, **payload):
        self.submissions.append(payload)
        return {"code": "success", "data": {"ok": True}}

    def action(self, action, *, owner="alice", result=None):
        request = {"version": 1, "action": action, "ref": self.ref}
        if result is not None:
            request["result"] = result
        return self.handler.handle(request, owner=owner)

    def test_image_result_and_asset_are_owned_and_normalized(self):
        data = self.action("review.get")
        self.assertEqual(data["task"]["id"], "review-1")
        self.assertEqual(data["task"]["fields"][0]["field_name"], "number")
        self.assertEqual(data["viewer"]["fields"][0]["values"][0]["sources"][0]["polygon"][0], [0.1, 1 / 12])
        asset = parse_qs(urlsplit(data["viewer"]["preview"]["url"]).query)["asset"][0]
        self.assertEqual(self.handler.asset(asset, owner="alice").content, PNG)
        with self.assertRaises(LookupError):
            self.handler.asset(asset, owner="mallory")
        with self.assertRaises(LookupError):
            self.action("review.get", owner="mallory")
        self.assertNotIn("test-key", json.dumps(data))
        self.handler._authorize_review = lambda _owner, _task, _action: False
        with self.assertRaises(LookupError):
            self.handler.asset(asset, owner="alice")
        with self.assertRaises(LookupError):
            self.handler.handle({"version": 1, "action": "viewer.result", "ref": {"kind": "extract", "id": asset}},
                                owner="alice")

    def test_submit_validates_and_calls_upstream_only_once(self):
        result = {"file_task_id": "review-1", "collaboration_result": [
            {"field_name": "number", "field_type": "string", "field_values": ["B"]}]}
        self.assertTrue(self.action("review.submit", result=result)["data"]["ok"])
        self.assertEqual(self.submissions, [result])
        with self.assertRaises(LookupError):
            self.action("review.submit", owner="mallory", result=result)
        for invalid in ({**result, "file_task_id": "other"}, {**result, "extra": "bad"},
                        {**result, "collaboration_result": [{"field_name": "unknown", "field_type": "string"}]}):
            with self.assertRaises(ValueError):
                self.action("review.submit", result=invalid)
        self.task["task_state"] = 4
        with self.assertRaises(ValueError):
            self.action("review.submit", result=result)
        self.assertEqual(len(self.submissions), 1)

    def test_submit_response_omits_credentials(self):
        self.client.collaboration.submit_result = lambda **_payload: {
            "code": "success", "data": {"file_status": 4, "api_key": "secret", "nested": {"access-token": "secret"}}}
        result = {"file_task_id": "review-1", "collaboration_result": [
            {"field_name": "number", "field_type": "string", "field_values": ["B"]}]}
        response = self.action("review.submit", result=result)
        self.assertEqual(response["data"], {"file_status": 4, "nested": {}})

    def test_submit_checks_types_from_configuration_and_unsafe_reductions(self):
        original = self.task["collaboration_result"][0]
        original.pop("field_type")
        self.client.applications.config = lambda _app: {"data": {"app_id": "app-1", "extract_fields": [
            {"field_name": "number", "field_key": "number", "field_type": "string"},
            {"field_name": "items", "field_key": "items", "field_type": "table"},
        ]}}
        original["field_values"].append({"field_value": "C"})
        self.task["collaboration_result"].append({"field_name": "items", "field_key": "items",
                                                   "table_values": [[{"field_name": "x", "field_values": ["a"]}]]})
        def payload(field):
            return {"file_task_id": "review-1", "collaboration_result": [field]}
        with self.assertRaisesRegex(ValueError, "类型"):
            self.action("review.submit", result=payload({"field_name": "number", "field_type": "table", "table_values": [[]]}))
        with self.assertRaisesRegex(ValueError, "删减"):
            self.action("review.submit", result=payload({"field_name": "number", "field_type": "string", "field_values": ["A"]}))
        with self.assertRaisesRegex(ValueError, "至少保留一行"):
            self.action("review.submit", result=payload({"field_name": "items", "field_type": "table", "table_values": []}))
        for field in (
            {"field_name": "number", "field_type": "string", "field_values": ["A", 2]},
            {"field_name": "number", "field_type": "string", "field_values": ["A", "C"], "table_values": []},
            {"field_name": "items", "field_type": "table", "table_values": [[{"field_name": "x", "field_values": ["a"]}]]},
            {"field_name": "items", "field_type": "table", "field_values": [], "table_values": [[]]},
        ):
            with self.assertRaises(ValueError):
                self.action("review.submit", result=payload(field))
        self.assertEqual(self.submissions, [])
        self.client.applications.config = lambda _app: {"data": {"app_id": "app-1"}}
        with self.assertRaisesRegex(ValueError, "无法确认"):
            self.action("review.submit", result=payload({"field_name": "number", "field_type": "string", "field_values": ["A", "C"]}))

    def test_concurrent_submissions_are_not_sent_twice(self):
        entered, release = threading.Event(), threading.Event()
        def slow_submit(**payload):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test release not signalled")
            return self.submit(**payload)
        self.client.collaboration.submit_result = slow_submit
        result = {"file_task_id": "review-1", "collaboration_result": [
            {"field_name": "number", "field_type": "string", "field_values": ["B"]}]}
        outcomes = []
        def first():
            try:
                outcomes.append(self.action("review.submit", result=result))
            except Exception as error:
                outcomes.append(error)
        worker = threading.Thread(target=first)
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            with self.assertRaisesRegex(ValueError, "正在提交"):
                self.action("review.submit", result=result)
        finally:
            release.set()
            worker.join(timeout=5)
        self.assertEqual(len(outcomes), 1)
        self.assertIsInstance(outcomes[0], dict)
        self.assertEqual(self.submissions, [result])

    def test_markdown_source_is_task_bound(self):
        self.task["file_name"] = "notes.md"
        self.files[BASE + "file-1"] = b"# notes"
        result = self.action("review.get")
        query = parse_qs(urlsplit(result["task"]["document_preview"]["url"]).query)
        self.assertEqual(query, {"review": ["review-1"], "source": ["document"]})
        self.assertEqual(self.handler.review_asset("review-1", owner="alice", source="document").content, b"# notes")
        with self.assertRaises(LookupError):
            self.handler.review_asset("review-1", owner="mallory", source="document")

    def test_spreadsheet_manifest_rewrites_only_its_images(self):
        self.task.update(file_name="book.xlsx", spreadsheet_manifest_url=BASE + "manifest-1")
        self.files[BASE + "manifest-1"] = json.dumps({"sheets": [{"images": [
            {"id": "img-1", "artifact_ref": BASE + "img-file"}]}]}).encode()
        self.files[BASE + "img-file"] = PNG
        result = self.action("review.get")
        self.assertEqual(result["task"]["document_preview"]["kind"], "spreadsheet")
        content = self.handler.review_asset("review-1", owner="alice", source="document")
        ref = json.loads(content.content)["sheets"][0]["images"][0]["artifact_ref"]
        self.assertEqual(parse_qs(urlsplit(ref).query), {"review": ["review-1"], "source": ["image"], "image": ["img-1"]})
        self.assertEqual(self.handler.review_asset("review-1", owner="alice", source="image", image_id="img-1").content, PNG)
        with self.assertRaises(LookupError):
            self.handler.review_asset("review-1", owner="alice", source="image", image_id="other")

    def test_rejects_untrusted_resource_urls_and_invalid_reference(self):
        self.task.update(file_name="book.xlsx", spreadsheet_manifest_url="https://other.example/secret")
        self.action("review.get")
        with self.assertRaises(LookupError):
            self.handler.review_asset("review-1", owner="alice", source="document")
        self.assertEqual(self.opener.requests, [])
        with self.assertRaises(ValueError):
            self.handler.handle({"version": 1, "action": "review.get", "ref": {"kind": "extract", "id": "review-1"}}, owner="alice")
        no_permission = ViewerHandler(ViewerStore(), client=self.client)
        with self.assertRaises(LookupError):
            no_permission.handle({"version": 1, "action": "review.get", "ref": self.ref}, owner="alice")

    def test_example_http_sdk_actions_and_resources(self):
        viewer_dir = Path(__file__).resolve().parents[2] / "adp-web-components"
        if not viewer_dir.exists():
            self.skipTest("The demo integration tests require the sibling adp-web-components checkout.")
        path = viewer_dir / "examples" / "python-html" / "server.py"
        spec = importlib.util.spec_from_file_location("adp_demo_review_sdk", path)
        demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(demo)
        self.task["file_name"] = "notes.md"
        self.files[BASE + "file-1"] = b"# Notes"
        server = demo.DemoServer(0, host="127.0.0.1", client_factory=lambda _key: self.client)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        base = f"http://127.0.0.1:{server.server_port}"
        request = Request(base + "/api/session", data=b'{"api_key":"test-key"}',
                          headers={"Content-Type": "application/json"}, method="POST")
        with opener.open(request, timeout=5) as response:
            self.assertTrue(json.load(response)["configured"])
        def post(action, result=None):
            body = {"version": 1, "action": action, "ref": self.ref}
            if result is not None:
                body["result"] = result
            request = Request(base + "/adp-sdk", data=json.dumps(body).encode(),
                              headers={"Content-Type": "application/json"}, method="POST")
            with opener.open(request, timeout=5) as response:
                return json.load(response)
        try:
            data = post("review.get")
            with opener.open(base + data["task"]["document_preview"]["url"], timeout=5) as response:
                self.assertEqual(response.read(), b"# Notes")
            result = {"file_task_id": "review-1", "collaboration_result": [
                {"field_name": "number", "field_type": "string", "field_values": ["C"]}]}
            self.assertTrue(post("review.submit", result)["data"]["ok"])
            self.assertEqual(self.submissions, [result])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
