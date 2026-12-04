from __future__ import annotations

import base64
import logging
import math
import time
from collections import OrderedDict
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from html import unescape
from threading import Lock
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from .client import ADPClient, ADPError


_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Preview:
    name: str
    mime: str
    content: bytes
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class _StoredView:
    owner: str
    kind: str
    preview: Preview
    expires_at: float
    result: dict[str, Any] | None = None
    task_id: str | None = None
    page_assets: dict[int, "_RemotePreview"] = field(default_factory=dict)
    geometry_prepared: bool = False
    preparation_lock: Any = field(default_factory=Lock, repr=False, compare=False)
    review_task_id: str | None = None


@dataclass(frozen=True)
class _RemotePreview:
    url: str
    width: int
    height: int


class ViewerPending(RuntimeError):
    """The registered ADP job is still running."""


class ViewerStore:
    """In-memory storage for synchronous viewer results in a single service process."""

    def __init__(self, *, max_entries: int = 12, ttl: int = 1800):
        if max_entries < 1 or ttl < 1:
            raise ValueError("max_entries and ttl must be positive")
        self._entries: OrderedDict[str, _StoredView] = OrderedDict()
        self._max_entries = max_entries
        self._ttl = ttl
        self._lock = Lock()
        self._asset_cache: OrderedDict[tuple[str, int | str], Preview] = OrderedDict()
        self._asset_cache_bytes = 0
        self._max_asset_cache_bytes = 64 * 1024 * 1024

    def register(self, *, owner: str, kind: str, preview: Preview, response: dict[str, Any],
                 review_task_id: str | None = None) -> dict[str, str]:
        return self._register(owner, kind, preview, result=normalize_view(kind, response, preview),
                              page_assets=_converted_page_assets(response), review_task_id=review_task_id)

    def register_task(self, *, owner: str, kind: str, preview: Preview, task_id: str) -> dict[str, str]:
        """Bind an authorized async ADP task and the matching preview to a viewer reference."""
        if not task_id:
            raise ValueError("task_id is required")
        return self._register(owner, kind, preview, task_id=task_id)

    def _register(self, owner: str, kind: str, preview: Preview, *, result: dict[str, Any] | None = None,
                  task_id: str | None = None, page_assets: dict[int, _RemotePreview] | None = None,
                  review_task_id: str | None = None) -> dict[str, str]:
        if not owner or kind not in {"parse", "extract"}:
            raise ValueError("The viewer needs an owner and a parse or extract result")
        key = uuid4().hex
        with self._lock:
            self._prune()
            self._entries[key] = _StoredView(owner, kind, preview, time.monotonic() + self._ttl,
                                             result, task_id, page_assets or {}, review_task_id=review_task_id)
            if len(self._entries) > self._max_entries:
                removed, _ = self._entries.popitem(last=False)
                self._remove_assets(removed)
        return {"kind": kind, "id": key}

    def _prune(self) -> None:
        now = time.monotonic()
        while self._entries:
            key = next(iter(self._entries))
            if self._entries[key].expires_at > now:
                break
            self._entries.popitem(last=False)
            self._remove_assets(key)

    def _remove_assets(self, key: str) -> None:
        for asset_key in [item for item in self._asset_cache if item[0] == key]:
            self._asset_cache_bytes -= len(self._asset_cache.pop(asset_key).content)

    def get(self, key: str, *, owner: str) -> _StoredView:
        with self._lock:
            self._prune()
            entry = self._entries.get(key)
            if not entry or entry.owner != owner:
                raise LookupError("Viewer result unavailable or expired.")
            return entry

    def cache_result(self, key: str, entry: _StoredView, result: dict[str, Any],
                     page_assets: dict[int, _RemotePreview] | None = None, *,
                     geometry_prepared: bool = False) -> None:
        with self._lock:
            if self._entries.get(key) is entry and entry.expires_at > time.monotonic():
                self._entries[key] = _StoredView(entry.owner, entry.kind, entry.preview, entry.expires_at,
                                                 result, page_assets=page_assets or {},
                                                 geometry_prepared=geometry_prepared,
                                                 preparation_lock=entry.preparation_lock,
                                                 review_task_id=entry.review_task_id)

    def cached_asset(self, key: str, page: int | str, *, owner: str) -> Preview | None:
        self.get(key, owner=owner)
        with self._lock:
            cache_key = (key, page)
            found = self._asset_cache.get(cache_key)
            if found:
                self._asset_cache.move_to_end(cache_key)
            return found

    def cache_asset(self, key: str, page: int | str, preview: Preview, *, owner: str) -> None:
        self.get(key, owner=owner)
        with self._lock:
            cache_key = (key, page)
            previous = self._asset_cache.pop(cache_key, None)
            if previous:
                self._asset_cache_bytes -= len(previous.content)
            self._asset_cache[cache_key] = preview
            self._asset_cache_bytes += len(preview.content)
            while self._asset_cache_bytes > self._max_asset_cache_bytes and self._asset_cache:
                _, removed = self._asset_cache.popitem(last=False)
                self._asset_cache_bytes -= len(removed.content)


class ViewerHandler:
    """Viewer actions for a host that has already resolved the current user."""

    def __init__(self, store: ViewerStore, *, endpoint: str = "/adp-sdk", client: ADPClient | None = None,
                 authorize_review: Callable[[str, str, str], bool] | None = None):
        if not endpoint.startswith("/") or endpoint.startswith("//") or "?" in endpoint or "#" in endpoint:
            raise ValueError("Viewer endpoint must be a same-origin path")
        self._store = store
        self._endpoint = endpoint
        self._client = client
        self._authorize_review = authorize_review
        self._review_submit_lock = Lock()
        self._review_submissions: set[str] = set()

    def handle(self, request: dict[str, Any], *, owner: str) -> dict[str, Any]:
        action = request.get("action")
        if type(request.get("version")) is not int or request["version"] != 1 or action not in (
                "task.status", "viewer.result", "viewer.preview", "review.get", "review.submit"):
            raise ValueError("Unsupported viewer request")
        ref = request.get("ref")
        if not isinstance(ref, dict) or not isinstance(ref.get("id"), str) or not isinstance(ref.get("kind"), str):
            raise ValueError("A viewer reference is required")
        if action in ("review.get", "review.submit"):
            if ref["kind"] != "collaboration":
                raise ValueError("A collaboration reference is required")
            from .collaboration_sdk import CollaborationViewer
            return CollaborationViewer(self).handle(action, ref["id"], request.get("result"), owner=owner)
        entry = self._store.get(ref["id"], owner=owner)
        self._check_review_asset(entry, owner)
        if ref["kind"] != entry.kind:
            raise LookupError("Viewer result unavailable or expired.")
        preview = self._preview(entry, ref["id"])
        if action == "viewer.preview":
            return preview
        state, result = self._result(ref["id"], entry)
        if action == "task.status":
            return {"state": state, "ref": {"kind": entry.kind, "id": ref["id"]}}
        if state == "pending":
            raise ViewerPending("Viewer result is not ready yet.")
        if result is None:
            raise LookupError("Viewer task failed or the result is no longer available.")
        current = self._store.get(ref["id"], owner=owner)
        result = self._prepare_pdf_geometry(ref["id"], current)
        current = self._store.get(ref["id"], owner=owner)
        pages = []
        for page in result["pages"]:
            source_blocks = page.get("blocks", [])
            public_blocks = [self._public_block(block, ref["id"]) for block in source_blocks]
            markdown = page.get("markdown")
            decoded_markdown = unescape(markdown) if isinstance(markdown, str) else ""
            image_map = {
                source["_picture_url"]: public["image"]["url"]
                for source, public in zip(source_blocks, public_blocks)
                if isinstance(source.get("_picture_url"), str) and public.get("image")
                and source["_picture_url"] in decoded_markdown
            }
            page = {**page, "blocks": public_blocks}
            if image_map:
                page["imageMap"] = image_map
            page_number = page["page"]
            if page_number in current.page_assets:
                page = {**page, "preview": {
                    "url": self._endpoint + "?asset=" + quote(ref["id"], safe="") + "&page=" + str(page_number),
                    "mime": "image/png", "name": f"page-{page_number}.png",
                }}
            pages.append(page)
        return {**result, "pages": pages, "preview": preview}

    def _public_block(self, block: dict[str, Any], key: str) -> dict[str, Any]:
        result = dict(block)
        url = result.pop("_picture_url", None)
        if result.get("kind") == "image" and isinstance(url, str) and self._client:
            try:
                self._client._validate_preview_url(url)
            except (ValueError, AttributeError):
                pass
            else:
                result["image"] = {
                    "url": self._endpoint + "?asset=" + quote(key, safe="") + "&block=" + quote(result["id"], safe=""),
                    "alt": "图片",
                }
        return result

    def _prepare_pdf_geometry(self, key: str, entry: _StoredView) -> dict[str, Any]:
        """Obtain matching PDF page images without running recognition or extraction again."""
        if not self._client or not _needs_pdf_geometry(entry):
            return entry.result
        with entry.preparation_lock:
            current = self._store.get(key, owner=entry.owner)
            if not _needs_pdf_geometry(current):
                return current.result
            try:
                response = self._client.documents.convert(
                    file_base64=base64.b64encode(current.preview.content).decode("ascii"),
                    scale=1, result_mode="url",
                )
                page_assets = _conversion_page_assets(response)
                if not page_assets:
                    _logger.warning("PDF page previews unavailable: document conversion returned no usable page images.")
            except ADPError as error:
                # Missing preview geometry must not invalidate the existing extraction.
                _logger.warning("PDF page previews unavailable: document conversion failed (%s).", type(error).__name__)
                page_assets = {}
            page_assets = {**page_assets, **current.page_assets}
            result = _with_page_geometry(current.result, page_assets) if page_assets else current.result
            self._store.cache_result(key, current, result, page_assets, geometry_prepared=True)
            return result

    def _result(self, key: str, entry: _StoredView) -> tuple[str, dict[str, Any] | None]:
        if entry.result is not None:
            return "done", entry.result
        if not self._client or not entry.task_id:
            raise LookupError("Asynchronous viewer queries require an ADP client.")
        query = self._client.documents.query_parse if entry.kind == "parse" else self._client.documents.query_extract
        response = query(entry.task_id)
        state = _data(response).get("status")
        if state in (4, "4", "success", "succeeded"):
            result = normalize_view(entry.kind, response, entry.preview)
            self._store.cache_result(key, entry, result, _converted_page_assets(response))
            return "done", result
        if state in (0, 1, 2, "0", "1", "2", "pending", "running"):
            return "pending", None
        return "error", None

    def asset(self, key: str, *, owner: str, page: int | None = None, block: str | None = None) -> Preview:
        entry = self._store.get(key, owner=owner)
        self._check_review_asset(entry, owner)
        if block is not None:
            if page is not None or not isinstance(block, str) or not block or len(block) > 128 or not self._client:
                raise LookupError("Picture preview unavailable.")
            matches = [item for result_page in (entry.result or {}).get("pages", [])
                       for item in result_page.get("blocks", [])
                       if item.get("id") == block and item.get("kind") == "image"]
            if len(matches) != 1 or not isinstance(matches[0].get("_picture_url"), str):
                raise LookupError("Picture preview unavailable.")
            url = matches[0]["_picture_url"]
            try:
                self._client._validate_preview_url(url)
            except (ValueError, AttributeError) as error:
                raise LookupError("Picture preview unavailable.") from error
            cache_key = "block:" + block
            cached = self._store.cached_asset(key, cache_key, owner=owner)
            if cached:
                return cached
            content = self._client.download_preview(url)
            if content.startswith(b"\x89PNG\r\n\x1a\n"):
                mime, extension = "image/png", "png"
            elif content.startswith(b"\xff\xd8\xff"):
                mime, extension = "image/jpeg", "jpg"
            else:
                raise LookupError("Picture preview unavailable.")
            image = Preview("picture." + extension, mime, content)
            self._store.cache_asset(key, cache_key, image, owner=owner)
            return image
        if page is None:
            return entry.preview
        if type(page) is not int or page < 1:
            raise ValueError("A positive page number is required.")
        asset = entry.page_assets.get(page)
        if not asset or not self._client:
            raise LookupError("Page preview unavailable.")
        cached = self._store.cached_asset(key, page, owner=owner)
        if cached:
            return cached
        content = self._client.download_preview(asset.url)
        mime = "image/png" if content.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
        image = Preview(f"page-{page}.png" if mime == "image/png" else f"page-{page}.jpg",
                        mime, content, asset.width, asset.height)
        self._store.cache_asset(key, page, image, owner=owner)
        return image

    def review_asset(self, task_id: str, *, owner: str, source: str, image_id: str | None = None) -> Preview:
        """Read an authorized collaboration document or embedded spreadsheet image."""
        from .collaboration_sdk import CollaborationViewer
        return CollaborationViewer(self).asset(task_id, source, image_id=image_id, owner=owner)

    def _check_review_asset(self, entry: _StoredView, owner: str) -> None:
        if entry.review_task_id and (not callable(self._authorize_review)
                                     or not self._authorize_review(owner, entry.review_task_id, "review.get")):
            raise LookupError("Collaboration task unavailable.")

    def _preview(self, entry: _StoredView, key: str) -> dict[str, Any]:
        preview = entry.preview
        return {"url": self._endpoint + "?asset=" + quote(key, safe=""), "mime": preview.mime,
                "name": preview.name}


def normalize_view(kind: str, response: dict[str, Any], preview: Preview) -> dict[str, Any]:
    data = _data(response)
    pages = []
    page_assets = _converted_page_assets(response)
    page_sizes = {number: (asset.width, asset.height) for number, asset in page_assets.items()}
    originals = _array(data.get("doc_recognize_result"))
    for page_index, raw in enumerate(originals, 1):
        if not isinstance(raw, dict):
            continue
        page = _page(raw.get("page_num")) or page_index
        page_size = page_sizes.get(page) or _preview_size(preview, page)
        if page_size:
            page_sizes[page] = page_size
        blocks = []
        for index, block in enumerate(_array(raw.get("document_details")), 1):
            if not isinstance(block, dict) or not isinstance(block.get("text"), str):
                continue
            block_id = f"p{page}-b{index}"
            item = {"id": block_id, "markdown": block["text"],
                    "sources": _sources(block.get("position"), block_id, page_sizes, default_page=page)}
            if block.get("type") == "Picture":
                item.update(kind="image", markdown="", _picture_url=block["text"])
                if block.get("layout_label") in ("header_image", "footer_image"):
                    item["layoutLabel"] = block["layout_label"]
            blocks.append(item)
        if not blocks and isinstance(raw.get("document_content"), str) and raw["document_content"]:
            blocks.append({"id": f"p{page}-content", "markdown": raw["document_content"], "sources": []})
        item = {"page": page, "markdown": raw.get("document_content") or "", "blocks": blocks}
        if page_size:
            item.update(zip(("width", "height"), page_size))
        pages.append(item)
    existing_pages = {item["page"] for item in pages}
    for number, asset in page_assets.items():
        if number not in existing_pages:
            pages.append({"page": number, "width": asset.width, "height": asset.height,
                          "markdown": "", "blocks": []})
    pages.sort(key=lambda item: item["page"])
    if not pages and (size := _preview_size(preview, 1)):
        page_sizes[1] = size
        pages.append({"page": 1, "width": size[0], "height": size[1], "markdown": "", "blocks": []})
    fields = [_field(field, f"f{index}", page_sizes) for index, field in
              enumerate(_array(data.get("extraction_result")), 1) if isinstance(field, dict)]
    return {"schemaVersion": 1, "kind": kind, "pages": pages, "fields": fields}


def _converted_page_assets(response: dict[str, Any]) -> dict[int, _RemotePreview]:
    data = _data(response)
    converted = data.get("convert_result")
    if not isinstance(converted, dict):
        return {}
    result = {}
    for image in _array(converted.get("images")):
        if not isinstance(image, dict):
            continue
        page = _page(image.get("page_num"))
        width, height, url = image.get("width"), image.get("height"), image.get("url")
        if page and type(width) is int and width > 0 and type(height) is int and height > 0 and isinstance(url, str) and url:
            result[page] = _RemotePreview(url, width, height)
    return result


def _conversion_page_assets(response: dict[str, Any]) -> dict[int, _RemotePreview]:
    """Read the public document-conversion response, not an internal converter payload."""
    data = _data(response)
    images = [{**image, "url": image.get("img_url")}
              for image in _array(data.get("img_detail_list")) if isinstance(image, dict)]
    return _converted_page_assets({"data": {"convert_result": {"images": images}}})


def _view_sources(value: Any):
    if isinstance(value, dict):
        for source in _array(value.get("sources")):
            if isinstance(source, dict):
                yield source
        for key, child in value.items():
            if key != "sources":
                yield from _view_sources(child)
    elif isinstance(value, list):
        for child in value:
            yield from _view_sources(child)


def _needs_pdf_geometry(entry: _StoredView) -> bool:
    return bool(entry.kind == "extract" and entry.preview.mime == "application/pdf"
                and entry.result is not None and not entry.geometry_prepared
                and any(source.get("coordinateSpace") == "pixels" and source.get("points")
                        and source.get("page") not in entry.page_assets
                        for source in _view_sources(entry.result)))


def _with_page_geometry(result: dict[str, Any], page_assets: dict[int, _RemotePreview]) -> dict[str, Any]:
    prepared = deepcopy(result)
    pages = {item["page"]: item for item in prepared["pages"]}
    for number, asset in page_assets.items():
        page = pages.setdefault(number, {"page": number, "markdown": "", "blocks": []})
        page.update(width=asset.width, height=asset.height)
    prepared["pages"] = [pages[number] for number in sorted(pages)]
    for source in _view_sources(prepared):
        asset = page_assets.get(source.get("page"))
        points = source.get("points")
        if asset and source.get("coordinateSpace") == "pixels" and points:
            if all(0 <= x <= asset.width and 0 <= y <= asset.height for x, y in points):
                source["polygon"] = [[x / asset.width, y / asset.height] for x, y in points]
    return prepared


def _field(field: dict[str, Any], prefix: str, sizes: dict[int, tuple[int, int]]) -> dict[str, Any]:
    name = str(field.get("field_name") or field.get("field_key") or prefix)
    raw_values = field.get("field_values") if "field_values" in field else field.get("field_value")
    values = []
    if raw_values is not None and not isinstance(raw_values, list):
        raw_values = [raw_values]
    for index, raw in enumerate(_array(raw_values), 1):
        if isinstance(raw, list):
            continue
        item = raw if isinstance(raw, dict) else {"field_value": raw}
        value_id = f"{prefix}-v{index}"
        refs = item.get("references")
        if not refs and len(raw_values) == 1:
            refs = field.get("references")
        values.append({"id": value_id, "text": _field_text(item.get("field_value")),
                       "sources": _sources(refs, value_id, sizes)})
    rows = []
    raw_rows = field.get("table_values")
    if raw_rows is None and any(isinstance(item, list) for item in _array(raw_values)):
        raw_rows = raw_values
    for index, row in enumerate(_array(raw_rows), 1):
        if not isinstance(row, list):
            continue
        row_id = f"{prefix}-r{index}"
        cells = [_field(cell, f"{row_id}-c{idx}", sizes) for idx, cell in enumerate(row, 1)
                 if isinstance(cell, dict)]
        if cells:
            rows.append({"id": row_id, "cells": cells})
    return {"id": prefix, "name": name, "values": values, "rows": rows}


def _sources(refs: Any, prefix: str, sizes: dict[int, tuple[int, int]], *, default_page: int | None = None):
    sources = []
    for index, ref in enumerate(_references(refs), 1):
        page = _page(ref.get("page_no", ref.get("page_num"))) or default_page
        if not page:
            continue
        points = []
        for point in _array(ref.get("points")):
            if isinstance(point, dict):
                xy = (point.get("x"), point.get("y"))
            elif isinstance(point, (tuple, list)) and len(point) == 2:
                xy = point
            else:
                break
            if not all(type(value) in (int, float) and math.isfinite(value) for value in xy):
                break
            points.append(list(xy))
        source = {"id": f"{prefix}-s{index}", "page": page}
        if len(points) >= 3 and len(points) == len(_array(ref.get("points"))):
            size = sizes.get(page)
            if size and all(0 <= x <= size[0] and 0 <= y <= size[1] for x, y in points):
                source["polygon"] = [[x / size[0], y / size[1]] for x, y in points]
            elif all(x >= 0 and y >= 0 for x, y in points):
                # Keep the original measurements for diagnostics or a known matching preview.
                source.update(points=points, coordinateSpace="pixels")
        sources.append(source)
    return sources


def _references(value: Any, depth: int = 0):
    if isinstance(value, dict):
        yield value
    elif isinstance(value, list) and depth < 10:
        for ref in value:
            yield from _references(ref, depth + 1)


def _array(value: Any) -> list:
    return value if isinstance(value, list) else []


def _page(number: Any) -> int | None:
    if isinstance(number, str) and number.isascii() and number.isdecimal() and len(number) <= 8:
        number = int(number)
    return number if type(number) is int and number >= 1 else None


def _preview_size(preview: Preview, page: int) -> tuple[int, int] | None:
    if page == 1 and preview.width and preview.height and preview.mime.startswith("image/"):
        return preview.width, preview.height
    return None


def _field_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return ""
    return str(value)


def _data(response: dict[str, Any]) -> dict[str, Any]:
    data = response.get("data")
    return data if isinstance(data, dict) else response
