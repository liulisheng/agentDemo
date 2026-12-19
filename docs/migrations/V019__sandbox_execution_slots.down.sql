-- 回滚前必须关闭并发新领取，并确认所有活动槽位已经停止、回收且租约归零。
DROP TABLE user_sandbox_concurrency_preferences;
DROP TABLE sandbox_execution_slots;
DELETE FROM schema_version WHERE version = 19;
