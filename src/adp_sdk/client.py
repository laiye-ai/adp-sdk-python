from __future__ import annotations

import json
import os
import ssl
from collections.abc import Iterable, Mapping
from mimetypes import guess_type
from pathlib import Path
from typing import Any, BinaryIO
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, OpenerDirector, Request, build_opener
from uuid import uuid4


REGIONS = {"cn": "https://adp.laiye.com", "global": "https://adp-global.laiye.com"}
RECOGNIZE_APP = "ootb_k7m2x9p4v1n8w3q6r5t0y2b4"
JSON = dict[str, Any]

OPERATIONS = {
    "extractDocument": ("POST", "/app/doc/extract"),
    "createDocumentExtractTask": ("POST", "/app/doc/extract/create/task"),
    "queryDocumentExtractTask": ("GET", "/app/doc/extract/query/task/{task_id}"),
    "recognizeDocument": ("POST", "/app/doc/recognize"),
    "createDocumentRecognizeTask": ("POST", "/app/doc/recognize/create/task"),
    "queryDocumentRecognizeTask": ("GET", "/app/doc/recognize/query/task/{task_id}"),
    "extractDocumentDirectFast": ("POST", "/app/doc/extract/direct-fast"),
    "convertDocument": ("POST", "/doc/convert"),
    "createDocumentConvertTask": ("POST", "/doc/convert/create/task"),
    "queryDocumentConvertTask": ("GET", "/doc/convert/query/task/{task_id}"),
    "listWebhookEvents": ("GET", "/webhook/events"),
    "createWebhook": ("POST", "/webhook/create"),
    "listWebhooks": ("GET", "/webhook/list"),
    "updateWebhook": ("POST", "/webhook/update"),
    "deleteWebhook": ("POST", "/webhook/delete"),
    "queryWebhookLogs": ("POST", "/webhook/logs"),
    "listExtractionTemplates": ("GET", "/app-manage/templates"),
    "createExtractionApp": ("POST", "/app-manage/create"),
    "deleteExtractionApp": ("POST", "/app-manage/delete"),
    "updateExtractionApp": ("POST", "/app-manage/update"),
    "getExtractionAppConfig": ("POST", "/app-manage/config"),
    "listExtractionApps": ("GET", "/app-list"),
    "deleteExtractionAppVersion": ("POST", "/app-manage/version/delete"),
    "generateExtractionFieldConfig": ("POST", "/app-manage/field-config/generate"),
    "getUserPayment": ("GET", "/user/payment"),
    "queryRoutedExtractionTask": ("GET", "/app/doc/extract/routed/query/task/{task_id}"),
    "createRoutedExtractionTask": ("POST", "/app/doc/extract/routed/create/task"),
    "extractRoutedDocument": ("POST", "/app/doc/extract/routed"),
    "queryClassificationTask": ("GET", "/app/doc/classify/query/task/{task_id}"),
    "createClassificationTask": ("POST", "/app/doc/classify/create/task"),
    "classifyDocument": ("POST", "/app/doc/classify"),
    "publishApplicationVersion": ("POST", "/app-manage/version/publish"),
    "verifyDomesticInvoice": ("POST", "/app/invoice/verify"),
    "uploadDocFlowFile": ("POST", "/open/agentic_engine/laiye/files/upload"),
    "getCollaborationTask": ("GET", "/collaboration/task/{task_id}"),
    "updateCollaborationResult": ("POST", "/collaboration/result/update"),
}


class ADPError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, code: object = None, response: object = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.response = response


class _RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "Redirect refused", headers, fp)


class ADPClient:
    """Synchronous HTTP client. Async ADP tasks have separate submit/query methods."""

    def __init__(self, api_key: str | None = None, *, region: str = "cn", tenant: str = "laiye",
                 base_url: str | None = None, language: str | None = None, timeout: float = 120,
                 ssl_context: ssl.SSLContext | None = None, opener: OpenerDirector | None = None):
        key = (api_key if api_key is not None else os.getenv("ADP_API_KEY", "")).strip()
        if not key or "\r" in key or "\n" in key:
            raise ValueError("Set ADP_API_KEY or pass api_key to ADPClient.")
        if region not in REGIONS:
            raise ValueError("region must be cn or global")
        if not tenant or timeout <= 0:
            raise ValueError("tenant and a positive timeout are required")
        base = urlsplit(base_url or REGIONS[region])
        if (base.scheme not in {"http", "https"} or not base.hostname or base.username is not None
                or base.password is not None or base.query or base.fragment or base.path not in {"", "/"}):
            raise ValueError("base_url must be an HTTP(S) origin")
        self.region = region
        self._key = key
        self._timeout = timeout
        self._origin = f"{base.scheme}://{base.netloc}"
        self._tenant = tenant
        self._prefix = f"{base.scheme}://{base.netloc}/open/agentic_doc_processor/{_segment(tenant)}/v1"
        self._language = language or ("zh-CN" if region == "cn" else "en-US")
        self._opener = opener or build_opener(_RejectRedirect(), HTTPSHandler(context=ssl_context))
        self.documents = Documents(self)
        self.applications = Applications(self)
        self.webhooks = Webhooks(self)
        self.account = Account(self)
        self.files = Files(self)
        self.collaboration = Collaboration(self)

    def _validate_preview_url(self, url: str) -> None:
        """Reject links outside this client's own ADP tenant file service."""
        target = urlsplit(url)
        trusted = urlsplit(self._origin)
        allowed_paths = (
            f"/web/agentic_doc_processor/{_segment(self._tenant)}/file/",
            f"/web/agentic_engine/{_segment(self._tenant)}/file/",
        )
        if (target.scheme != trusted.scheme or target.netloc != trusted.netloc or target.fragment
                or target.username is not None or target.password is not None
                or not any(target.path.startswith(prefix) and target.path[len(prefix):]
                           and "/" not in target.path[len(prefix):]
                           and all(c.isalnum() or c in "_-" for c in target.path[len(prefix):])
                           for prefix in allowed_paths)):
            raise ValueError("Preview URL must identify a file on this ADP service.")

    def download_preview(self, url: str, *, max_bytes: int = 25 * 1024 * 1024) -> bytes:
        """Read an image returned by ADP, using the client's existing credentials."""
        self._validate_preview_url(url)
        if not isinstance(max_bytes, int) or max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        request = Request(url, headers={"X-API-KEY": self._key, "Accept": "image/png,image/jpeg"})
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                if response.status != 200:
                    raise ADPError("ADP preview is unavailable.", status=response.status)
                content = response.read(max_bytes + 1)
        except HTTPError as error:
            error.close()
            raise ADPError("ADP preview is unavailable.", status=error.code) from error
        except (URLError, TimeoutError, OSError) as error:
            raise ADPError("Could not read the ADP preview.") from error
        if len(content) > max_bytes:
            raise ADPError("ADP preview exceeds the supported size.")
        if not (content.startswith(b"\x89PNG\r\n\x1a\n") or content.startswith(b"\xff\xd8\xff")):
            raise ADPError("ADP preview did not contain a supported page image.")
        return content

    def invoke(self, operation: str, *, body: Mapping[str, Any] | None = None,
               query: Mapping[str, Any] | None = None, task_id: str | None = None) -> JSON:
        method, path = OPERATIONS[operation]
        if operation == "uploadDocFlowFile":
            if query or task_id is not None:
                raise ValueError("File upload accepts only a request body")
            return self._upload_file(method, self._origin + path, body or {})
        if "{task_id}" in path:
            if not task_id:
                raise ValueError("task_id is required")
            path = path.replace("{task_id}", _segment(task_id))
        if query:
            values = []
            for name, value in query.items():
                for item in value if isinstance(value, (list, tuple)) else (value,):
                    if item is not None:
                        values.append((name, str(item).lower() if isinstance(item, bool) else item))
            if values:
                path += "?" + urlencode(values)
        if body is None:
            return self._request_json(method, self._prefix + path)
        if method == "GET":
            raise ValueError("GET operations accept query parameters instead of a request body")
        data = json.dumps(dict(body), ensure_ascii=False, allow_nan=False).encode("utf-8")
        return self._request_json(method, self._prefix + path, data=data, content_type="application/json")

    def _upload_file(self, method: str, url: str, body: Mapping[str, Any]) -> JSON:
        if "chunk" not in body or body.keys() - {"chunk", "application_id", "sharing_scope"}:
            raise ValueError("Provide a chunk file path and optional application_id and sharing_scope")
        if body.get("sharing_scope") not in (None, "user", "application"):
            raise ValueError("sharing_scope must be user or application")
        source = Path(body["chunk"])
        boundary = uuid4().hex
        parts = []
        for name in ("application_id", "sharing_scope"):
            value = body.get(name)
            if value is None:
                continue
            if not isinstance(value, str):
                raise TypeError(f"{name} must be a string")
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n')
        filename = source.name.replace("\\", "\\\\").replace('"', "%22").replace("\r", "%0D").replace("\n", "%0A")
        media_type = guess_type(source.name)[0] or "application/octet-stream"
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="chunk"; filename="{filename}"\r\n'
                     f"Content-Type: {media_type}\r\n\r\n")
        prefix = "".join(parts).encode("utf-8")
        suffix = f"\r\n--{boundary}--\r\n".encode("ascii")
        with source.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            data = _multipart_parts(prefix, stream, size, suffix)
            return self._request_json(method, url, data=data, content_type=f"multipart/form-data; boundary={boundary}",
                                      content_length=len(prefix) + size + len(suffix))

    def _request_json(self, method: str, url: str, *, data: bytes | Iterable[bytes] | None = None,
                      content_type: str | None = None, content_length: int | None = None) -> JSON:
        headers = {"X-API-KEY": self._key, "Accept": "application/json", "Accept-Language": self._language}
        if content_type is not None:
            headers["Content-Type"] = content_type
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                status = response.status
                content = response.read()
        except HTTPError as error:
            with error:
                status = error.code
                content = error.read()
        except (URLError, TimeoutError, OSError) as error:
            raise ADPError("Could not complete the ADP request.") from error
        try:
            result = json.loads(content)
        except (ValueError, UnicodeError):
            result = None
        code = result.get("code") if isinstance(result, dict) else None
        if not 200 <= status < 300 or (code is not None and code not in ("success", 200, "200", 0, "0")):
            message = (result.get("message") or result.get("detail")) if isinstance(result, dict) else None
            message = message if isinstance(message, str) else f"ADP request failed (HTTP {status})."
            message = message.replace(self._key, "[redacted]")
            raise ADPError(message, status=status, code=code, response=result)
        if not isinstance(result, dict):
            raise ADPError("ADP returned an unexpected response.", status=status)
        return result


def _multipart_parts(prefix: bytes, stream: BinaryIO, size: int, suffix: bytes) -> Iterable[bytes]:
    yield prefix
    while size:
        block = stream.read(min(size, 64 * 1024))
        if not block:
            raise OSError("The upload file was truncated while reading it")
        size -= len(block)
        yield block
    yield suffix


def _segment(value: str) -> str:
    if not value or value in {".", ".."} or any(part in value for part in ("/", "\\", "?", "#", "%")):
        raise ValueError("Invalid ADP path identifier")
    return quote(value, safe="")


class _Resource:
    def __init__(self, client: ADPClient):
        self._client = client

    def _body(self, operation: str, payload: Mapping[str, Any]) -> JSON:
        return self._client.invoke(operation, body=payload)

    def _query(self, operation: str, query: Mapping[str, Any]) -> JSON:
        return self._client.invoke(operation, query=query)

    def _task(self, operation: str, task_id: str) -> JSON:
        return self._client.invoke(operation, task_id=task_id)


class Documents(_Resource):
    def parse(self, **payload: Any) -> JSON:
        return self._body("recognizeDocument", payload)

    def submit_parse(self, **payload: Any) -> JSON:
        return self._body("createDocumentRecognizeTask", payload)

    def query_parse(self, task_id: str) -> JSON:
        return self._task("queryDocumentRecognizeTask", task_id)

    def extract(self, **payload: Any) -> JSON:
        return self._body("extractDocument", payload)

    def submit_extract(self, **payload: Any) -> JSON:
        return self._body("createDocumentExtractTask", payload)

    def query_extract(self, task_id: str) -> JSON:
        return self._task("queryDocumentExtractTask", task_id)

    def extract_direct(self, **payload: Any) -> JSON:
        return self._body("extractDocumentDirectFast", payload)

    def convert(self, **payload: Any) -> JSON:
        return self._body("convertDocument", payload)

    def submit_convert(self, **payload: Any) -> JSON:
        return self._body("createDocumentConvertTask", payload)

    def query_convert(self, task_id: str) -> JSON:
        return self._task("queryDocumentConvertTask", task_id)

    def classify(self, **payload: Any) -> JSON:
        return self._body("classifyDocument", payload)

    def submit_classify(self, **payload: Any) -> JSON:
        return self._body("createClassificationTask", payload)

    def query_classify(self, task_id: str) -> JSON:
        return self._task("queryClassificationTask", task_id)

    def extract_routed(self, **payload: Any) -> JSON:
        return self._body("extractRoutedDocument", payload)

    def submit_routed(self, **payload: Any) -> JSON:
        return self._body("createRoutedExtractionTask", payload)

    def query_routed(self, task_id: str) -> JSON:
        return self._task("queryRoutedExtractionTask", task_id)

    def verify_invoice(self, **payload: Any) -> JSON:
        return self._body("verifyDomesticInvoice", payload)


class Applications(_Resource):
    def list(self, **query: Any) -> JSON:
        return self._query("listExtractionApps", query)

    def templates(self, **query: Any) -> JSON:
        return self._query("listExtractionTemplates", query)

    def create(self, **payload: Any) -> JSON:
        return self._body("createExtractionApp", payload)

    def update(self, app_id: str, **payload: Any) -> JSON:
        return self._body("updateExtractionApp", {**payload, "app_id": app_id})

    def config(self, app_id: str, **payload: Any) -> JSON:
        return self._body("getExtractionAppConfig", {**payload, "app_id": app_id})

    def delete(self, app_id: str) -> JSON:
        return self._body("deleteExtractionApp", {"app_id": app_id})

    def delete_version(self, app_id: str, config_version: str) -> JSON:
        return self._body("deleteExtractionAppVersion", {"app_id": app_id, "config_version": config_version})

    def publish_version(self, app_id: str, config_version: str | None = None) -> JSON:
        payload = {"app_id": app_id}
        if config_version is not None:
            payload["config_version"] = config_version
        return self._body("publishApplicationVersion", payload)

    def recommend_fields(self, **payload: Any) -> JSON:
        return self._body("generateExtractionFieldConfig", payload)


class Webhooks(_Resource):
    def events(self, **query: Any) -> JSON:
        return self._query("listWebhookEvents", query)

    def list(self, **query: Any) -> JSON:
        return self._query("listWebhooks", query)

    def create(self, **payload: Any) -> JSON:
        return self._body("createWebhook", payload)

    def update(self, **payload: Any) -> JSON:
        return self._body("updateWebhook", payload)

    def delete(self, **payload: Any) -> JSON:
        return self._body("deleteWebhook", payload)

    def logs(self, **payload: Any) -> JSON:
        return self._body("queryWebhookLogs", payload)


class Account(_Resource):
    def payment(self) -> JSON:
        return self._query("getUserPayment", {})


class Collaboration(_Resource):
    def get_task(self, task_id: str) -> JSON:
        return self._task("getCollaborationTask", task_id)

    def submit_result(self, **payload: Any) -> JSON:
        return self._body("updateCollaborationResult", payload)


class Files(_Resource):
    def upload(self, path: str | os.PathLike[str], *, application_id: str | None = None,
               sharing_scope: str | None = None) -> JSON:
        """Upload a local file and return its ID and download URL in the response."""
        return self._body("uploadDocFlowFile", {"chunk": path, "application_id": application_id,
                                                "sharing_scope": sharing_scope})
