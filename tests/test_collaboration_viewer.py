import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adp_sdk import Preview, ViewerHandler, ViewerStore, register_collaboration_view


class PageClient:
    def __init__(self):
        self.documents = self
        self.downloads = []

    def convert(self, **kwargs):
        raise AssertionError("The collaboration viewer must use the task's original geometry")

    def download_preview(self, url):
        self.downloads.append(url)
        return b"\x89PNG\r\n\x1a\nfixture"


def field_with_reference(text, page=1):
    return {
        "field_name": "testcode", "field_prompt": "do not forward",
        "field_values": [{"field_value": text, "field_confidence": 0.85,
                          "references": [{"page_no": page, "search_text": "sample", "points": [
                              {"x": 40, "y": 60}, {"x": 70, "y": 60}, {"x": 70, "y": 90}, {"x": 40, "y": 90},
                          ]}]}],
    }


class CollaborationViewerTests(unittest.TestCase):
    def setUp(self):
        self.store = ViewerStore()
        self.client = PageClient()
        self.handler = ViewerHandler(self.store, client=self.client)
        self.original = Preview("sample.pdf", "application/pdf", b"%PDF-fixture")
        self.data = {"id": "review-task", "task_state": 2, "app_id": "app", "file_name": "sample.pdf"}
        self.config = {"data": {"app_id": "app", "extract_fields": [
            {"field_name": "testcode", "field_key": "test_code", "field_type": "string"},
        ]}}

    def view(self):
        return register_collaboration_view(self.store, self.handler, owner="reviewer", task={"data": self.data},
                                           config=self.config, preview=self.original)

    def test_pending_review_keeps_field_order_and_uses_its_matching_page_image(self):
        url = "https://adp.laiye.com/web/agentic_doc_processor/laiye/file/page1"
        self.data.update({
            "meta_data": {"api_key": "exclude this field"},
            "extraction_result": [field_with_reference("original")],
            "collaboration_result": [field_with_reference("review"), {"field_name": "other", "field_values": ["other"]}],
            "converted_file_detail_result": [{"page_num": 1, "width": 400, "height": 600, "url": url}],
        })
        payload = self.view()
        task, viewer = payload["task"], payload["viewer"]
        self.assertNotIn("meta_data", task)
        self.assertNotIn("field_prompt", task["fields"][0])
        self.assertEqual(task["fields"][0]["field_key"], "test_code")
        self.assertEqual(task["fields"][0]["field_type"], "string")
        self.assertEqual([field["field_name"] for field in task["fields"]], [field["name"] for field in viewer["fields"]])
        value = viewer["fields"][0]["values"][0]
        self.assertEqual((value["id"], value["text"]), ("f1-v1", "review"))
        self.assertEqual(value["sources"][0]["polygon"][0], [0.1, 0.1])
        query = parse_qs(urlsplit(viewer["pages"][0]["preview"]["url"]).query)
        with self.assertRaises(LookupError):
            self.handler.asset(query["asset"][0], owner="someone else", page=1)
        self.assertEqual(self.handler.asset(query["asset"][0], owner="reviewer", page=1).width, 400)
        self.assertEqual(self.client.downloads, [url])

    def test_completed_review_displays_final_table_and_preserves_cell_identity(self):
        self.config["data"]["extract_fields"].append({
            "field_name": "items", "field_type": "table", "sub_fields": [{"field_name": "date", "field_type": "date"}],
        })
        self.data.update({
            "task_state": 4,
            "collaboration_result": [field_with_reference("review")],
            "output_result": [
                {"field_name": "items", "field_values": [[{"field_name": "date", "field_values": ["2026-12-01"]}]]},
                field_with_reference("corrected"),
            ],
        })
        payload = self.view()
        table = payload["task"]["fields"][0]
        self.assertEqual(table["field_type"], "table")
        self.assertEqual(table["columns"], [{"field_name": "date", "field_type": "date"}])
        self.assertEqual(table["table_values"][0][0]["field_type"], "date")
        viewer_fields = payload["viewer"]["fields"]
        self.assertEqual(viewer_fields[0]["rows"][0]["cells"][0]["values"][0]["id"], "f1-r1-c1-v1")
        self.assertEqual(viewer_fields[1]["values"][0]["text"], "corrected")

    def test_pdf_without_matching_pages_only_links_to_known_page_numbers(self):
        self.data["collaboration_result"] = [field_with_reference("review", page=2)]
        self.data["converted_file_detail_result"] = [{"page_num": 2, "url": "https://example.test/preview"}]

        payload = self.view()

        self.assertEqual(payload["viewer"]["fields"][0]["values"][0]["sources"], [{"id": "f1-v1-s1", "page": 2}])
        self.assertTrue(payload["task"]["fields"][0]["field_values"][0]["references"][0]["points"])
        self.assertTrue(self.data["collaboration_result"][0]["field_values"][0]["references"][0]["points"])

    def test_pending_review_does_not_substitute_original_values_when_review_is_not_ready(self):
        self.data["extraction_result"] = [field_with_reference("original")]
        payload = self.view()
        self.assertEqual(payload["task"]["fields"], [])
        self.assertEqual(payload["viewer"]["fields"], [])

    def test_explicit_empty_table_preserves_configured_columns(self):
        self.config["data"]["extract_fields"].append({
            "field_name": "items", "field_type": "table", "sub_fields": [{"field_name": "number", "field_type": "string"}],
        })
        self.data["collaboration_result"] = [{
            "field_name": "items", "table_values": [],
            "field_values": [[{"field_name": "number", "field_values": ["legacy value"]}]],
        }]

        payload = self.view()

        self.assertEqual(payload["task"]["fields"][0]["columns"][0]["field_name"], "number")
        self.assertEqual(payload["task"]["fields"][0]["table_values"], [])
        self.assertEqual(payload["viewer"]["fields"][0]["rows"], [])

    def test_without_preview_keeps_sheet_references_and_does_not_register_assets(self):
        field = field_with_reference("review")
        sheet_reference = {"type": "sheet_range", "sheet_index": 0, "sheet_name": "Summary", "cell_range": "A1:B2"}
        value = field["field_values"][0]
        value["references"][0]["source_location"] = sheet_reference
        value["sourceLocation"] = {"type": "sheet_range", "sheetIndex": 1, "cellRange": "A1"}
        self.data["collaboration_result"] = [field]
        self.data["converted_file_detail_result"] = [{
            "page_num": 1, "width": 400, "height": 600, "url": "https://example.test/preview",
        }]

        def unexpected_call(*args, **kwargs):
            self.fail("Preparing fields for a native preview must not register viewer assets")

        self.store.register = unexpected_call
        self.handler.handle = unexpected_call
        payload = register_collaboration_view(self.store, self.handler, owner="reviewer", task=self.data,
                                              config=self.config)

        self.assertEqual(payload["viewer"], {
            "schemaVersion": 1, "kind": "extract", "preview": None, "pages": [], "fields": [{
                "id": "f1", "name": "testcode", "values": [{"id": "f1-v1", "text": "review", "sources": []}], "rows": [],
            }],
        })
        review_value = payload["task"]["fields"][0]["field_values"][0]
        self.assertEqual(review_value["references"][0], value["references"][0])
        self.assertEqual(review_value["sourceLocation"], value["sourceLocation"])
