-- 仅在回滚应用版本后执行；只移除查询索引，不修改或删除 Run 数据。
ALTER TABLE runs DROP INDEX idx_run_submitter_queue;
DELETE FROM schema_version WHERE version = 18;
