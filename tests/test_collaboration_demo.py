import importlib.util
import json
import unittest
from pathlib import Path
from types import SimpleNamespace


VIEWER_DIR = Path(__file__).resolve().parents[2] / "adp-web-components"
if not VIEWER_DIR.exists():
    raise unittest.SkipTest("The demo integration tests require the sibling adp-web-components checkout.")
EXAMPLE = VIEWER_DIR / "examples" / "python-html" / "server.py"
spec = importlib.util.spec_from_file_location("adp_review_demo_server", EXAMPLE)
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


class ReviewDemoTests(unittest.TestCase):
    def handler(self, task):
        collaboration = SimpleNamespace(get_task=lambda _id: {"data": task})
        client = SimpleNamespace(collaboration=collaboration, _origin="https://adp.example", _tenant="laiye")
        handler = object.__new__(demo.DemoRequest)
        handler.server = SimpleNamespace(client=client)
        handler.context = handler.server
        return handler

    def test_rejects_unknown_fields_duplicate_names_and_completed_tasks(self):
        task = {"task_state": 2, "collaboration_result": [{"field_name": "invoice"}]}
        handler = self.handler(task)
        handler._validate_review("id", [{"field_name": "invoice", "field_type": "string"}])
        with self.assertRaisesRegex(ValueError, "不存在"):
            handler._validate_review("id", [{"field_name": "unknown", "field_type": "string"}])
        task["collaboration_result"].append({"field_name": "invoice"})
        with self.assertRaisesRegex(ValueError, "同名"):
            handler._validate_review("id", [{"field_name": "invoice", "field_type": "string"}])
        task["task_state"] = 4
        with self.assertRaisesRegex(ValueError, "待处理"):
            handler._validate_review("id", [{"field_name": "invoice", "field_type": "string"}])

    def test_manifest_rewrites_images_and_retrieves_only_task_images(self):
        task = {"file_name": "book.xlsx", "spreadsheet_manifest_url": "https://adp.example/manifest"}
        handler = self.handler(task)
        manifest = {"sheets": [{"images": [{"id": "image_1", "artifact_ref": "https://adp.example/image"}]}]}
        png = b"\x89PNG\r\n\x1a\nimage"

        def read(_task, *, url=None):
            if url == task["spreadsheet_manifest_url"]:
                return json.dumps(manifest).encode()
            if url == "https://adp.example/image":
                return png
            raise LookupError("missing")

        handler._read_collaboration_file = read
        content, mime = handler._collaboration_source("review1")
        self.assertEqual(mime, "application/json; charset=utf-8")
        self.assertEqual(json.loads(content)["sheets"][0]["images"][0]["artifact_ref"],
                         "/api/collaboration/tasks/review1/source-image/image_1")
        self.assertEqual(handler._collaboration_image("review1", "image_1"), (png, "image/png"))
        with self.assertRaises(LookupError):
            handler._collaboration_image("review1", "unknown")

    def test_rejects_foreign_preview_url_before_fetching(self):
        handler = self.handler({})
        with self.assertRaises(LookupError):
            handler._read_collaboration_file({}, url="https://foreign.example/web/agentic_doc_processor/laiye/file/id")

    def test_missing_preview_keeps_review_fields_available(self):
        task = {"id": "review1", "app_id": "app1", "task_state": 2, "file_name": "sample.pdf",
                "collaboration_result": [{"field_name": "invoice", "field_key": "invoice",
                                          "field_values": [{"field_value": "A"}]}]}
        handler = self.handler(task)
        handler.server.client.applications = SimpleNamespace(config=lambda _id: {"data": {"app_id": "app1"}})
        handler.server.store = demo.ViewerStore()
        handler.server.viewer = demo.ViewerHandler(handler.server.store)
        handler._read_collaboration_file = lambda _task: (_ for _ in ()).throw(LookupError("missing"))
        result = handler._collaboration("review1")
        self.assertEqual(result["task"]["fields"][0]["field_name"], "invoice")
        self.assertIsNone(result["viewer"]["preview"])


if __name__ == "__main__":
    unittest.main()
