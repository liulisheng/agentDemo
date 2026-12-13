# Design

## Context

参见 [proposal.md](proposal.md) 与两份 Spec Delta。当前 `ConversationWorkbench` 在右侧分别渲染工作区文件清单和 Conversation Artifact 清单；一个已收集的工作区文件会同时出现在两个列表。Artifact 预览内容也内嵌在右侧栏，`pre` 最大高度仅 180px。

现有 API 已返回工作区 `file_id`、`relative_path`、最新 `artifact_id` 和文件状态，也已提供按 Conversation 分页的 Artifact 列表及受授权的 READY preview/download。工作区文件的 `artifact_id` 是当前工作区文件和其最新 Artifact 之间唯一无歧义的关联；历史 Artifact 没有持久化 relative_path/file_id 关联。

## Goals / Non-Goals

**Goals:**

- 当前工作区文件与其 `artifact_id` 指向的最新 Artifact 在统一会话文件区显示为一个主条目。
- 历史/不再关联活动工作区文件的 Artifact 收入默认折叠的只读交付版本区；不按 basename 猜测文件关系。
- 将 READY Artifact 的正文放入大尺寸、独立滚动的预览窗口；保持标题、关闭和下载动作可达。
- 维持现有租户参与者授权、Viewer 只读、扫描状态、API 重试和窄屏交互。

**Non-Goals:**

- 不改写 Artifact/Workspace 数据关系，不新增 schema/API，不删除或合并 Artifact 对象。
- 不提供浏览器直接编辑工作区文件，不改变员工创建/编辑/删除权限。
- 不预览 SCANNING、FAILED、REJECTED 或 EXPIRED 的 Artifact。

## Decisions

### 1. 用明确的 Artifact ID 合并当前文件行

前端建立临时展示模型，不持久化：

| 输入 | 统一展示方式 | 操作 |
|---|---|---|
| ACTIVE WorkspaceFile，且 `artifact_id` 匹配 Artifact | 一个主文件行，显示“工作区”状态、大小/来源，以及匹配 Artifact 状态 | READY 时显示预览/下载；SCANNING 时显示扫描中；缺少 Artifact 时显示等待收集 |
| TOMBSTONED WorkspaceFile | 一个已删除工作区行 | 满足现有恢复策略时显示“请员工恢复” |
| Artifact 未被任一 WorkspaceFile 的 `artifact_id` 引用 | 只读“历史交付版本”区域的独立版本行 | READY 时预览/下载；其他状态显示状态，不显示可用操作 |

按 Artifact ID 去重，绝不只按 basename 把不同目录文件合并。Artifact 关系以后若要显示完整的文件版本树，需要新增持久 source path/file id 关联；本期不作此扩展。

```mermaid
flowchart TD
  W[Conversation WorkspaceFile items] --> M[前端临时视图模型]
  A[Conversation Artifact pages] --> M
  M -->|artifact_id 精确匹配| C[一个工作区主文件行]
  M -->|未被工作区行引用| H[折叠的历史交付版本]
  C -->|READY| P[大尺寸只读预览]
  H -->|READY| P
  P --> D[现有授权 preview/download API]
```

### 2. 使用当前应用 Modal 预览，不把正文留在右侧

点击 READY 文件的“预览”后打开 Ant Design Modal，与现有 Deployment 配置 Modal 保持键盘、焦点和遮罩行为一致。桌面宽度上限约 960px、最大高度 85vh；窄屏宽度为视口减 24px、高度为视口减 24px。标题栏显示文件名及下载/关闭按钮，正文采用 `pre-wrap`，行内超长内容可折行，正文区域独立 `overflow:auto`。Modal 关闭或 Escape 后焦点回到触发预览的按钮。

预览采用 `artifactPreviewQuery` 现有 query key 和受控 API，不读取 Workspace 文件系统。SCANNING 不出现预览按钮；请求失败显示可重试错误；内容加载时显示 loading；READY 正文内容仅存在于 Modal 生命周期和内存 Query Cache。

### 3. 列表优先级和状态语义

统一区置于右侧快照之前，标题为“会话文件”；主列表项保持适度上限并可独立滚动。历史交付版本默认折叠，标题显示版本数；展开后继续使用 Artifact 自身的 filename、source Run、扫描状态和 READY 操作。空、加载、列表失败、扫描中、失败、只读、已删除状态沿用现有中文文案和状态色。

| 状态/来源 | 统一列表行为 |
|---|---|
| Workspace `ACTIVE` + 当前 Artifact `READY` | 主行显示工作区副本与“READY”，可预览/下载 |
| Workspace `ACTIVE` + Artifact `SCANNING` | 主行显示扫描中，不出现预览/下载 |
| Workspace `ACTIVE` + 无 Artifact | 主行显示等待收集，不出现预览/下载 |
| Workspace `TOMBSTONED` | 主行显示可恢复删除；恢复继续通过员工对话请求 |
| 未关联 WorkspaceFile 的 Artifact | 放入折叠历史区；仍按 Artifact visibility 和 READY 状态授权 |
| Preview query loading/error | Modal 显示加载/错误与重试；关闭仍可用 |

### 4. 数据、API 和权限边界

此 Change 没有新的持久数据模型，也不修改 SQL migration。视图模型字段全部来自现有读取 API：`GET /conversations/{id}/workspace/files?include_deleted=true` 和分页 `GET /conversations/{id}/artifacts`。READY 正文复用 `GET /artifacts/{id}/preview`，下载复用 `GET /artifacts/{id}/download`。

Run 状态轮询观测到终态时，前端只失效并重读当前 Conversation 的 workspace、workspace-files 和 artifacts query；加载/失败状态保持各自错误显示。员工答复内的 `[下载：name](href)` 不导航 href，而是抽取显示名，在该 Conversation 授权的 Artifact 列表里查找同名 READY Artifact 后调用同一个 ID 下载回调；找不到 READY 对象时显示不可用状态，绝不请求原 Markdown href。

服务端继续校验 tenant、Conversation participant、Artifact visibility 与 READY/DELIVERED 状态。前端统一分组不是授权机制；不同租户、Viewer 权限和 Artifact 状态仍由现有 API 决定。Viewer 可读取其可见的 READY Artifact，但没有写、恢复、删除或策略修改控件。

```mermaid
sequenceDiagram
  participant U as 用户
  participant UI as 会话文件区
  participant API as 现有 Artifact API
  U->>UI: 打开文件条目预览
  UI->>API: 请求指定 artifact_id preview
  API->>API: 校验租户、参与者、visibility、READY
  alt 已就绪且可见
    API-->>UI: 返回只读正文
    UI-->>U: 在大尺寸 Modal 的独立正文区展示
  else 未就绪/越权/读取错误
    API-->>UI: 稳定状态或错误
    UI-->>U: 显示状态/错误及重试入口
  end
```

### 5. 错误、重试、可观测性与迁移

- Workspace/Artifact 列表 API 失败时保留主对话工作区并显示错误/重试，不把错误伪装为空列表。
- Preview API 超时或失败时 Modal 显示“Artifact 预览失败，请重试”，重试仍使用同一 artifact_id；不更改 Artifact 状态或创建副本。
- SCANNING/FAILED/REJECTED/EXPIRED 项不可触发下载；Viewer 和跨租户行为继续由服务端判定。
- 复用当前 API Trace/访问审计；前端预览不记录正文到日志、不把 object_ref 写入 DOM。
- 无数据库/API migration。部署回滚只需回滚 Web 镜像到上一版本；后端及 Artifact 数据保持兼容。功能被回滚时 READY Artifact 继续通过原授权接口读取。

## Risks / Trade-offs

- [历史 Artifact 缺少稳定 workspace file id] → 只合并精确的最新 `artifact_id` 关联；不猜测路径，未关联 Artifact 放入折叠历史区。未来要完整历史归并时另行设计持久来源路径/ID。
- [大文件正文会占浏览器内存] → 仅由现有 READY 文本预览 API 读取；正文限于 Modal 生命周期，关闭后清除选择并保留 query 的既有重试/缓存策略。
- [超长单行可撑宽 Modal] → `pre-wrap`、`overflow-wrap:anywhere` 并限制 Modal 宽度。

## Migration Plan

1. 更新独立 HTML 原型和 React 工作台，保留现有 API/权限合同。
2. 定向组件测试和前端生产构建通过后发布 Web 镜像。
3. 回滚时重新部署前一 Web 镜像；无数据回滚，无 Artifact 删除。

## Prototype Mapping

原型路径：`docs/原型/员工对话文件工作区.html`。

| 原型区域/状态 | 实现映射 | 验收 |
|---|---|---|
| 会话文件主列表 | `ConversationWorkbench` 统一视图模型 | 文件和精确关联的当前 Artifact 不重复；工作区、大小、来源与状态可读 |
| 历史交付版本折叠区 | 未关联 WorkspaceFile 的 Conversation Artifact | 默认折叠；展开显示独立版本，READY 才可预览/下载 |
| READY Artifact 预览 | 工作台 Ant Design Modal + 受控 preview API | 文件标题/关闭按钮可见，长正文独立滚动，Esc 可关闭 |
| SCANNING/FAILED/空/加载/错误/只读 | React Query 状态及 role gating | 状态文案与 spec 一致；未就绪版本无预览/下载操作 |
| 1440px/窄屏 | 现有工作台 grid 和断点 | 不横向溢出，列表/Modal 可滚动、键盘可操作 |

## Verified / Unverified

- 已读现有 `docs/原型/员工对话文件工作区.html`、`ConversationWorkbench.tsx`、`ConversationWorkbenchPage.tsx`、API clients、相关 CSS 和组件测试。已确认重复来源为 WorkspaceFile `artifact_id` 与同 ID Artifact 同时独立渲染；预览内容当前限制在侧栏 180px。
- 已实现的 GET workspace/files、Conversation Artifact 分页、READY preview/download、participant/visibility 授权均保持不变；不存在 schema/API 改动。
- 尚需在实施阶段验证多条 Artifact 历史/相同 basename、Modal 长文/键盘焦点、Viewer、错误重试和 1440px/窄屏布局。
- 尚未验证页面内多 MB 超长文本的浏览器内存上限；预览性能阈值应按现有 API 限制观察，不扩大本 Change 的存储能力。

## Validation Commands

```bash
(cd frontend && npm test -- --run src/features/platform/ConversationWorkbenchPage.test.tsx src/features/platform/ConversationWorkbench.test.tsx --reporter=dot)
(cd frontend && npm run build)
python - <<'PY'
from html.parser import HTMLParser
from pathlib import Path
HTMLParser().feed(Path('docs/原型/员工对话文件工作区.html').read_text(encoding='utf-8'))
print('HTML parser: OK')
PY
# 抽取原型内联脚本到临时文件后运行 node --check；发布前执行 git diff --check
git diff --check
openspec validate conversation-file-preview-and-artifact-unification --strict
```
