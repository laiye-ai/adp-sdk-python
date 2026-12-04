"""Picture blocks remain owned by a viewer reference and use same-origin assets."""

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adp_sdk import ADPClient, ADPError, Preview, ViewerHandler, ViewerStore

BASE = "https://adp.laiye.com/web/agentic_doc_processor/laiye/file/"
PNG = b"\x89PNG\r\n\x1a\nexample"


def response(*urls):
    return {"code": "success", "data": {"status": 4, "doc_recognize_result": [{
        "page_num": 1, "document_content": "ordinary text", "document_details": [
            {"type": "Picture", "text": url, "layout_label": "header_image",
             "position": [{"points": [[1, 1], [5, 1], [5, 5], [1, 5]]}]}
            for url in urls
        ] + [{"type": "Text", "text": "ordinary text"}],
    }]}}


class PictureClient(ADPClient):
    def __init__(self, data=None):
        super().__init__("test-key")
        self.reads = []
        self.queries = []
        self.data = data
        self.documents = self

    def download_preview(self, url, **kwargs):
        self._validate_preview_url(url)
        self.reads.append(url)
        return PNG

    def query_parse(self, task_id):
        self.queries.append(task_id)
        return self.data


class PictureTests(unittest.TestCase):
    def setUp(self):
        self.preview = Preview("file.png", "image/png", PNG, 100, 100)
        self.store = ViewerStore()
        self.client = PictureClient()
        self.handler = ViewerHandler(self.store, client=self.client)

    def test_picture_is_bound_to_owner_result_and_does_not_expose_url(self):
        ref = self.store.register(owner="alice", kind="parse", preview=self.preview,
                                  response=response(BASE + "picture-id"))
        payload = self.handler.handle({"version": 1, "action": "viewer.result", "ref": ref}, owner="alice")
        picture = payload["pages"][0]["blocks"][0]
        self.assertEqual(picture["kind"], "image")
        self.assertEqual(picture["layoutLabel"], "header_image")
        self.assertEqual(picture["markdown"], "")
        self.assertEqual(picture["sources"][0]["page"], 1)
        self.assertEqual(picture["sources"][0]["polygon"][0], [0.01, 0.01])
        self.assertNotIn(BASE, json.dumps(payload))
        query = parse_qs(urlsplit(picture["image"]["url"]).query)
        self.assertEqual(query, {"asset": [ref["id"]], "block": ["p1-b1"]})
        self.assertEqual(self.client.reads, [])
        with self.assertRaises(LookupError):
            self.handler.asset(ref["id"], owner="mallory", block="p1-b1")
        with self.assertRaises(LookupError):
            self.handler.asset(ref["id"], owner="alice", block="p1-b2")
        with self.assertRaises(LookupError):
            self.handler.asset(ref["id"], owner="alice", page=1, block="p1-b1")
        asset = self.handler.asset(ref["id"], owner="alice", block="p1-b1")
        self.assertEqual((asset.mime, asset.content), ("image/png", PNG))
        self.assertIs(asset, self.handler.asset(ref["id"], owner="alice", block="p1-b1"))
        self.assertEqual(self.client.reads, [BASE + "picture-id"])

    def test_untrusted_urls_do_not_become_proxy_targets(self):
        urls = (
            "https://other.example/web/agentic_doc_processor/laiye/file/id",
            "https://adp.laiye.com/web/agentic_doc_processor/other/file/id",
            "https://adp.laiye.com/web/agentic_doc_processor/laiye/file/id/next",
            "https://adp.laiye.com/open/agentic_doc_processor/laiye/v1/user/payment",
            "https://evil@adp.laiye.com/web/agentic_doc_processor/laiye/file/id",
            "https://adp.laiye.com/web/agentic_doc_processor/laiye/file/id#fragment",
            "data:image/svg+xml,<svg/>",
        )
        ref = self.store.register(owner="alice", kind="parse", preview=self.preview, response=response(*urls))
        result = self.handler.handle({"version": 1, "action": "viewer.result", "ref": ref}, owner="alice")
        for index, block in enumerate(result["pages"][0]["blocks"][:-1], 1):
            self.assertNotIn("image", block)
            self.assertNotIn("_picture_url", block)
            with self.assertRaises(LookupError):
                self.handler.asset(ref["id"], owner="alice", block=f"p1-b{index}")
        self.assertEqual(self.client.reads, [])

    def test_async_result_preserves_picture_binding(self):
        self.client.data = response(BASE + "async-picture")
        ref = self.store.register_task(owner="alice", kind="parse", preview=self.preview, task_id="task-1")
        request = {"version": 1, "action": "viewer.result", "ref": ref}
        payload = self.handler.handle(request, owner="alice")
        self.assertEqual(payload["pages"][0]["blocks"][0]["kind"], "image")
        self.assertEqual(self.handler.asset(ref["id"], owner="alice", block="p1-b1").content, PNG)
        self.assertEqual(self.client.queries, ["task-1"])

    def test_full_page_image_map_is_exact_and_limited_to_trusted_picture_blocks(self):
        trusted = BASE + "included"
        absent = BASE + "absent"
        untrusted = "https://other.example/file/image"
        data = response(trusted, absent, untrusted)
        full_markdown = f"![trusted]({trusted}) ![other]({untrusted})"
        data["data"]["doc_recognize_result"][0]["document_content"] = full_markdown
        ref = self.store.register(owner="alice", kind="parse", preview=self.preview, response=data)
        page = self.handler.handle({"version": 1, "action": "viewer.result", "ref": ref}, owner="alice")["pages"][0]
        self.assertEqual(page["markdown"], full_markdown)
        self.assertEqual(page["imageMap"], {trusted: page["blocks"][0]["image"]["url"]})
        self.assertNotIn("image", page["blocks"][2])

    def test_full_page_image_map_handles_html_escaped_query(self):
        trusted = BASE + "included?a=1&b=2"
        data = response(trusted)
        data["data"]["doc_recognize_result"][0]["document_content"] = f'<img src="{BASE}included?a=1&amp;b=2">'
        ref = self.store.register(owner="alice", kind="parse", preview=self.preview, response=data)
        page = self.handler.handle({"version": 1, "action": "viewer.result", "ref": ref}, owner="alice")["pages"][0]
        self.assertEqual(page["imageMap"], {trusted: page["blocks"][0]["image"]["url"]})

    def test_picture_rejects_non_image_bytes(self):
        self.client.download_preview = lambda _url: b"<svg onload=alert(1)>"
        ref = self.store.register(owner="alice", kind="parse", preview=self.preview,
                                  response=response(BASE + "picture-id"))
        with self.assertRaises(LookupError):
            self.handler.asset(ref["id"], owner="alice", block="p1-b1")

    def test_download_preview_refuses_redirects(self):
        paths = []

        class Redirect(BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/steal")
                self.end_headers()

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f"http://127.0.0.1:{server.server_port}"
            client = ADPClient("test-key", base_url=origin)
            with self.assertRaises(ADPError):
                client.download_preview(origin + "/web/agentic_doc_processor/laiye/file/id")
            self.assertEqual(paths, ["/web/agentic_doc_processor/laiye/file/id"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
