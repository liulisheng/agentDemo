CREATE TABLE debug_reasoning_policies (
    platform_id CHAR(26) NOT NULL COMMENT '所属平台标识',
    tenant_id CHAR(26) NOT NULL COMMENT '所属租户标识',
    enabled BOOLEAN NOT NULL DEFAULT FALSE COMMENT '是否为新 Run 保存思考链正文',
    retention_days SMALLINT UNSIGNED NOT NULL DEFAULT 7 COMMENT '思考链正文保留天数，范围为 1 到 30 天',
    max_bytes INT UNSIGNED NOT NULL DEFAULT 2097152 COMMENT '单个 Run 思考链正文允许保存的最大字节数',
    redaction_version VARCHAR(64) NOT NULL DEFAULT 'USER_SAFE_V1' COMMENT '思考链脱敏规则版本',
    updated_by CHAR(26) NULL COMMENT '最后修改策略的租户用户标识',
    updated_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '策略最后更新时间',
    PRIMARY KEY (platform_id, tenant_id),
    CONSTRAINT fk_reasoning_policy_tenant FOREIGN KEY (platform_id, tenant_id)
        REFERENCES tenants(platform_id, tenant_id),
    CONSTRAINT fk_reasoning_policy_user FOREIGN KEY (platform_id, tenant_id, updated_by)
        REFERENCES users(platform_id, tenant_id, user_id),
    CONSTRAINT ck_reasoning_policy_retention CHECK (retention_days BETWEEN 1 AND 30),
    CONSTRAINT ck_reasoning_policy_max_bytes CHECK (max_bytes BETWEEN 1024 AND 10485760)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
COMMENT='租户范围的思考链加密保存、脱敏和保留策略';

CREATE TABLE run_debug_reasoning_payloads (
    platform_id CHAR(26) NOT NULL COMMENT '所属平台标识',
    tenant_id CHAR(26) NOT NULL COMMENT '所属租户标识',
    payload_id CHAR(26) NOT NULL COMMENT '思考链调试载荷索引标识',
    run_id CHAR(26) NOT NULL COMMENT '关联员工、Router、成员或 Finalizer Run 标识',
    orchestration_id CHAR(26) NULL COMMENT '可选的团队父级编排标识',
    task_id CHAR(26) NULL COMMENT '可选的团队任务标识',
    payload_kind VARCHAR(32) NOT NULL DEFAULT 'REASONING' COMMENT '调试载荷类型，当前固定为 REASONING',
    object_ref VARCHAR(512) CHARACTER SET ascii COLLATE ascii_bin NULL COMMENT '加密 ObjectStore 的 opaque 正文引用',
    content_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL COMMENT '思考链正文 SHA-256 摘要',
    size_bytes INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '思考链正文字节数',
    encryption_key_version VARCHAR(64) NULL COMMENT '正文加密密钥版本引用',
    redaction_version VARCHAR(64) NOT NULL COMMENT '生成正文时使用的脱敏规则版本',
    status VARCHAR(32) NOT NULL COMMENT '思考链载荷状态',
    retention_expires_at TIMESTAMP(6) NULL COMMENT '正文计划自动过期时间',
    created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '调试载荷索引创建时间',
    deleted_at TIMESTAMP(6) NULL COMMENT '正文删除或读取权限撤销时间',
    PRIMARY KEY (platform_id, tenant_id, payload_id),
    UNIQUE KEY uk_reasoning_payload_run_kind (platform_id, tenant_id, run_id, payload_kind),
    KEY idx_reasoning_payload_retention (platform_id, tenant_id, status, retention_expires_at),
    KEY idx_reasoning_payload_orchestration (platform_id, tenant_id, orchestration_id, task_id),
    CONSTRAINT fk_reasoning_payload_tenant FOREIGN KEY (platform_id, tenant_id)
        REFERENCES tenants(platform_id, tenant_id),
    CONSTRAINT fk_reasoning_payload_run FOREIGN KEY (platform_id, tenant_id, run_id)
        REFERENCES runs(platform_id, tenant_id, run_id),
    CONSTRAINT fk_reasoning_payload_orchestration FOREIGN KEY (platform_id, tenant_id, orchestration_id)
        REFERENCES orchestration_runs(platform_id, tenant_id, orchestration_id),
    CONSTRAINT fk_reasoning_payload_task FOREIGN KEY (platform_id, tenant_id, task_id)
        REFERENCES orchestration_tasks(platform_id, tenant_id, task_id),
    CONSTRAINT fk_reasoning_payload_object FOREIGN KEY (platform_id, tenant_id, object_ref)
        REFERENCES media_assets(platform_id, tenant_id, object_ref),
    CONSTRAINT ck_reasoning_payload_kind CHECK (payload_kind = 'REASONING'),
    CONSTRAINT ck_reasoning_payload_status CHECK (status IN ('DISABLED', 'CAPTURING', 'AVAILABLE', 'TRUNCATED', 'UNAVAILABLE', 'EXPIRED', 'DELETED')),
    CONSTRAINT ck_reasoning_payload_available_ref CHECK (status NOT IN ('AVAILABLE', 'TRUNCATED') OR object_ref IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
COMMENT='Run 思考链正文的加密对象索引、脱敏元数据和保留状态';

INSERT INTO schema_version (version) VALUES (15);
