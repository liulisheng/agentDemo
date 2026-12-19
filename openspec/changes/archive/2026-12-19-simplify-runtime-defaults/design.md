# 设计

原型：docs/原型/DeepSeekHarness默认引擎配置.html。实现映射：DefaultRuntimeEnvironmentTab 的作用域、绑定行、折叠策略和隔离区；复用 RuntimeStrategyPanel。沿用现有色板和按钮。

```mermaid
flowchart TD
  A[选择个人或租户作用域] --> B[分别选择和保存引擎、模型]
  B --> C[查看当前用户生效来源]
  A --> D[按需展开回答策略和租户隔离]
```

```mermaid
sequenceDiagram
  用户->>页面: 选择作用域及配置
  页面->>现有 API: 独立保存对应绑定
  现有 API-->>页面: 返回结果或错误
  页面-->>用户: 显示反馈与生效来源
```

复用 Profile 版本、ModelRoute 和策略绑定，无表结构、API、权限或凭据变化。个人优先于租户，Deployment 可覆盖；来源展示指当前用户。加载、失败和重试保留现有逻辑。无迁移，回滚前端即可。保存反馈沿用现有机制。

已在浏览器检查窄屏首屏及个人、租户切换；组件测试 `DefaultRuntimeEnvironment.test.tsx` 11 项通过，覆盖独立保存、成员只读、租户策略、展开区及错误重试。前端构建、HTML parser、`node --check` 和 `git diff --check` 通过。布局采用容器宽度自适应，宽屏独立保存入口可见；真实服务权限另由现有 API 测试覆盖。
