# Tasks

## 1. 设计交付与中文说明

- [x] 1.1 创建 `docs/原型/团队管理界面梳理.html`，演示团队目录聚合、版本切换、成员/策略/版本分区、草稿操作、只读、空、加载和错误状态；通过 Python HTMLParser、抽取后的内联脚本 `node --check` 和 `git diff --check`。
- [x] 1.2 编写 `docs/团队管理界面说明.md`，包含架构图、团队选择与版本编辑流程、Team/TeamVersion/Member 数据模型、复用 API 与状态、租户/角色边界、异常重试、回滚、验收角色和验证命令；逐项对照 `design.md`。

## 2. 团队管理页面信息架构

- [x] 2.1 将团队目录按 `team_id` 聚合，并把精确 TeamVersion 选择移到详情头部；保留 DRAFT、PUBLISHED 和历史版本，切换团队或版本时正确加载详情；执行 `cd frontend && npm test -- TeamManagementPage.test.tsx`。
- [x] 2.2 将成员运行环境、团队策略和版本历史拆为详情分区，保留现有成员/策略/角色 API；草稿底栏提供“重置未保存策略改动”“保存策略更改”“校验并发布”，明确成员增删立即写入草稿；执行 `cd frontend && npm test -- TeamManagementPage.test.tsx`。
- [x] 2.3 保持 `can_manage`、租户隔离和凭据隐藏边界，并完善空、加载、列表/详情失败、重试和版本冲突反馈；补充只读与异常状态测试，验证普通成员不出现写操作。
- [x] 2.4 按原型实现桌面主从布局和窄屏单列/横向分区导航，核对键盘焦点、长成员清单滚动和底栏可达性；在 1440px 与 390px 视口逐项对照 `docs/原型/团队管理界面梳理.html`，由用户目视确认布局清晰。

## 3. 集成验收

- [x] 3.1 对照原型核对团队目录、版本头部、分区标签、状态文字和操作按钮在 React 中一致；运行 `cd frontend && npm test -- --maxWorkers=4 --minWorkers=1`、`cd frontend && npm run build` 和 `git diff --check`。
