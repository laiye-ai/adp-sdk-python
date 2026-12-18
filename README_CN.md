# ADP Python SDK

[English](README.md) · **简体中文**

## 什么是 ADP SDK？
来也 ADP SDK（Software Development Kit）是来也科技面向开发者提供的智能文档处理开发工具包，帮助企业将 ADP 的文档理解、信息抽取与人机协同能力快速集成到现有业务系统和智能体应用中。

ADP SDK 提供 Python、Java、Node.js 等多语言后端开发工具包，以及开箱即用的前端组件，覆盖文件上传、文档解析、信息抽取、文档分类、应用管理与人机协同等核心能力。通过简洁统一的接口，开发者可以直接调用 ADP 平台上已配置的抽取应用，也可以在代码中自定义抽取字段，灵活满足不同业务场景的文档处理需求。

面对不同规模的文档处理任务，ADP SDK 支持同步调用与异步任务处理，方便企业根据业务需求灵活安排处理流程。配合抽取与解析组件、人机协同组件，开发者可以将文档预览、原文定位、结果展示与人工复核等交互能力直接嵌入现有业务系统，让业务人员在熟悉的操作界面中完成文档核对与审核。

从单一的文档识别接口调用，到完整的智能文档处理功能集成，ADP SDK 帮助企业减少重复开发，降低系统集成成本，加速智能文档处理能力在各类业务场景中的落地。

[安装](#环境与安装) · [快速开始](#快速开始) · [方法清单](#公开方法清单) · [前端组件接入](#前端组件接入)

## 环境与安装

需要 Python 3.10 或以上版本，运行时仅使用标准库。

```sh
python -m pip install laiye-adp-sdk
```

安装后使用 `adp_sdk` 导入。

## 配置 API Key 与区域

从对应区域获取 API Key：[中国区](https://adp.laiye.com?from=getkey)、[全球区](https://adp-global.laiye.com?from=getkey)。API Key 仅保存在服务端。

PowerShell 当前终端：

```powershell
$env:ADP_API_KEY = "你的 API Key"
```

macOS / Linux 当前终端：

```sh
export ADP_API_KEY="你的 API Key"
```

```python
from adp_sdk import ADPClient

adp = ADPClient(region="cn")  # 全球区 Key 使用 "global"。
```

| 参数 | 默认值与行为 |
| --- | --- |
| `api_key` | 省略时读取进程环境变量 `ADP_API_KEY`；显式参数优先。缺少 Key 时在请求前抛出 `ValueError` |
| `region` | `cn`；可选 `cn`、`global`，需要与 Key 所属区域一致，不自动探测区域 |
| `tenant` | `laiye` |
| `base_url` | 按区域选择服务域名；可显式指定 HTTP(S) origin，例如 `http://127.0.0.1:8000`，不包含 API 路径 |
| `language` | 中国区默认 `zh-CN`，全球区默认 `en-US` |
| `timeout` | 单次 HTTP 请求超时秒数，默认 `120` |
| `ssl_context`、`opener` | 可选，自定义 TLS 上下文和 HTTP 客户端。 |

## 快速开始

### 文档解析

```python
from adp_sdk import ADPClient, RECOGNIZE_APP

adp = ADPClient(region="cn")
result = adp.documents.parse(
    app_id=RECOGNIZE_APP,
    file_url="https://files.example.com/report.pdf",  # 换为服务可下载的真实地址
    model_params={
        "recognize_config": {"recognize_mode": "standard", "enable_highlight": 1},
        "save_convert_result": True,
    },
)
print(result)
```

`save_convert_result=True` 用于保留同一次解析的分页预览，便于 PDF 来源定位。定位能力同时取决于所选解析模式和服务返回的位置数据。

### 按高速应用抽取

```python
result = adp.documents.extract(
    app_id="YOUR_HIGH_SPEED_APP_ID",  # 使用当前区域可用的高速预制或自定义应用 ID
    file_url="https://files.example.com/invoice.pdf",
    enable_highlight=True,
)
print(result)
```

此调用直接运行所选应用。它不会先调用文档解析接口。海外发票高速版的预制 ID 可使用 `ootb_r3s6t9u2v5w8x1y4z7a0b3c6d9e2`，其他应用以当前区域的公开应用清单为准。

### 本次指定字段，直接高速抽取

```python
result = adp.documents.extract_direct(
    file={"url": "https://files.example.com/contract.pdf"},
    fields=[
        {"name": "合同编号", "prompt": "保留原始编号及前导零"},
        {"name": "合同金额"},
    ],
)
print(result)
```

`extract_direct` 对应同步 `direct-fast` 接口，不需要创建应用或传入 `app_id`。每次提交一份文件，字段要求与文件限制以 OpenAPI 为准。SDK 不会自动推荐字段。

已有 URL 时直接使用 URL；本地文件由业务代码编码后传入，SDK 不会把磁盘路径当作文件内容：

```python
import base64
from pathlib import Path

content = Path("contract.pdf").read_bytes()
result = adp.documents.extract_direct(
    file={"base64": base64.b64encode(content).decode("ascii")},
    fields=[{"name": "合同编号"}],
)
```

### 异步提交与续查

```python
submitted = adp.documents.submit_extract(
    app_id="YOUR_HIGH_SPEED_APP_ID",
    file_url="https://files.example.com/invoice.pdf",
    enable_highlight=True,
)
task_id = submitted["data"]["task_id"]

# 保存 task_id，稍后继续查询同一任务，不要重复提交。
queried = adp.documents.query_extract(task_id)
print(queried)
```

`submit_*` 和 `query_*` 是服务端异步任务接口，Python 方法本身仍为同步阻塞调用。SDK 不自动轮询、不重新提交任务，也不提供批量并发调度。业务系统按自身并发预算轮询，收到限流或临时失败时遵循接口返回的重试提示。

### 上传文件

```python
uploaded = adp.files.upload("invoice.pdf")
file_id = uploaded["data"]["id"]
download_url = uploaded["data"].get("download_url")
```

上传接收本地文件路径，可选传入 `application_id` 和 `sharing_scope`（`user` 或 `application`）。返回的 `download_url` 可用于接收文件 URL 的处理接口。解析、抽取等接口也可直接接收文件 URL 或 Base64。参见[文件上传 OpenAPI](https://adp-doc.laiye.com/api-reference/adp-api/workflow-files/upload-doc-flow-file)。

### 查询和提交人机协同审核

`review_id` 为异步抽取响应的 `data.metadata.collaboration_task_id`。任务状态为 `2` 时，提交本次确认或修正的字段。提交成功会完成审核，之后可重新查询任务并读取 `data.output_result`。[人机协同 OpenAPI](https://adp-doc.laiye.com/api-reference/collaboration)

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

### 应用管理与其他业务能力

```python
apps = adp.applications.list(ai_function=1425, app_type=1, limit=20)
config = adp.applications.config("YOUR_APP_ID")

payment = adp.account.payment()
events = adp.webhooks.events()
```

## 公开方法清单

`**payload` 和 `**query` 使用 OpenAPI 字段名。OpenAPI 调用以 `dict` 返回 JSON 响应。

| 分组 | 方法 | 用途 |
| --- | --- | --- |
| `documents` | `parse(**payload)`、`submit_parse(**payload)`、`query_parse(task_id)` | 同步解析、提交解析、查询解析 |
| `documents` | `extract(**payload)`、`submit_extract(**payload)`、`query_extract(task_id)` | 同步应用抽取、提交抽取、查询抽取 |
| `documents` | `extract_direct(**payload)` | 本次指定字段的同步高速抽取 |
| `documents` | `convert(**payload)`、`submit_convert(**payload)`、`query_convert(task_id)` | 文档转图片及异步查询 |
| `documents` | `classify(**payload)`、`submit_classify(**payload)`、`query_classify(task_id)` | 文档分类及异步查询 |
| `documents` | `extract_routed(**payload)`、`submit_routed(**payload)`、`query_routed(task_id)` | 路由抽取及异步查询 |
| `documents` | `verify_invoice(**payload)` | 国内发票验真 |
| `applications` | `list(**query)`、`templates(**query)` | 应用列表、抽取模板列表 |
| `applications` | `create(**payload)`、`update(app_id, **payload)`、`config(app_id, **payload)`、`delete(app_id)` | 应用创建、更新、配置查询和删除 |
| `applications` | `delete_version(app_id, config_version)`、`publish_version(app_id, config_version=None)` | 应用版本删除、发布 |
| `applications` | `recommend_fields(**payload)` | 根据样例文件推荐字段配置 |
| `webhooks` | `events(**query)`、`list(**query)`、`create(**payload)`、`update(**payload)`、`delete(**payload)`、`logs(**payload)` | 事件类型、订阅管理和日志 |
| `account` | `payment()` | 账号积分信息 |
| `files` | `upload(path, *, application_id=None, sharing_scope=None)` | 上传本地文件，返回文件 ID 和下载地址 |
| `collaboration` | `get_task(task_id)`、`submit_result(**payload)` | 查询协同任务，提交确认或修正并完成审核 |
| 客户端 | `invoke(operation, *, body=None, query=None, task_id=None)` | 通过本包操作清单中的 OpenAPI `operationId` 调用接口 |
| 客户端 | `download_preview(url, *, max_bytes=25 * 1024 * 1024)` | 服务端读取当前 ADP 服务返回的受保护 PNG/JPEG 预览，返回字节 |

参数和响应字段参考[公开 OpenAPI](https://adp-doc.laiye.com/api-reference/adp-api.yaml)。`invoke` 只支持本包操作清单中的接口；它不是任意 URL 请求器。

通过 `invoke` 上传时，使用 `adp.invoke("uploadDocFlowFile", body={"chunk": "invoice.pdf"})`。`chunk` 为本地文件路径。

## 原始响应、用量与错误

从文档处理响应中读取用量。

```python
data = result.get("data")
if not isinstance(data, dict):
    raise RuntimeError("接口没有返回可用的业务结果")

usage = data.get("usage")
if usage is not None:
    print(usage.get("num_pages"))
    print(usage.get("credits_consumed"))
    print(usage.get("billing_breakdown"))
```

用量字段可能缺失，表示服务未返回该项。最终扣费以账单为准。

```python
from adp_sdk import ADPError

try:
    result = adp.documents.query_extract("YOUR_TASK_ID")
except ADPError as error:
    print(error.status)    # 有 HTTP 响应时的状态；连接失败时可能为 None
    print(error.code)      # ADP 业务错误码，可能为 None
    # error.response 保存原始错误响应，请按业务需要处理。
```

HTTP 错误或业务失败会抛出 `ADPError`。异步任务应使用原任务 ID 查询状态，由调用方控制重试。

## 前端组件接入

浏览器使用业务系统的登录会话访问同源 `/adp-sdk`。服务端的 `ViewerHandler` 读取已保存的结果或查询原 ADP 任务。

### 1. 创建客户端和查看适配器

在业务服务启动时创建并复用，不要每次请求重新创建 `ViewerStore`：

```python
from adp_sdk import ADPClient, Preview, ViewerHandler, ViewerStore

adp = ADPClient(region="cn")
store = ViewerStore(max_entries=12, ttl=1800)
viewer_handler = ViewerHandler(store, endpoint="/adp-sdk", client=adp)
```

如需让同一个入口处理人机协同审核，创建时传入 `authorize_review(owner, task_id, action)` 回调；回调应根据业务系统已有的访问权限判断当前主体能否读取或提交该任务。未配置回调时，审核操作不会放行。无需向浏览器传递 API Key。

```python
viewer_handler = ViewerHandler(
    store, endpoint="/adp-sdk", client=adp,
    authorize_review=lambda owner, task_id, action: task_access.may_review(owner, task_id, action),
)
```

`task_access` 是业务系统自己的权限服务。回调中的 `action` 为 `review.get` 或 `review.submit`；读取审核文件时也会按 `review.get` 检查。

### 2. 业务处理完成后返回查看引用

原文预览必须与处理结果来自同一份文件。`owner` 来自业务系统已经验证的用户身份；以下参数由宿主业务代码传入。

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
        raise RuntimeError("抽取未成功完成")
    preview = Preview(name=file_name, mime=mime, content=content)
    ref = store.register(owner=owner, kind="extract", preview=preview, response=result)
    return {"ref": ref, "result": result}
```

上例面向 PDF。单页图片应同时给 `Preview` 提供与位置数据一致的真实 `width`、`height`；组件据此计算精确定位。`kind` 仅支持 `parse`、`extract`。

如果业务使用异步接口，可以注册原任务，稍后通过同一引用续查：

```python
ref = store.register_task(
    owner=owner, kind="extract", preview=preview, task_id=task_id,
)
```

注册引用不会再次提交抽取。`ViewerHandler` 在查询该引用时读取原任务；需要构造时传入 `client=adp`。

### 3. 在宿主服务挂载一个统一接口

框架无关的路由映射如下，宿主可用自己已有的 Python Web 框架实现。POST 先解析 JSON，再调用 `handle`；GET 以二进制返回 `Preview.content`，不要把文件内容 JSON 编码。

| 业务服务路由 | SDK 调用与响应 |
| --- | --- |
| `POST /adp-sdk` | `viewer_handler.handle(body, owner=current_user_id)`，返回 JSON |
| `GET /adp-sdk?asset=<id>` | `viewer_handler.asset(id, owner=current_user_id)`，返回原文件字节，`Content-Type` 使用 `preview.mime` |
| `GET /adp-sdk?asset=<id>&page=N` | `viewer_handler.asset(id, owner=current_user_id, page=N)`，返回该页图片字节 |
| `GET /adp-sdk?review=<task_id>&source=document` | `viewer_handler.review_asset(task_id, owner=current_user_id, source="document")`，返回 Markdown 原文或 Excel 预览清单 |
| `GET /adp-sdk?review=<task_id>&source=image&image=<image_id>` | `viewer_handler.review_asset(task_id, owner=current_user_id, source="image", image_id=image_id)`，返回当前任务表格中的图片 |

同一 `POST /adp-sdk` 也可分发审核动作，`ref.id` 是协同任务 ID，且必须与提交体中的 `file_task_id` 一致：

```json
{"version":1,"action":"review.get","ref":{"kind":"collaboration","id":"your-task-id"}}
```

```json
{"version":1,"action":"review.submit","ref":{"kind":"collaboration","id":"your-task-id"},"result":{"file_task_id":"your-task-id","collaboration_result":[{"field_name":"invoice_number","field_type":"string","field_values":["INV-001"]}]}}
```

读取返回 `{task, viewer}`；提交前 SDK 会重新检查任务状态和字段，且一次请求只调用一次提交接口。同一个处理器实例会排斥对同一任务的并发提交；跨进程或多实例场景仍需业务系统自行协调。客户端提交后应调用 `review.get` 回查；提交结果不确定时应先回查，避免重复提交。PDF 和图片预览继续使用 `asset` 资源路由。

`current_user_id` 必须从宿主登录会话确定，并在业务结果注册时使用同一身份；不能直接相信请求 JSON 中的用户名。宿主还需设置文件响应大小限制、私有缓存策略和合适的异常响应。可按下表映射：

| 异常 | 建议 HTTP 响应 |
| --- | --- |
| `ValueError` | `400`，查看请求不合法 |
| `LookupError` | `404`，结果不存在、已过期或当前用户不可访问 |
| `ViewerPending` | `409`，原异步任务尚未完成 |
| `ADPError` | 结合上游状态和业务错误码处理，作为失败返回；不要包装为成功业务结果 |

统一 POST 请求体为：

```json
{
  "version": 1,
  "action": "viewer.result",
  "ref": {"kind": "extract", "id": "业务接口返回的查看引用ID"}
}
```

`action` 支持 `task.status`、`viewer.result`、`viewer.preview`。`task.status` 返回 `state: pending | done | error`；`viewer.preview` 返回原文件同源预览描述。需要等待异步任务时，业务页面先查询 `task.status`，确认 `done` 后调用组件 `load(ref)`；组件的 `load` 本身不会自动轮询。

### 4. 在前端按需导入组件

在使用打包工具的前端项目中安装组件库，例如使用 Vite 的项目。

```sh
npm install @laiye-adp/web-components
```

文档查看页面导入 `document-viewer`，将业务服务返回的查看引用传给 `load(ref)`。

```html
<adp-document-viewer id="viewer" endpoint="/adp-sdk"></adp-document-viewer>
<script type="module">
  import "@laiye-adp/web-components/document-viewer";

  const ref = { kind: "extract", id: "YOUR_VIEWER_REFERENCE_ID" };
  await document.getElementById("viewer").load(ref);
</script>
```

协同审核页面导入 `collaboration-review`，将协同任务 ID 传给 `load(taskId)`。

```html
<adp-collaboration-review id="review" endpoint="/adp-sdk" transport="sdk"></adp-collaboration-review>
<script type="module">
  import "@laiye-adp/web-components/collaboration-review";

  await document.getElementById("review").load("YOUR_COLLABORATION_TASK_ID");
</script>
```

翻页、缩放、工具栏和事件见[组件文档](https://www.npmjs.com/package/@laiye-adp/web-components)。

### PDF 与定位边界

- 解析结果带有 `convert_result.images` 时，Handler 读取同一次处理的分页图片及实际宽高，输出受保护的同源分页预览 URL。宿主 GET 路由必须透传 `page` 参数。
- 高速 PDF 抽取只返回字段像素坐标而没有分页图片时，首次 `viewer.result` 会用注册的原 PDF 字节、默认转换比例调用 `documents.convert` 补齐预览，再计算定位；不会重新解析或抽取。每个引用只尝试一次，并发请求共用准备结果。转换失败保留字段文字，重新注册结果可再尝试。
- 上述补齐方式适用于默认页面转换比例；业务自行改变处理比例或页面方向时，需要提供与处理位置严格匹配的预览。坐标对应关系不明确时，不应按猜测的尺寸绘制高亮。
- 页面图片经服务端现有凭据读取，并在查看引用有效期内缓存。原文和位置可能缺失，组件只能提供实际可用的内容或页级导航，不能补造来源位置。

### 存储与部署范围

`ViewerStore` 是单进程内存存储，默认最多 12 条引用、有效期 1800 秒。重启会丢失引用，达到容量或过期后会清理；不适合作为多实例业务的长期结果库。生产系统需要把原始任务、结果及文档所有权放在自身持久化存储中，确保访问任意实例时仍能解析引用。挂载路径改变时，同时修改 `ViewerHandler(endpoint=...)` 与组件 `endpoint`。

## 查看组件示例与测试

安装本 SDK 后，在[前端组件仓库](https://github.com/laiye-ai/adp-web-components)的根目录运行以下命令，启动 HTML 查看示例。

```powershell
npm ci
python examples/python-html/server.py --region cn --port 18767
```

打开 `http://127.0.0.1:18767/`。示例将结果保存在内存中，用当前配置的 ADP 账号处理文档。

在本 SDK 仓库根目录运行离线测试。要同时运行示例集成测试，请将组件仓库检出到 `../adp-web-components/`。

```sh
python -m unittest discover -s tests -v
```

## 许可

本 SDK 采用[来也商业许可](LICENSE)。
