# ADP Python SDK

**English** · [简体中文](README_CN.md)

## What is ADP SDK?
Laiye ADP SDK is a developer toolkit that enables enterprises to seamlessly integrate ADP’s document understanding, information extraction, and human-in-the-loop capabilities into existing business systems and AI agent applications.

ADP SDK provides backend libraries for Python, Java, and Node.js, along with ready-to-use frontend components. It covers core capabilities including file upload, document parsing, information extraction, document classification, application management, and human-in-the-loop review. Through intuitive and consistent APIs, developers can invoke extraction applications configured on the ADP platform or define custom extraction fields directly in code to accommodate diverse business requirements.

To support workloads of varying scales, ADP SDK offers both synchronous and asynchronous processing, giving developers the flexibility to design workflows around their business needs. With built-in frontend components for document extraction, parsing, and human review, developers can embed document previews, source highlighting, result visualization, and manual verification directly into existing business systems, allowing users to review and validate documents within familiar interfaces.

From individual document processing API calls to fully integrated intelligent document processing solutions, ADP SDK helps enterprises reduce development effort, simplify system integration, and accelerate the adoption of intelligent document processing across business scenarios.

[Installation](#requirements-and-installation) · [Quick start](#quick-start) · [Method reference](#public-methods) · [Frontend components](#frontend-components)

## Requirements and installation

Requires Python 3.10 or later. The SDK uses the Python standard library.

```sh
python -m pip install laiye-adp-sdk
```

Import the package as `adp_sdk`.

## Configure the API key and region

Get an API key for your account’s region and keep it on the server. [China](https://adp.laiye.com?from=getkey) · [Global](https://adp-global.laiye.com?from=getkey)

In the current PowerShell session, run the following command.

```powershell
$env:ADP_API_KEY = "your API key"
```

In a macOS or Linux shell, run the following command.

```sh
export ADP_API_KEY="your API key"
```

```python
from adp_sdk import ADPClient

adp = ADPClient(region="cn")  # Use "global" for a Global API key.
```

| Parameter | Default and behavior |
| --- | --- |
| `api_key` | Reads `ADP_API_KEY` from the process environment when omitted. An explicit argument takes precedence. A missing key raises `ValueError` before a request is sent. |
| `region` | Defaults to `cn`. Choose `cn` or `global` to match the key. Set the region explicitly for global accounts. |
| `tenant` | `laiye` |
| `base_url` | Uses the service host for the selected region. To override it, provide an HTTP(S) origin such as `http://127.0.0.1:8000` without an API path. |
| `language` | Defaults to `zh-CN` in China and `en-US` in the global region. |
| `timeout` | Timeout in seconds for a single HTTP request. Defaults to `120`. |
| `ssl_context`, `opener` | Optional TLS context and HTTP client overrides. |

## Quick start

### Parse a document

```python
from adp_sdk import ADPClient, RECOGNIZE_APP

adp = ADPClient(region="cn")
result = adp.documents.parse(
    app_id=RECOGNIZE_APP,
    file_url="https://files.example.com/report.pdf",  # Replace this with a URL the service can download.
    model_params={
        "recognize_config": {"recognize_mode": "standard", "enable_highlight": 1},
        "save_convert_result": True,
    },
)
print(result)
```

Set `save_convert_result=True` to retain the page previews from the same parsing run. The viewer can use these to locate a source on a PDF page. Accuracy also depends on the parsing mode and the position data returned by the service.

### Extract fields with a high-speed app

```python
result = adp.documents.extract(
    app_id="YOUR_HIGH_SPEED_APP_ID",  # Use a high-speed preset or custom app ID available in your region.
    file_url="https://files.example.com/invoice.pdf",
    enable_highlight=True,
)
print(result)
```

This call runs the selected app directly, without a separate parse request. For the high-speed overseas invoice preset, use `ootb_r3s6t9u2v5w8x1y4z7a0b3c6d9e2` where available. Check the app catalog for your region for other IDs.

### Extract a one-off list of fields

```python
result = adp.documents.extract_direct(
    file={"url": "https://files.example.com/contract.pdf"},
    fields=[
        {"name": "Contract number", "prompt": "Preserve the original number and any leading zeros"},
        {"name": "Contract amount"},
    ],
)
print(result)
```

`extract_direct` calls the synchronous `direct-fast` endpoint. Supply one file and your field definitions per call. No app or `app_id` is required. The OpenAPI specification defines field and file limits. The caller chooses the fields.

Pass a URL directly. For a local file, encode its contents in your application before submitting it, as shown below.

```python
import base64
from pathlib import Path

content = Path("contract.pdf").read_bytes()
result = adp.documents.extract_direct(
    file={"base64": base64.b64encode(content).decode("ascii")},
    fields=[{"name": "Contract number"}],
)
```

### Submit an asynchronous task and check its status

```python
submitted = adp.documents.submit_extract(
    app_id="YOUR_HIGH_SPEED_APP_ID",
    file_url="https://files.example.com/invoice.pdf",
    enable_highlight=True,
)
task_id = submitted["data"]["task_id"]

# Save task_id and query the same task later to avoid submitting it twice.
queried = adp.documents.query_extract(task_id)
print(queried)
```

`submit_*` and `query_*` call server-side asynchronous task endpoints. The Python methods themselves block until each HTTP request returns. Your application manages polling, resubmission, and batch concurrency. Keep polling within your concurrency budget and follow the API’s retry guidance for rate limits and transient failures.

### Upload a file

```python
uploaded = adp.files.upload("invoice.pdf")
file_id = uploaded["data"]["id"]
download_url = uploaded["data"].get("download_url")
```

Pass a local path and, optionally, an `application_id` and a `sharing_scope` of `user` or `application`. Use the returned `download_url` with endpoints that accept file URLs. Parsing and extraction also accept a file URL or Base64 directly. [File upload API](https://adp-doc.laiye.com/api-reference/adp-api/workflow-files/upload-doc-flow-file)

### Retrieve and submit a human review

Use `data.metadata.collaboration_task_id` from the asynchronous extraction response as `review_id`. When the task state is `2`, submit the confirmed or corrected fields. A successful submission completes the review. Query the task again for `data.output_result`. [Human review API](https://adp-doc.laiye.com/api-reference/collaboration)

```python
task = adp.collaboration.get_task(review_id)
if task["data"]["task_state"] == 2:
    adp.collaboration.submit_result(
        file_task_id=review_id,
        collaboration_result=[{
            "field_name": "invoice_number",
            "field_type": "string",
            "field_values": ["INV-002"],
        }],
    )
```

### Manage apps and use other SDK operations

```python
apps = adp.applications.list(ai_function=1425, app_type=1, limit=20)
config = adp.applications.config("YOUR_APP_ID")

payment = adp.account.payment()
events = adp.webhooks.events()
```

## Public methods

Use OpenAPI field names for `**payload` and `**query`. OpenAPI calls return the JSON response as a `dict`.

| Group | Methods | Purpose |
| --- | --- | --- |
| `documents` | `parse(**payload)`、`submit_parse(**payload)`、`query_parse(task_id)` | Parse synchronously, submit a parse task, or query its status |
| `documents` | `extract(**payload)`、`submit_extract(**payload)`、`query_extract(task_id)` | Extract with an app synchronously, submit an extraction task, or query its status |
| `documents` | `extract_direct(**payload)` | Run synchronous high-speed extraction with a one-off field list |
| `documents` | `convert(**payload)`、`submit_convert(**payload)`、`query_convert(task_id)` | Convert documents to images and query asynchronous conversion tasks |
| `documents` | `classify(**payload)`、`submit_classify(**payload)`、`query_classify(task_id)` | Classify documents and query asynchronous classification tasks |
| `documents` | `extract_routed(**payload)`、`submit_routed(**payload)`、`query_routed(task_id)` | Run routed extraction and query asynchronous tasks |
| `documents` | `verify_invoice(**payload)` | Verify mainland China invoices |
| `applications` | `list(**query)`、`templates(**query)` | List apps and extraction templates |
| `applications` | `create(**payload)`、`update(app_id, **payload)`、`config(app_id, **payload)`、`delete(app_id)` | Create and update apps, retrieve their configuration, or delete them |
| `applications` | `delete_version(app_id, config_version)`、`publish_version(app_id, config_version=None)` | Delete or publish an app version |
| `applications` | `recommend_fields(**payload)` | Recommend field configurations from sample files |
| `webhooks` | `events(**query)`、`list(**query)`、`create(**payload)`、`update(**payload)`、`delete(**payload)`、`logs(**payload)` | List event types and manage subscriptions and delivery logs |
| `account` | `payment()` | Retrieve account credit information |
| `files` | `upload(path, *, application_id=None, sharing_scope=None)` | Upload a local file and return its ID and download URL |
| `collaboration` | `get_task(task_id)`、`submit_result(**payload)` | Retrieve a review task and submit confirmed or corrected fields to complete it |
| Client | `invoke(operation, *, body=None, query=None, task_id=None)` | Call an OpenAPI `operationId` included in this package’s operation catalog |
| Client | `download_preview(url, *, max_bytes=25 * 1024 * 1024)` | Fetch a protected PNG or JPEG preview returned by the configured ADP service as bytes on the server |

`invoke` accepts only operation IDs in the SDK catalog. For parameters and response fields, see the [OpenAPI specification](https://adp-doc.laiye.com/api-reference/adp-api.yaml).

To upload with `invoke`, call `adp.invoke("uploadDocFlowFile", body={"chunk": "invoice.pdf"})`. The `chunk` value is a local file path.

## Responses, usage, and errors

Read document usage from the API response.

```python
data = result.get("data")
if not isinstance(data, dict):
    raise RuntimeError("The API returned no usable result")

usage = data.get("usage")
if usage is not None:
    print(usage.get("num_pages"))
    print(usage.get("credits_consumed"))
    print(usage.get("billing_breakdown"))
```

Usage fields are optional. A missing value means the service did not report it. The final charge appears on the bill.

```python
from adp_sdk import ADPError

try:
    result = adp.documents.query_extract("YOUR_TASK_ID")
except ADPError as error:
    print(error.status)    # HTTP status, or None if the connection failed before a response arrived
    print(error.code)      # ADP business error code, which may be None
    # error.response contains the original error response.
```

HTTP errors and unsuccessful business codes raise `ADPError`. For asynchronous tasks, use the original task ID to query the status. The caller controls retries.

## Frontend components

The browser sends viewer requests to your application’s `/adp-sdk` endpoint using its login session. On the server, `ViewerHandler` resolves a stored result or queries the original ADP task.

### 1. Create the client and viewer adapter

Create and reuse these objects when your service starts. A shared `ViewerStore` keeps references available across requests.

```python
from adp_sdk import ADPClient, Preview, ViewerHandler, ViewerStore

adp = ADPClient(region="cn")
store = ViewerStore(max_entries=12, ttl=1800)
viewer_handler = ViewerHandler(store, endpoint="/adp-sdk", client=adp)
```

To use the same endpoint for human review, pass an `authorize_review(owner, task_id, action)` callback at construction time. Check the authenticated principal’s permission to read or submit that task in your application. Review operations require this callback. The API key stays on the server.

```python
viewer_handler = ViewerHandler(
    store, endpoint="/adp-sdk", client=adp,
    authorize_review=lambda owner, task_id, action: task_access.may_review(owner, task_id, action),
)
```

`task_access` represents your application’s authorization service. The callback receives `review.get` or `review.submit` as its `action`. Review file requests also require `review.get` access.

### 2. Return a viewer reference after processing

Use the same source file for the preview and the processing result. Derive `owner` from the identity authenticated by your application. The host application supplies the following arguments.

```python
import base64


def process_for_viewer(owner: str, file_name: str, mime: str, content: bytes, app_id: str):
    result = adp.documents.extract(
        app_id=app_id,
        file_name=file_name,
        file_base64=base64.b64encode(content).decode("ascii"),
        enable_highlight=True,
    )
    data = result.get("data")
    if not isinstance(data, dict) or data.get("status") not in (4, "4", "success", "succeeded"):
        raise RuntimeError("Extraction did not complete successfully")
    preview = Preview(name=file_name, mime=mime, content=content)
    ref = store.register(owner=owner, kind="extract", preview=preview, response=result)
    return {"ref": ref, "result": result}
```

The example above uses a PDF. For a single-page image, also pass the actual `width` and `height` to `Preview` in the coordinate system of the returned positions. The viewer uses them for precise highlighting. Supported `kind` values are `parse` and `extract`.

For an asynchronous operation, register the original task and use the same reference to check it later.

```python
ref = store.register_task(
    owner=owner, kind="extract", preview=preview, task_id=task_id,
)
```

Registering a reference preserves the original extraction task. When resolving that reference, `ViewerHandler` queries the task using the `client=adp` passed to its constructor.

### 3. Mount the endpoint in your web service

Implement these routes using your Python web framework. For POST requests, decode the JSON and call `handle`. For GET requests, send `Preview.content` as binary data.

| Application route | SDK call and response |
| --- | --- |
| `POST /adp-sdk` | Call `viewer_handler.handle(body, owner=current_user_id)` and return JSON |
| `GET /adp-sdk?asset=<id>` | Call `viewer_handler.asset(id, owner=current_user_id)` and return the original file bytes with `Content-Type` set to `preview.mime` |
| `GET /adp-sdk?asset=<id>&page=N` | Call `viewer_handler.asset(id, owner=current_user_id, page=N)` and return the page image bytes |
| `GET /adp-sdk?review=<task_id>&source=document` | Call `viewer_handler.review_asset(task_id, owner=current_user_id, source="document")` and return the Markdown source or Excel preview manifest |
| `GET /adp-sdk?review=<task_id>&source=image&image=<image_id>` | Call `viewer_handler.review_asset(task_id, owner=current_user_id, source="image", image_id=image_id)` and return the image from this task’s spreadsheet |

The same `POST /adp-sdk` endpoint also handles review actions. Set `ref.id` to the collaboration task ID. For a submission, it must match `file_task_id` in the body.

```json
{"version":1,"action":"review.get","ref":{"kind":"collaboration","id":"your-task-id"}}
```

```json
{"version":1,"action":"review.submit","ref":{"kind":"collaboration","id":"your-task-id"},"result":{"file_task_id":"your-task-id","collaboration_result":[{"field_name":"invoice_number","field_type":"string","field_values":["INV-001"]}]}}
```

A read returns `{task, viewer}`. Before a submission, the SDK rechecks the task state and fields, then calls the submit API once per request. One handler instance rejects concurrent submissions for the same task. Coordinate submissions across processes or service instances in your application. Query `review.get` after submitting. If the outcome is uncertain, query before submitting again. PDF and image previews use the `asset` route.

Derive `current_user_id` from the host’s authenticated session and use the same identity when registering a result. Enforce file response size limits, set private caching headers, and map errors to appropriate HTTP responses. The following mappings are suggested.

| Exception | Suggested HTTP response |
| --- | --- |
| `ValueError` | `400` for an invalid viewer request |
| `LookupError` | `404` if the result is missing, expired, or inaccessible to the current user |
| `ViewerPending` | `409` while the original asynchronous task is pending |
| `ADPError` | Use the upstream HTTP status and business error code to return a failure response |

Use this body for a viewer POST request.

```json
{
  "version": 1,
  "action": "viewer.result",
  "ref": {"kind": "extract", "id": "viewer-reference-id-from-your-application"}
}
```

Supported `action` values are `task.status`, `viewer.result`, and `viewer.preview`. The status response has `state: pending | done | error`. A preview response describes the same-origin source file. For asynchronous tasks, poll `task.status` in the application and call `load(ref)` once the state is `done`. The component leaves polling to the application.

### 4. Import the components in your frontend

Install the library in your frontend project using a bundler such as Vite.

```sh
npm install @laiye-adp/web-components
```

On the document viewer page, import `document-viewer` and pass the result reference from your backend to `load(ref)`.

```html
<adp-document-viewer id="viewer" endpoint="/adp-sdk"></adp-document-viewer>
<script type="module">
  import "@laiye-adp/web-components/document-viewer";

  const ref = { kind: "extract", id: "YOUR_VIEWER_REFERENCE_ID" };
  await document.getElementById("viewer").load(ref);
</script>
```

On the review page, import `collaboration-review` and pass the collaboration task ID to `load(taskId)`.

```html
<adp-collaboration-review id="review" endpoint="/adp-sdk" transport="sdk"></adp-collaboration-review>
<script type="module">
  import "@laiye-adp/web-components/collaboration-review";

  await document.getElementById("review").load("YOUR_COLLABORATION_TASK_ID");
</script>
```

For navigation, zoom, toolbars, and events, see the [component documentation](https://www.npmjs.com/package/@laiye-adp/web-components).

### PDF previews and source locations

- When a parse result contains `convert_result.images`, the handler uses the page images and dimensions from that run to produce protected, same-origin preview URLs. Forward the `page` parameter through your GET route.
- When high-speed PDF extraction returns field coordinates in pixels without page images, the first `viewer.result` call passes the registered PDF bytes to `documents.convert` at the default scale and uses the resulting previews for positioning. This requires no further parsing or extraction. Concurrent requests share one conversion attempt per reference. If conversion fails, field text stays available. Register the result again to make a new attempt.
- This fallback assumes the default page conversion scale. If your application changes the scale or page orientation, supply previews that match the processing coordinates. Draw highlights only when you can establish the coordinate mapping.
- The server uses its existing credentials to fetch page images and caches them for the lifetime of the reference. When source content or positions are missing, the component shows the available content or provides page-level navigation.

### Storage and deployment

`ViewerStore` keeps up to 12 references in one process by default, with a lifetime of 1,800 seconds. References disappear on restart and are removed on expiry or when capacity is reached. For long-term or multi-instance use, persist the original tasks, results, and document ownership so that every instance can resolve a reference. If you change the mount path, update both `ViewerHandler(endpoint=...)` and the component’s `endpoint`.

## Viewer example and tests

To run the HTML viewer demo, install this SDK and run the following commands from the root of the [frontend component repository](https://github.com/laiye-ai/adp-web-components).

```powershell
npm ci
python examples/python-html/server.py --region cn --port 18767
```

Open `http://127.0.0.1:18767/`. The demo keeps results in memory and uses the configured ADP account to process documents.

Run the offline tests from the SDK repository root. To include the demo integration tests, check out the component repository at `../adp-web-components/`.

```sh
python -m unittest discover -s tests -v
```

## License

This SDK is distributed under the [Laiye Commercial License Agreement](LICENSE).
