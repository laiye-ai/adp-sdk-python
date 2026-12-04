"""Regressions for PDF source coordinates and protected page previews."""

import base64
import copy
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adp_sdk import ADPClient, ADPError, Preview, ViewerHandler, ViewerStore
from adp_sdk.viewer import normalize_view


def pdf_response():
    return {"code": "success", "data": {
        "status": 4,
        "doc_recognize_result": [{
            "page_num": 2, "image_width": 594, "image_height": 841,
            "document_content": "金额 123.00",
            "document_details": [{
                "text": "金额 123.00", "position": [{"points": [
                    {"x": 1000, "y": 1500}, {"x": 1500, "y": 1500},
                    {"x": 1500, "y": 1550}, {"x": 1000, "y": 1550},
                ]}],
            }],
        }],
        "convert_result": {"images": [{
            "page_num": 2, "width": 1652, "height": 2352,
            "url": "https://adp.laiye.com/web/agentic_doc_processor/laiye/file/page2",
        }]},
    }}


def fast_pdf_response():
    return {"code": "success", "data": {
        "status": 4, "doc_recognize_result": [], "metadata": {"success_count": 2},
        "extraction_result": [{"field_name": "金额", "field_values": [{
            "field_value": "123.00", "references": [{"page_no": 2, "points": [
                {"x": 1000, "y": 1500}, {"x": 1500, "y": 1500},
                {"x": 1500, "y": 1550}, {"x": 1000, "y": 1550},
            ]}],
        }]}],
    }}


class ConversionClient:
    def __init__(self, response=None, error=None):
        self.documents = self
        self.calls = []
        self.response = response if response is not None else {"code": "success", "data": {
            "img_detail_list": [{"page_num": 2, "width": 1652, "height": 2352,
                                 "img_url": "https://adp.laiye.com/web/agentic_doc_processor/laiye/file/page2"}],
        }}
        self.error = error

    def convert(self, **payload):
        self.calls.append(payload)
        if self.error:
            raise self.error
        return self.response


class ViewerGeometryTests(unittest.TestCase):
    def setUp(self):
        self.preview = Preview("original.pdf", "application/pdf", b"%PDF-1.7")

    def test_real_page_images_define_the_coordinate_space(self):
        result = normalize_view("parse", pdf_response(), self.preview)
        page = result["pages"][0]
        self.assertEqual((page["page"], page["width"], page["height"]), (2, 1652, 2352))
        self.assertEqual(page["blocks"][0]["sources"][0]["polygon"][0],
                         [1000 / 1652, 1500 / 2352])

    def test_uncertain_pdf_dimensions_never_produce_incorrect_boxes(self):
        response = pdf_response()
        response["data"]["convert_result"]["images"] = []
        page = normalize_view("parse", response, self.preview)["pages"][0]
        self.assertNotIn("width", page)
        self.assertNotIn("polygon", page["blocks"][0]["sources"][0])

    def test_page_preview_uses_same_origin_and_the_result_owner(self):
        class Download:
            calls = 0

            def download_preview(self, url):
                self.calls += 1
                return b"\x89PNG\r\n\x1a\nfixture"

        client = Download()
        store = ViewerStore()
        ref = store.register(owner="alice", kind="parse", preview=self.preview, response=pdf_response())
        handler = ViewerHandler(store, client=client)
        result = handler.handle({"version": 1, "action": "viewer.result", "ref": ref}, owner="alice")
        self.assertEqual(result["pages"][0]["preview"]["url"],
                         "/adp-sdk?asset=" + ref["id"] + "&page=2")
        first = handler.asset(ref["id"], owner="alice", page=2)
        self.assertIs(first, handler.asset(ref["id"], owner="alice", page=2))
        self.assertEqual(client.calls, 1)
        with self.assertRaises(LookupError):
            handler.asset(ref["id"], owner="bob", page=2)

    def test_preview_download_is_restricted_to_adp_files(self):
        client = ADPClient("test")
        for url in (
            "https://other.example/web/agentic_doc_processor/laiye/file/id",
            "https://adp.laiye.com/open/agentic_doc_processor/laiye/v1/user/payment",
            "https://adp.laiye.com/web/agentic_doc_processor/other/file/id",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                client.download_preview(url)

    def test_fast_pdf_prepares_page_images_once_without_recognizing_or_extracting(self):
        response = fast_pdf_response()
        original_response = copy.deepcopy(response)
        store = ViewerStore()
        ref = store.register(owner="alice", kind="extract", preview=self.preview, response=response)
        client = ConversionClient()
        handler = ViewerHandler(store, client=client)
        request = {"version": 1, "action": "viewer.result", "ref": ref}
        result = handler.handle(request, owner="alice")
        self.assertEqual(handler.handle(request, owner="alice"), result)
        self.assertEqual(client.calls, [{"file_base64": base64.b64encode(self.preview.content).decode("ascii"),
                                         "scale": 1, "result_mode": "url"}])
        self.assertEqual(response, original_response)
        page = result["pages"][0]
        self.assertEqual((page["page"], page["width"], page["height"]), (2, 1652, 2352))
        self.assertEqual(page["preview"]["url"], "/adp-sdk?asset=" + ref["id"] + "&page=2")
        source = result["fields"][0]["values"][0]["sources"][0]
        self.assertEqual(source["points"][0], [1000, 1500])
        self.assertEqual(source["polygon"][0], [1000 / 1652, 1500 / 2352])

    def test_task_status_and_unauthorized_calls_never_convert(self):
        store = ViewerStore()
        ref = store.register(owner="alice", kind="extract", preview=self.preview, response=fast_pdf_response())
        client = ConversionClient()
        handler = ViewerHandler(store, client=client)
        handler.handle({"version": 1, "action": "task.status", "ref": ref}, owner="alice")
        with self.assertRaises(LookupError):
            handler.handle({"version": 1, "action": "viewer.result", "ref": ref}, owner="bob")
        self.assertEqual(client.calls, [])

    def test_concurrent_viewer_requests_share_conversion(self):
        store = ViewerStore()
        ref = store.register(owner="alice", kind="extract", preview=self.preview, response=fast_pdf_response())
        client = ConversionClient()
        handler = ViewerHandler(store, client=client)
        start = Barrier(4)

        def request(_):
            start.wait(timeout=2)
            return handler.handle({"version": 1, "action": "viewer.result", "ref": ref}, owner="alice")

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(request, range(4)))
        self.assertEqual(len(client.calls), 1)
        self.assertTrue(all(result == results[0] for result in results))

    def test_failed_conversion_keeps_result_and_is_not_repeated(self):
        for client in (ConversionClient(response={"code": "success", "data": None}),
                       ConversionClient(error=ADPError("temporary failure", status=502))):
            with self.subTest(client=client):
                store = ViewerStore()
                ref = store.register(owner="alice", kind="extract", preview=self.preview, response=fast_pdf_response())
                handler = ViewerHandler(store, client=client)
                request = {"version": 1, "action": "viewer.result", "ref": ref}
                with self.assertLogs("adp_sdk.viewer", level="WARNING"):
                    result = handler.handle(request, owner="alice")
                self.assertEqual(handler.handle(request, owner="alice"), result)
                self.assertEqual(len(client.calls), 1)
                self.assertEqual(result["pages"], [])
                self.assertEqual(result["fields"][0]["values"][0]["text"], "123.00")
                self.assertNotIn("polygon", result["fields"][0]["values"][0]["sources"][0])

    def test_conversion_programming_errors_are_not_hidden(self):
        store = ViewerStore()
        ref = store.register(owner="alice", kind="extract", preview=self.preview, response=fast_pdf_response())
        handler = ViewerHandler(store, client=ConversionClient(error=TypeError("bug")))
        with self.assertRaises(TypeError):
            handler.handle({"version": 1, "action": "viewer.result", "ref": ref}, owner="alice")


if __name__ == "__main__":
    unittest.main()
