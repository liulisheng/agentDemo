-- 为当前提交者快速读取单员工 QUEUED Run，并按创建时间稳定分页。
-- 目标版本：MySQL 8.4 / InnoDB。
-- 只允许显式 migration runner 执行；不修改 Run 记录或表字段。

ALTER TABLE runs
    ADD KEY idx_run_submitter_queue (
        platform_id,
        tenant_id,
        state,
        submitted_by_user_id,
        created_at,
        run_id
    ) COMMENT '按已认证提交者和 FIFO 顺序读取个人排队 Run';

INSERT INTO schema_version (version) VALUES (18);
