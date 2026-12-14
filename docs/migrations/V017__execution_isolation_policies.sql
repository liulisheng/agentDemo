-- Run-scoped 执行隔离策略、租户默认和可复用 Sandbox 实例租约。
-- 目标版本：MySQL 8.4 / InnoDB / utf8mb4。
-- 只允许显式 migration runner 执行；已应用的历史 migration 不修改。

ALTER TABLE deployment_runtime_config_versions
    ADD COLUMN execution_isolation_policy_json JSON NULL
    COMMENT 'Deployment 执行隔离策略覆盖；为空时继承租户默认策略';

CREATE TABLE tenant_execution_isolation_defaults (
    platform_id CHAR(26) NOT NULL COMMENT '所属平台标识',
    tenant_id CHAR(26) NOT NULL COMMENT '所属租户标识',
    policy_version INT UNSIGNED NOT NULL COMMENT '租户执行隔离默认策略修订号',
    policy_json JSON NOT NULL COMMENT '版本化执行隔离策略，不含凭据和宿主路径',
    created_by CHAR(26) NULL COMMENT '最近修改该策略的租户管理员用户标识',
    created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '策略修订创建时间',
    updated_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '策略修订更新时间',
    PRIMARY KEY (platform_id, tenant_id),
    CONSTRAINT fk_tenant_isolation_default_tenant
        FOREIGN KEY (platform_id, tenant_id) REFERENCES tenants(platform_id, tenant_id),
    CONSTRAINT fk_tenant_isolation_default_creator
        FOREIGN KEY (platform_id, tenant_id, created_by) REFERENCES users(platform_id, tenant_id, user_id),
    CONSTRAINT ck_tenant_isolation_default_version CHECK (policy_version >= 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
COMMENT='租户作用域的默认执行隔离策略';

CREATE TABLE sandbox_instances (
    platform_id CHAR(26) NOT NULL COMMENT '所属平台标识',
    tenant_id CHAR(26) NOT NULL COMMENT '所属租户标识',
    sandbox_instance_id CHAR(26) NOT NULL COMMENT '平台内部沙箱实例标识',
    owner_user_hash CHAR(64) NOT NULL COMMENT '沙箱拥有用户标识的租户内 SHA-256 摘要',
    scope_type VARCHAR(24) NOT NULL COMMENT '实例复用范围：PER_USER、PER_CONVERSATION 或 PER_RUN',
    scope_key_hash CHAR(64) NOT NULL COMMENT '租户内复用范围键的 SHA-256 摘要',
    policy_fingerprint CHAR(64) NOT NULL COMMENT '固定执行策略摘要，策略改变后不复用旧实例',
    policy_version INT UNSIGNED NOT NULL COMMENT '沙箱实例固定的执行隔离策略版本',
    provider_kind VARCHAR(32) NOT NULL COMMENT '创建实例的 SandboxProvider 类型',
    runtime_class VARCHAR(64) NOT NULL COMMENT 'Provider 使用的具体容器或虚拟机运行时类别',
    provider_ref VARCHAR(512) NULL COMMENT 'Provider 返回的内部 opaque 引用，不对终端用户公开；PROVISIONING 前可空',
    status VARCHAR(24) NOT NULL COMMENT '实例状态：PROVISIONING、RUNNING、IDLE、STOPPING、STOPPED、FAILED 或 UNKNOWN',
    current_run_id CHAR(26) NULL COMMENT '当前持有实例租约的 Run 标识',
    current_worker_id VARCHAR(128) NULL COMMENT '当前持有实例租约的 Worker 标识',
    fencing_token BIGINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '单调递增租约令牌，用于拒绝过期 Worker 操作',
    lease_expires_at TIMESTAMP(6) NULL COMMENT '当前 Run/Worker 租约到期时间',
    idle_expires_at TIMESTAMP(6) NULL COMMENT '空闲实例计划回收时间',
    created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '沙箱实例记录创建时间',
    updated_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '沙箱实例记录更新时间',
    PRIMARY KEY (platform_id, tenant_id, sandbox_instance_id),
    UNIQUE KEY uk_sandbox_instance_scope_policy (platform_id, tenant_id, scope_type, scope_key_hash, policy_fingerprint),
    KEY idx_sandbox_instance_reclaim (platform_id, tenant_id, status, idle_expires_at),
    KEY idx_sandbox_instance_owner_quota (platform_id, tenant_id, owner_user_hash, status),
    KEY idx_sandbox_instance_lease (platform_id, tenant_id, current_run_id, current_worker_id),
    CONSTRAINT fk_sandbox_instance_tenant FOREIGN KEY (platform_id, tenant_id)
        REFERENCES tenants(platform_id, tenant_id),
    CONSTRAINT fk_sandbox_instance_run FOREIGN KEY (platform_id, tenant_id, current_run_id)
        REFERENCES runs(platform_id, tenant_id, run_id),
    CONSTRAINT ck_sandbox_instance_scope CHECK (scope_type IN ('PER_USER', 'PER_CONVERSATION', 'PER_RUN')),
    CONSTRAINT ck_sandbox_instance_status CHECK (status IN ('PROVISIONING', 'RUNNING', 'IDLE', 'STOPPING', 'STOPPED', 'FAILED', 'UNKNOWN')),
    CONSTRAINT ck_sandbox_instance_provider CHECK (provider_kind IN ('DOCKER', 'KUBERNETES', 'CUBESANDBOX'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
COMMENT='平台管理的租户沙箱实例及复用租约';

INSERT INTO schema_version (version) VALUES (17);
