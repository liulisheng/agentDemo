# 模型服务错误诊断实施计划

> **面向执行代理：** 按任务顺序以内联方式执行。本计划使用复选框跟踪；不创建子代理。

**目标：** 将模型端 HTTP 过载安全映射到 Run、Trace、Router 聊天和团队状态卡。

**架构：** 对 DeepSeek Harness 自定义 provider patch 使用的固定 HTTP(S) ModelRoute，在 Worker 进程中建立仅回环可访问的透传代理，捕获状态码、格式校验后的 provider code 和 request id。把安全 ProviderFailure 逐层传到 Run.error_category 与 Trace attributes；TeamTurnService 生成固定中文摘要，TeamWorkbench 按编排状态呈现 Router 失败。

**技术栈：** Python 3.13 标准库 http.server/http.client、pytest、React/TypeScript、Vitest、OpenSpec。

**规格：** openspec/changes/provider-error-diagnostics/design.md 和 openspec/changes/provider-error-diagnostics/specs/provider-error-diagnostics/spec.md

## 全局约束

- 只对 Harness 自定义 provider patch 使用的固定 HTTP(S) ModelRoute 转发；内置 deepseek-official 默认 provider 保留通用错误处理。
- 代理只绑定 127.0.0.1，并使用每 Run 随机路径令牌。
- 内置 deepseek-official 默认 provider 和非 HTTP ModelRoute 不经过代理，保持通用运行时错误类别。
- 代理不保存或记录请求正文、响应正文、Authorization、Cookie、SecretRef、Prompt 或完整 endpoint URL。
- Run.error_category 复用现有字段；安全状态与 provider code 写入现有 Trace attributes JSON；不新增 SQL migration。
- HTTP 429/503 映射为 MODEL_PROVIDER_OVERLOADED；没有 HTTP 状态时使用 RUNTIME_EXECUTION_FAILED，不猜测状态。
- 不自动重试、不自动切换 ModelRoute；用户继续使用现有重新规划操作。
- 团队聊天、React 状态卡和 docs/原型/模型服务错误诊断.html 使用同一中文文案和状态语义。

---

### Task 1：规格、设计、静态原型

**文件：**
- 创建：openspec/changes/provider-error-diagnostics/.openspec.yaml
- 创建：openspec/changes/provider-error-diagnostics/proposal.md
- 创建：openspec/changes/provider-error-diagnostics/design.md
- 创建：openspec/changes/provider-error-diagnostics/tasks.md
- 创建：openspec/changes/provider-error-diagnostics/specs/provider-error-diagnostics/spec.md
- 创建：docs/模型服务错误诊断设计.md
- 创建：docs/原型/模型服务错误诊断.html

- [x] Step 1：根据已批准方案写出 503、429、未知错误、安全和租户场景；可观察结果是每条需求都有 WHEN/THEN。
- [x] Step 2：记录无数据库迁移、错误分类、回环代理边界、失败消息和验证命令；OpenSpec design 含 Mermaid 架构图与时序图。
- [x] Step 3：创建无脚本静态原型，显示租户、只读角色、503、通用失败、加载、空、成功状态；使用团队原型既有令牌。
- [x] Step 4：运行 HTMLParser 和 OpenSpec strict validation；两个命令均退出码 0。

### Task 2：本机 HTTP 失败捕获器（先测试）

**文件：**
- 创建：harness-engine/src/harness_engine/model_error_proxy.py
- 创建：harness-engine/tests/test_model_error_proxy.py

**接口：**
- ModelErrorCaptureProxy(upstream_endpoint: str) -> proxy.endpoint: str
- reset_failure() -> None
- failure() -> ProviderFailure | None
- close() -> None
- ProviderFailure(http_status: int, provider_error_code: str | None, provider_request_id: str | None)

- [x] Step 1：写测试启动本地假 HTTP server 返回 503 JSON，调用代理 endpoint；断言客户端收到原 HTTP 状态和正文。
- [x] Step 2：运行 `cd harness-engine && python -m pytest tests/test_model_error_proxy.py -q`，预期因捕获器模块不存在而失败。
- [x] Step 3：写最小代理：固定上游 URL、loopback listener、随机路径令牌、过滤 hop-by-hop headers、透传响应；只捕获状态码、白名单 code 和 request id。
- [x] Step 4：再运行同一测试，预期 503 字段被捕获且正文/Authorization 不在 ProviderFailure 中。
- [x] Step 5：添加 200 清除旧失败、429、无效 JSON、非法 provider code、Content-Length/chunked 请求、SSE 响应、上游不可达、跨主机重定向和 close 线程测试；同文件定向测试通过。

### Task 3：Harness Engine 与 Runtime 错误契约

**文件：**
- 修改：harness-engine/src/harness_engine/core.py
- 修改：harness-engine/src/harness_engine/engines/deepseek.py
- 修改：harness-engine/tests/test_deepseek_engine.py
- 修改：backend/src/agent_platform/ports/runtime.py
- 修改：backend/src/agent_platform/adapters/runtime/harness.py
- 修改：backend/tests/test_harness_runtime_adapter.py

**接口：**
- EngineResult.provider_failure: ProviderFailure | None
- RuntimeFailure(category: str, http_status: int | None, provider_error_code: str | None, provider_request_id: str | None)
- RuntimeResult.failure: RuntimeFailure | None

- [x] Step 1：为 EngineResult 失败时复制本次 Engine 的 ProviderFailure 写回归测试；成功响应不得携带之前错误摘要。
- [x] Step 2：运行 `cd harness-engine && python -m pytest tests/test_deepseek_engine.py -q`，预期 ProviderFailure 属性缺失时失败。
- [x] Step 3：在 DeepSeekHarnessEngine 固定 ModelRoute 创建配置前改写本机代理 endpoint；关闭 Engine 时停止代理；Engine 返回失败时附加安全 ProviderFailure。
- [x] Step 4：运行 Harness Engine 定向测试，预期通过且现有成功/取消行为保持原结果。
- [x] Step 5：为 RuntimeAdapter 断言 429/503→MODEL_PROVIDER_OVERLOADED、其他 HTTP 错误→MODEL_PROVIDER_ERROR、无 HTTP 详情→RUNTIME_EXECUTION_FAILED。
- [x] Step 6：运行 `cd backend && python -m pytest tests/test_harness_runtime_adapter.py -q`，预期新增映射测试通过。

### Task 4：ControlPlane Trace 与 Router 聊天摘要

**文件：**
- 修改：backend/src/agent_platform/application/control_plane.py
- 修改：backend/src/agent_platform/application/team_turns.py
- 修改：backend/tests/test_team_turns.py
- 修改：backend/tests/test_claimed_run_execution.py

- [x] Step 1：先写测试，给 RuntimeResult 注入 HTTP 503 ProviderFailure，断言 Run.error_category 和 MODEL Trace attributes 保存安全字段，且 response body/credentials 不入库。
- [x] Step 2：运行相关后端测试，预期因 ControlPlane 未持久化 failure category/Trace attributes 而失败。
- [x] Step 3：ControlPlane 在 Run 终态写稳定 error_category，并把状态码、provider code、request id 加入 model span attributes。
- [x] Step 4：TeamTurnService 通过授权 ControlPlane.get_trace 读取失败模型 span，输出 503 中文提示，并把安全状态/provider code 放入 router_run_failed 事件；未分类结果输出通用提示。
- [x] Step 5：运行 `cd backend && python -m pytest tests/test_team_turns.py tests/test_claimed_run_execution.py -q`，预期新增错误类别和脱敏测试通过。

### Task 5：团队工作台 Router 状态

**文件：**
- 修改：frontend/src/features/platform/TeamWorkbench.tsx
- 修改：frontend/src/features/platform/TeamWorkbench.test.tsx

- [x] Step 1：增加组件测试：FAILED 且任务列表空时 Router 状态显示“Router 执行失败，任务计划未生成”；PLANNING 和等待确认各显示对应文案。
- [x] Step 2：运行 `cd frontend && npm test -- --run src/features/platform/TeamWorkbench.test.tsx`，预期 FAILED 空任务断言先失败。
- [x] Step 3：以现有 status 与 orchestrationTasks 计算 Router 状态文本；沿用现有 timeline event 样式，不创建新视觉令牌。
- [x] Step 4：运行 TeamWorkbench 组件测试，预期通过；再检查只读身份不显示可用的重新规划按钮。

### Task 6：视觉/交互验收、文档和完整验证

**文件：**
- 核对：docs/原型/模型服务错误诊断.html
- 更新：docs/模型服务错误诊断设计.md
- 更新：openspec/changes/provider-error-diagnostics/tasks.md

- [x] Step 1：逐项对照原型、服务端错误消息和 React Router 卡：租户、只读、503、generic、loading、empty、success 状态文案一致。
- [x] Step 2：运行 HTMLParser、OpenSpec strict validation 和 `git diff --check`，全部退出码 0。
- [x] Step 3：运行 Harness、Backend、Frontend 定向测试并记录实际通过数；MySQL 集成用例未运行时在限制中标记。
- [x] Step 4：检查 git diff：无 schema migration、无原始响应/凭据、无自动重试、无对外代理端口。
- [x] Step 5：按项目中文提交约定创建只包含本 feature worktree 改动的提交；合并/推送留待用户选择。
