"""Prepare an authorized collaboration task for a host's review UI."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit

from .viewer import Preview, ViewerHandler, ViewerStore, _page, normalize_view


_TASK_FIELDS = (
    "id", "task_number", "app_id", "app_name", "rule_id", "rule_name", "file_id", "file_name", "data_name",
    "task_state", "task_state_name", "created_at", "updated_at", "completed_time",
)
_RESULT_GROUPS = ("extraction_result", "collaboration_result", "output_result")
_VALUE_FIELDS = ("field_value", "field_value_translation", "field_confidence", "calibrated_confidence")
_VERIFY_FIELDS = ("verification_passed", "rule_matched", "matched_reason")
_FIELD_TYPES = {1: "string", 2: "date", 3: "table", 4: "number"}
_PREVIEW_MIMES = {"application/pdf", "image/png", "image/jpeg"}
_NATIVE_SOURCE_FIELDS = (
    "type", "sheet_index", "sheet_name", "cell_range", "image_id", "anchor_range", "image_bbox", "image_size",
    "sheetIndex", "sheetName", "cellRange", "imageId", "anchorRange", "imageBbox", "imageSize",
)


def register_collaboration_view(
        store: ViewerStore, handler: ViewerHandler, *, owner: str, task: Mapping[str, Any],
        config: Mapping[str, Any] | None = None, preview: Preview | None = None,
        enforce_review_access: bool = False) -> dict[str, Any]:
    """Return public review fields and a viewer result for a task and its matching document.

    The host resolves authorization and can supply a matching PDF or image preview. A host with its
    own preview can omit the bytes and receive the fields and their viewer IDs. ``task`` and ``config``
    can be OpenAPI response envelopes or their data objects. The handler must use the given store.
    """
    if not owner:
        raise ValueError("A collaboration task owner is required")
    if enforce_review_access and not callable(handler._authorize_review):
        raise ValueError("An authorization callback is required for protected collaboration assets")
    if preview is not None and (preview.mime not in _PREVIEW_MIMES or not preview.content):
        raise ValueError("Collaboration preview must be a PDF, PNG, or JPEG document")
    data = _response_data(task)
    configuration = _response_data(config) if config is not None else {}
    if not data.get("id") or type(data.get("task_state")) is not int or data["task_state"] not in range(1, 7):
        raise ValueError("A collaboration task ID and state are required")
    if configuration.get("app_id") and configuration["app_id"] != data.get("app_id"):
        raise ValueError("The configuration must belong to the collaboration task's application")

    configured_fields = _objects(configuration.get("extract_fields"))
    task_fields = [field for group in _RESULT_GROUPS for field in _objects(data.get(group))]
    review_task = _select(data, _TASK_FIELDS)
    for group in _RESULT_GROUPS:
        review_task[group] = [_review_field(field, configured_fields, task_fields)
                              for field in _objects(data.get(group))]
    for neighbor in ("prev_task", "next_task"):
        if isinstance(data.get(neighbor), Mapping) and data[neighbor].get("id"):
            review_task[neighbor] = {"id": data[neighbor]["id"]}
    review_task["task_overall_validation"] = [_review_field(field, [], [])
                                              for field in _objects(data.get("task_overall_validation"))]
    classifications = data.get("document_classification_detail")
    if isinstance(classifications, Mapping):
        review_task["document_classification_detail"] = {
            "detected_ranges": [_select(item, ("document_type", "confidence_score", "pages"))
                                for item in _objects(classifications.get("detected_ranges"))]
        }

    state = data["task_state"]
    if state in (3, 4) and isinstance(data.get("output_result"), list):
        fields = review_task["output_result"]
    elif state == 2:
        fields = review_task["collaboration_result"]
    else:
        fields = review_task["collaboration_result"] or review_task["extraction_result"]
    review_task["fields"] = fields

    viewer_fields = deepcopy(fields)
    if preview is None:
        _restrict_viewer_references(viewer_fields, None)
        result = normalize_view("extract", {"extraction_result": viewer_fields}, Preview("", "", b""))
        return {"task": review_task, "viewer": {**result, "preview": None}}

    images = _page_images(data.get("converted_file_detail_result"))
    if preview.mime == "application/pdf":
        _restrict_viewer_references(viewer_fields, {image["page_num"] for image in images})
    ref = store.register(owner=owner, kind="extract", preview=preview, response={"data": {
        "extraction_result": viewer_fields, "convert_result": {"images": images},
    }}, review_task_id=data["id"] if enforce_review_access else None)
    viewer = handler.handle({"version": 1, "action": "viewer.result", "ref": ref}, owner=owner)
    return {"task": review_task, "viewer": viewer}


def _response_data(response: Mapping[str, Any]) -> Mapping[str, Any]:
    if "data" not in response:
        return response
    data = response["data"]
    if response.get("code", "success") != "success" or not isinstance(data, Mapping):
        raise ValueError("Expected a successful ADP response with data")
    return data


def _select(data: Mapping[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: deepcopy(data[key]) for key in keys if key in data}


def _objects(values: Any) -> list[Mapping[str, Any]]:
    return [item for item in values if isinstance(item, Mapping)] if isinstance(values, list) else []


def _matching_field(field: Mapping[str, Any], candidates: list[Mapping[str, Any]]) -> Mapping[str, Any]:
    for key in ("field_key", "field_name"):
        value = field.get(key)
        if value:
            matched = next((item for item in candidates if item.get(key) == value), None)
            if matched is not None:
                return matched
    return {}


def _field_identity(field: Mapping[str, Any], config: Mapping[str, Any],
                    related: Mapping[str, Any]) -> dict[str, Any]:
    identity = {}
    for key in ("field_key", "field_name"):
        if value := field.get(key) or config.get(key) or related.get(key):
            identity[key] = value
    for candidate in (field, config, related):
        kind = candidate.get("field_type")
        if isinstance(kind, str) and kind in _FIELD_TYPES.values():
            identity["field_type"] = kind
            break
        if type(kind) is int and kind in _FIELD_TYPES:
            identity["field_type"] = _FIELD_TYPES[kind]
            break
    return identity


def _review_field(field: Mapping[str, Any], configs: list[Mapping[str, Any]],
                  related_fields: list[Mapping[str, Any]]) -> dict[str, Any]:
    config = _matching_field(field, configs)
    related = _matching_field(field, [item for item in related_fields if item.get("field_key")])
    result = _field_identity(field, config, related)
    result.update(_select(field, ("field_verify_state", "field_confidence", "calibrated_confidence", "matched_reason")))
    if isinstance(field.get("field_verify_detail"), Mapping):
        result["field_verify_detail"] = _select(field["field_verify_detail"], _VERIFY_FIELDS)
    if "references" in field:
        result["references"] = _review_references(field["references"])
    _copy_native_sources(field, result)

    values = field.get("field_values", field.get("field_value", []))
    table_values = field.get("table_values")
    legacy_rows = isinstance(values, list) and any(isinstance(row, list) for row in values)
    if result.get("field_type") == "table" or legacy_rows or table_values:
        result["field_type"] = "table"
        columns = _objects(config.get("sub_fields"))
        if not isinstance(table_values, list) and legacy_rows:
            table_values = values
        result["table_values"] = _review_rows(table_values, columns)
        result["columns"] = [_field_identity(column, {}, {}) for column in columns]
        if isinstance(field.get("table_verify_values"), list):
            result["table_verify_values"] = _review_rows(field["table_verify_values"], columns)
    else:
        result["field_values"] = _review_values(values)
        if "field_verify_values" in field:
            result["field_verify_values"] = _review_values(field["field_verify_values"])
    return result


def _review_rows(rows: Any, columns: list[Mapping[str, Any]]) -> list[list[dict[str, Any]]]:
    if not isinstance(rows, list):
        return []
    return [[_review_field(cell, columns, []) for cell in _objects(row)] for row in rows if isinstance(row, list)]


def _review_values(values: Any) -> list[dict[str, Any]]:
    items = values if isinstance(values, list) else [values]
    results = []
    for item in items:
        if isinstance(item, Mapping):
            value = _select(item, _VALUE_FIELDS)
            if "references" in item:
                value["references"] = _review_references(item["references"])
            _copy_native_sources(item, value)
            results.append(value)
        elif not isinstance(item, list):
            results.append({"field_value": item})
    return results


def _review_references(references: Any) -> Any:
    if isinstance(references, Mapping):
        result = _select(references, ("page_no", "page_num", "points", "search_text", *_NATIVE_SOURCE_FIELDS))
        _copy_native_sources(references, result)
        return result
    if isinstance(references, list):
        return [_review_references(item) for item in references if isinstance(item, (Mapping, list))]
    return []


def _copy_native_sources(source: Mapping[str, Any], result: dict[str, Any]) -> None:
    for key in ("source_location", "sourceLocation"):
        if isinstance(source.get(key), Mapping):
            result[key] = _select(source[key], _NATIVE_SOURCE_FIELDS)


def _page_images(value: Any) -> list[dict[str, Any]]:
    images = []
    for image in _objects(value):
        page = _page(image.get("page_num"))
        width, height, url = image.get("width"), image.get("height"), image.get("url")
        if not page or type(width) is not int or width < 1 or type(height) is not int or height < 1:
            continue
        if not isinstance(url, str):
            continue
        try:
            target = urlsplit(url)
            if (target.scheme in {"http", "https"} and target.hostname and target.username is None
                    and target.password is None and not target.fragment):
                images.append({"page_num": page, "width": width, "height": height, "url": url})
        except ValueError:
            continue
    return images


def _restrict_viewer_references(value: Any, known_pages: set[int] | None) -> None:
    """Keep only links and points that apply to this viewer's document preview."""
    if isinstance(value, dict):
        if known_pages is None:
            value.pop("references", None)
        elif "points" in value and _page(value.get("page_no", value.get("page_num"))) not in known_pages:
            value.pop("points")
        for item in value.values():
            _restrict_viewer_references(item, known_pages)
    elif isinstance(value, list):
        for item in value:
            _restrict_viewer_references(item, known_pages)
