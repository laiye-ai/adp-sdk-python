"""Collaboration actions and task-bound resources for the SDK viewer protocol."""
from __future__ import annotations

import json
import re
import struct
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import Request

from .client import ADPError
from .collaboration_viewer import _response_data, register_collaboration_view
from .viewer import Preview

_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_MAX_BYTES = 25 * 1024 * 1024
_CREDENTIALS = {"apikey", "accesskey", "appkey", "appsecret", "accesssecret", "secretkey", "accesstoken", "authorization"}


def _without_credentials(value):
    if isinstance(value, dict):
        return {key: _without_credentials(item) for key, item in value.items()
                if not isinstance(key, str) or key.casefold().replace("_", "").replace("-", "") not in _CREDENTIALS}
    if isinstance(value, list):
        return [_without_credentials(item) for item in value]
    return value


def _id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("A valid collaboration task or image ID is required")
    return value


def _jpeg_size(content):
    offset = 2
    has_orientation_metadata = False
    frames = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
    while offset + 4 <= len(content) and content[offset] == 0xFF:
        offset += 1
        while offset < len(content) and content[offset] == 0xFF:
            offset += 1
        if offset + 3 > len(content):
            return None
        marker = content[offset]
        length = int.from_bytes(content[offset + 1:offset + 3], "big")
        if marker in {0xD9, 0xDA} or length < 2 or offset + length + 1 > len(content):
            return None
        if marker == 0xE1 and content[offset + 3:offset + 9] == b"Exif\0\0":
            exif = content[offset + 9:offset + length + 1]
            if len(exif) < 8 or exif[:2] not in {b"II", b"MM"}:
                return None
            order = "little" if exif[:2] == b"II" else "big"
            start = int.from_bytes(exif[4:8], order)
            if start + 2 > len(exif):
                return None
            count = int.from_bytes(exif[start:start + 2], order)
            if start + 2 + 12 * count > len(exif):
                return None
            for i in range(count):
                entry = exif[start + 2 + 12 * i:start + 14 + 12 * i]
                if int.from_bytes(entry[:2], order) == 0x0112:
                    has_orientation_metadata = int.from_bytes(entry[8:10], order) != 1
        if marker in frames and length >= 8:
            if has_orientation_metadata:
                return None
            height, width = struct.unpack_from(">HH", content, offset + 4)
            return width, height
        offset += length + 1
    return None


def _preview(name, content):
    suffix = Path(name).suffix.lower()
    size = None
    if suffix == ".pdf" and content.startswith(b"%PDF-"):
        mime = "application/pdf"
    elif suffix == ".png" and len(content) >= 24 and content.startswith(b"\x89PNG\r\n\x1a\n") and content[12:16] == b"IHDR":
        mime = "image/png"
        size = struct.unpack_from(">II", content, 16)
    elif suffix in {".jpg", ".jpeg"} and content.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
        size = _jpeg_size(content)
    else:
        raise LookupError("The document preview is unavailable.")
    width, height = size or (None, None)
    return Preview(name, mime, content, width, height)


class CollaborationViewer:
    """Internal actions; callers must authorize each task and resource access."""
    def __init__(self, handler):
        self.handler = handler
        self.client = handler._client

    def _authorize(self, owner, task_id, action):
        _id(task_id)
        check = self.handler._authorize_review
        if not owner or self.client is None or not callable(check) or not check(owner, task_id, action):
            raise LookupError("Collaboration task unavailable.")

    def _task(self, task_id):
        task = _response_data(self.client.collaboration.get_task(task_id))
        if task.get("id") != task_id:
            raise LookupError("Collaboration task unavailable.")
        return task

    def _file(self, task, *, url=None):
        if url is None:
            file_id = _id(task.get("file_id"))
            url = f"{self.client._origin}/web/agentic_doc_processor/{quote(self.client._tenant, safe='')}/file/{file_id}"
        try:
            target, base = urlsplit(url), urlsplit(self.client._origin)
            prefix = f"/web/agentic_doc_processor/{quote(self.client._tenant, safe='')}/file/"
            if (target.scheme != base.scheme or target.netloc != base.netloc or target.query or target.fragment
                    or target.username is not None or target.password is not None
                    or not target.path.startswith(prefix) or not _ID.fullmatch(target.path[len(prefix):])):
                raise LookupError("Document preview unavailable.")
        except (TypeError, ValueError) as error:
            raise LookupError("Document preview unavailable.") from error
        request = Request(url, headers={"X-API-KEY": self.client._key})
        try:
            with self.client._opener.open(request, timeout=self.client._timeout) as response:
                content = response.read(_MAX_BYTES + 1)
        except OSError as error:
            raise ADPError("Unable to read the collaboration document.") from error
        if not content or len(content) > _MAX_BYTES:
            raise ValueError("The document is empty or exceeds the supported size.")
        return content

    def handle(self, action, task_id, result, *, owner):
        self._authorize(owner, task_id, action)
        if action == "review.get":
            return self._get(task_id, owner)
        if action != "review.submit":
            raise ValueError("Unsupported collaboration action")
        if not isinstance(result, dict) or set(result) != {"file_task_id", "collaboration_result"}:
            raise ValueError("A matching task and review fields are required.")
        if result["file_task_id"] != task_id or not isinstance(result["collaboration_result"], list):
            raise ValueError("A matching task and review fields are required.")
        with self.handler._review_submit_lock:
            if task_id in self.handler._review_submissions:
                raise ValueError("该任务正在提交，请先核对审核结果。")
            self.handler._review_submissions.add(task_id)
        try:
            self._validate(task_id, result["collaboration_result"], owner=owner)
            return _without_credentials(self.client.collaboration.submit_result(**result))
        finally:
            with self.handler._review_submit_lock:
                self.handler._review_submissions.discard(task_id)

    def _get(self, task_id, owner):
        task = self._task(task_id)
        config = _response_data(self.client.applications.config(_id(task.get("app_id"))))
        name = task.get("file_name") or "document"
        if not isinstance(name, str) or any(c in name for c in "/\\\r\n\0") or len(name) > 255:
            raise ValueError("Invalid document name")
        suffix = Path(name).suffix.lower()
        if suffix in {".xlsx", ".md", ".markdown"}:
            result = register_collaboration_view(self.handler._store, self.handler, owner=owner,
                                                 task=task, config=config, preview=None)
            result["task"]["document_preview"] = {
                "kind": "spreadsheet" if suffix == ".xlsx" else "markdown",
                "url": self.handler._endpoint + "?review=" + quote(task_id, safe="") + "&source=document",
                "name": name,
            }
            return result
        try:
            preview = _preview(name, self._file(task))
        except (ADPError, LookupError, ValueError):
            preview = None
        return register_collaboration_view(self.handler._store, self.handler, owner=owner,
                                           task=task, config=config, preview=preview, enforce_review_access=True)

    def _validate(self, task_id, fields, *, owner):
        task = self._task(task_id)
        if task.get("task_state") != 2:
            raise ValueError("任务已不是待处理状态，请重新加载。")
        names = [field.get("field_name") for field in task.get("collaboration_result", []) if isinstance(field, dict)]
        if not fields or len(names) != len(set(names)):
            raise ValueError("审核字段为空或存在同名字段，无法安全提交。")
        config = _response_data(self.client.applications.config(_id(task.get("app_id"))))
        prepared = register_collaboration_view(self.handler._store, self.handler, owner=owner,
                                               task=task, config=config, preview=None)
        types = {field.get("field_name"): field.get("field_type")
                 for field in prepared["task"]["collaboration_result"]}
        submitted = set()
        existing = {field["field_name"]: field for field in task.get("collaboration_result", [])
                    if isinstance(field, dict) and isinstance(field.get("field_name"), str)}
        for field in fields:
            if not isinstance(field, dict) or field.get("field_name") not in names:
                raise ValueError("审核字段不存在，请重新加载任务。")
            name = field["field_name"]
            if name in submitted or field.get("field_type") not in {"string", "date", "table"}:
                raise ValueError("审核字段重复或类型不受支持。")
            if types.get(name) not in {"string", "date", "table"} or field["field_type"] != types[name]:
                raise ValueError("审核字段类型不匹配或无法确认，请重新加载任务。")
            original = existing[name]
            raw = original.get("field_values", original.get("field_value", []))
            if field["field_type"] == "table":
                if "field_values" in field:
                    raise ValueError("表格字段不能同时传入普通字段值。")
                rows = original.get("table_values")
                if not isinstance(rows, list):
                    rows = [value for value in raw if isinstance(value, list)] if isinstance(raw, list) else []
                new_rows = field.get("table_values")
                if not isinstance(new_rows, list):
                    raise ValueError("审核表格格式不正确。")
                for row in new_rows:
                    if not isinstance(row, list):
                        raise ValueError("审核表格行格式不正确。")
                    for cell in row:
                        if (not isinstance(cell, dict) or not isinstance(cell.get("field_name"), str)
                                or not isinstance(cell.get("field_values"), list)
                                or any(not isinstance(value, dict) or not isinstance(value.get("field_value"), str)
                                       for value in cell["field_values"])):
                            raise ValueError("审核表格单元格格式不正确。")
                if rows and not new_rows:
                    raise ValueError(name + " 的删减超出当前接口可保存的范围。请至少保留一行。")
            else:
                old_values = ([value for value in raw if not isinstance(value, list)] if isinstance(raw, list)
                              else [] if raw is None else [raw])
                new_values = field.get("field_values")
                if "table_values" in field or not isinstance(new_values, list) or any(not isinstance(value, str) for value in new_values):
                    raise ValueError("审核字段值格式不正确。")
                if len(new_values) < len(old_values):
                    raise ValueError(name + " 的删减超出当前接口可保存的范围。可以删除本次新增的值，或清空原有值的内容。")
            submitted.add(name)

    def asset(self, task_id, source, *, image_id, owner):
        self._authorize(owner, task_id, "review.get")
        task = self._task(task_id)
        suffix = Path(task.get("file_name") or "").suffix.lower()
        if source == "document" and image_id is None:
            if suffix in {".md", ".markdown"}:
                return Preview(task.get("file_name") or "document.md", "text/plain; charset=utf-8", self._file(task))
            if suffix == ".xlsx":
                manifest = json.loads(self._file(task, url=task.get("spreadsheet_manifest_url") or ""))
                for sheet in manifest.get("sheets", []):
                    for image in sheet.get("images", []):
                        image_id_value = image.get("id")
                        image["artifact_ref"] = (self.handler._endpoint + "?review=" + quote(task_id, safe="") +
                                                 "&source=image&image=" + quote(image_id_value, safe="")) if (
                                                     isinstance(image_id_value, str) and _ID.fullmatch(image_id_value)) else ""
                return Preview("manifest.json", "application/json", json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
        if source == "image" and suffix == ".xlsx":
            _id(image_id)
            manifest = json.loads(self._file(task, url=task.get("spreadsheet_manifest_url") or ""))
            images = [image for sheet in manifest.get("sheets", []) for image in sheet.get("images", [])
                      if image.get("id") == image_id]
            if len(images) != 1:
                raise LookupError("Spreadsheet image unavailable.")
            content = self._file(task, url=images[0].get("artifact_ref") or "")
            if content.startswith(b"\x89PNG\r\n\x1a\n"):
                mime = "image/png"
            elif content.startswith(b"\xff\xd8\xff"):
                mime = "image/jpeg"
            elif content.startswith((b"GIF87a", b"GIF89a")):
                mime = "image/gif"
            elif content.startswith(b"RIFF") and content[8:12] == b"WEBP":
                mime = "image/webp"
            else:
                raise LookupError("Spreadsheet image unavailable.")
            return Preview("image", mime, content)
        raise LookupError("Document preview unavailable.")
