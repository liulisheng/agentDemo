-- 为用户级 SandboxInstance 增加逐 Run 执行槽位与个人并发偏好。
-- 目标版本：MySQL 8.4 / InnoDB；新槽位默认关闭并发，需 Provider 独立验收后启用。

CREATE TABLE sandbox_execution_slots (
    platform_id VARCHAR(64) NOT NULL COMMENT '平台标识，限定槽位所属平台边界',
    tenant_id VARCHAR(64) NOT NULL COMMENT '租户标识，禁止跨租户访问执行槽位',
    slot_id VARCHAR(64) NOT NULL COMMENT '执行槽位唯一标识，不向客户端暴露',
    sandbox_instance_id VARCHAR(64) NOT NULL COMMENT '承载该 Run 的既有用户级沙箱实例标识',
    run_id VARCHAR(64) NOT NULL COMMENT '占用该槽位的 Run 标识，同租户内唯一',
    session_id VARCHAR(64) NOT NULL COMMENT 'Run 所属 Session 标识，用于单活动执行约束',
    worker_id VARCHAR(128) NULL COMMENT '当前租约持有 Worker，回收后清空',
    fencing_token BIGINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '槽位单调围栏令牌，每次重新领取递增',
    state VARCHAR(16) NOT NULL COMMENT '槽位状态：PROVISIONING、RUNNING、STOPPING、STOPPED 或 UNKNOWN',
    lease_expires_at DATETIME(6) NULL COMMENT '槽位租约到期时间，活动槽位必须设置',
    provider_slot_ref VARBINARY(512) NULL COMMENT 'Provider 返回的不透明槽位引用，不返回客户端',
    authorized_workspace_ids_json JSON NULL COMMENT '当前 Run 经认证授权的 Workspace ID 清单，不含主机路径',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '槽位记录创建时间',
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '槽位记录最后更新时间',
    PRIMARY KEY (platform_id, tenant_id, slot_id),
    UNIQUE KEY uq_sandbox_slot_run (platform_id, tenant_id, run_id) COMMENT '保证同一 Run 在租户内最多占用一个执行槽位',
    KEY idx_sandbox_slot_instance_state_lease (platform_id, tenant_id, sandbox_instance_id, state, lease_expires_at) COMMENT '按宿主实例和租约状态扫描槽位',
    KEY idx_sandbox_slot_session_state (platform_id, tenant_id, session_id, state) COMMENT '检查同一 Session 的活动执行槽位'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='租户范围内隔离运行的用户沙箱 Run 执行槽位租约';

CREATE TABLE user_sandbox_concurrency_preferences (
    platform_id VARCHAR(64) NOT NULL COMMENT '平台标识，限定个人并发偏好的平台边界',
    tenant_id VARCHAR(64) NOT NULL COMMENT '租户标识，禁止跨租户读取或修改偏好',
    user_id VARCHAR(64) NOT NULL COMMENT '认证上下文中的用户标识，不接受客户端覆盖',
    max_concurrent_runs TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '用户期望的并发 Run 上限，允许范围为 1 至 10',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '个人并发偏好创建时间',
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '个人并发偏好最后更新时间',
    PRIMARY KEY (platform_id, tenant_id, user_id),
    CONSTRAINT chk_user_sandbox_concurrency_limit CHECK (max_concurrent_runs BETWEEN 1 AND 10)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='用户自助设置的沙箱 Run 并发偏好';

INSERT INTO schema_version (version) VALUES (19);
