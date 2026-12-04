import json
import sys
import tempfile
import unittest
from email import policy
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adp_sdk import ADPClient, ADPError


class RecordingOpener:
    def __init__(self):
        self.calls = []
        self.result = {"code": "success", "data": {"id": "fixture", "download_url": "https://example.com/file"}}

    def open(self, request, *, timeout):
        data = request.data
        content = data if isinstance(data, bytes) else b"".join(data or ())
        self.calls.append((request, timeout, content))
        reply = BytesIO(json.dumps(self.result).encode("utf-8"))
        reply.status = 200
        return reply


class FileUploadTests(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.source = Path(temp_dir.name) / "合同.pdf"
        self.content = b"%PDF-1.7\r\n" + b"\x00\xff" * 40_000
        self.source.write_bytes(self.content)
        self.opener = RecordingOpener()
        self.client = ADPClient(api_key="fixture-key", region="global", tenant="test-tenant", timeout=12,
                                opener=self.opener)

    def upload_parts(self):
        request, timeout, content = self.opener.calls[-1]
        self.assertEqual(request.full_url, "https://adp-global.laiye.com/open/agentic_engine/laiye/files/upload")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("X-api-key"), "fixture-key")
        self.assertEqual(timeout, 12)
        self.assertEqual(int(request.get_header("Content-length")), len(content))
        media_type = request.get_header("Content-type")
        self.assertTrue(media_type.startswith("multipart/form-data; boundary="))
        body = BytesParser(policy=policy.default).parsebytes(f"Content-Type: {media_type}\r\n\r\n".encode() + content)
        return {part.get_param("name", header="content-disposition"): part for part in body.iter_parts()}

    def test_upload_sends_named_file_and_optional_fields(self):
        result = self.client.files.upload(self.source, application_id="app-id", sharing_scope="user")

        self.assertEqual(result, self.opener.result)
        parts = self.upload_parts()
        self.assertEqual(set(parts), {"chunk", "application_id", "sharing_scope"})
        self.assertEqual(parts["chunk"].get_filename(), self.source.name)
        self.assertEqual(parts["chunk"].get_content_type(), "application/pdf")
        self.assertEqual(parts["chunk"].get_payload(decode=True), self.content)
        self.assertEqual(parts["application_id"].get_payload(), "app-id")
        self.assertEqual(parts["sharing_scope"].get_payload(), "user")

    def test_invoke_upload_omits_unspecified_fields(self):
        self.client.invoke("uploadDocFlowFile", body={"chunk": str(self.source)})

        parts = self.upload_parts()
        self.assertEqual(set(parts), {"chunk"})
        self.assertEqual(parts["chunk"].get_payload(decode=True), self.content)

    def test_upload_preserves_adp_error_handling(self):
        self.opener.result = {"code": "upload_failed", "message": "Upload failed"}

        with self.assertRaises(ADPError) as caught:
            self.client.files.upload(self.source)

        self.assertEqual(caught.exception.code, "upload_failed")
        self.assertEqual(caught.exception.status, 200)

    def test_document_calls_keep_the_document_tenant_and_json_body(self):
        self.client.documents.parse(file_url="https://example.com/file")

        request, _, content = self.opener.calls[-1]
        self.assertEqual(request.full_url,
                         "https://adp-global.laiye.com/open/agentic_doc_processor/test-tenant/v1/app/doc/recognize")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(content), {"file_url": "https://example.com/file"})
