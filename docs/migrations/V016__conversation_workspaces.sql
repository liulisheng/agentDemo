-- 单员工 Conversation 的持久工作区绑定和租户范围文件清单。
-- 目标版本：MySQL 8.4 / InnoDB / utf8mb4。
-- 文件正文只放在受控 Workspace/ObjectStore；本 migration 只保存授权元数据。

CREATE TABLE conversation_workspaces (
    platform_id CHAR(26) NOT NULL COMMENT '所属平台标识',
    tenant_id CHAR(26) NOT NULL COMMENT '所属租户标识',
    workspace_id CHAR(26) NOT NULL COMMENT 'Conversation 工作区稳定标识',
    conversation_id VARCHAR(64) NOT NULL COMMENT '工作区所属 Conversation 标识',
    workspace_profile_id CHAR(26) NOT NULL COMMENT '固定工作区策略标识',
    workspace_profile_version INT UNSIGNED NOT NULL COMMENT '固定工作区策略版本号',
    mode VARCHAR(32) NOT NULL COMMENT '工作区模式：ephemeral 或 persistent',
    retention_policy VARCHAR(32) NOT NULL COMMENT '工作区保留范围：session 或 conversation',
    storage_ref VARCHAR(512) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT 'Provider 生成的 opaque 存储引用，不含宿主路径',
    manifest_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '当前文件清单规范摘要',
    manifest_revision BIGINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '文件清单乐观并发修订号',
    quota_bytes BIGINT UNSIGNED NOT NULL COMMENT '工作区策略允许的总字节数上限',
    quota_files INT UNSIGNED NOT NULL COMMENT '工作区策略允许的活动文件数上限',
    used_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '当前活动文件占用字节数',
    status VARCHAR(24) NOT NULL COMMENT '工作区生命周期状态',
    lease_run_id CHAR(26) NULL COMMENT '当前持有工作区租约的 Run 标识',
    lease_worker_id VARCHAR(128) NULL COMMENT '当前持有工作区租约的 Worker 标识',
    lease_fencing_token BIGINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '工作区文件写入 fencing token',
    lease_expires_at TIMESTAMP(6) NULL COMMENT '当前 Run 工作区租约过期时间',
    expires_at TIMESTAMP(6) NULL COMMENT '工作区计划回收时间',
    created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '工作区创建时间',
    updated_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '工作区元数据更新时间',
    PRIMARY KEY (platform_id, tenant_id, workspace_id),
    UNIQUE KEY uk_conversation_workspace (platform_id, tenant_id, conversation_id),
    KEY idx_conversation_workspace_status (platform_id, tenant_id, status, lease_expires_at),
    KEY idx_conversation_workspace_expiry (platform_id, tenant_id, status, expires_at),
    CONSTRAINT fk_conversation_workspace_conversation FOREIGN KEY (platform_id, tenant_id, conversation_id)
        REFERENCES conversations(platform_id, tenant_id, conversation_id),
    CONSTRAINT fk_conversation_workspace_profile FOREIGN KEY (platform_id, tenant_id, workspace_profile_id, workspace_profile_version)
        REFERENCES workspace_profiles(platform_id, tenant_id, workspace_profile_id, version),
    CONSTRAINT ck_conversation_workspace_mode CHECK (mode IN ('ephemeral', 'persistent')),
    CONSTRAINT ck_conversation_workspace_retention CHECK (retention_policy IN ('session', 'conversation')),
    CONSTRAINT ck_conversation_workspace_status CHECK (status IN ('INIT', 'READY', 'LEASED', 'FAILED', 'DELETING', 'DELETED')),
    CONSTRAINT ck_conversation_workspace_quota CHECK (used_bytes <= quota_bytes),
    CONSTRAINT ck_conversation_workspace_lease CHECK (
        (status = 'LEASED' AND lease_run_id IS NOT NULL AND lease_worker_id IS NOT NULL AND lease_expires_at IS NOT NULL)
        OR (status <> 'LEASED' AND lease_run_id IS NULL AND lease_worker_id IS NULL AND lease_expires_at IS NULL)
    ),
    CONSTRAINT fk_conversation_workspace_lease_run FOREIGN KEY (platform_id, tenant_id, lease_run_id)
        REFERENCES runs(platform_id, tenant_id, run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='单员工 Conversation 的租户隔离工作区授权和生命周期';

CREATE TABLE conversation_workspace_files (
    platform_id CHAR(26) NOT NULL COMMENT '所属平台标识',
    tenant_id CHAR(26) NOT NULL COMMENT '所属租户标识',
    workspace_id CHAR(26) NOT NULL COMMENT '文件所属 Conversation 工作区标识',
    file_id CHAR(26) NOT NULL COMMENT '工作区文件清单项稳定标识',
    relative_path VARCHAR(512) NOT NULL COMMENT 'NFC 规范化的工作区相对路径，不是宿主路径',
    active_path_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL COMMENT '活动文件规范相对路径 SHA-256，非活动状态为空',
    mime_type VARCHAR(128) NOT NULL COMMENT '文件内容识别出的媒体类型',
    size_bytes BIGINT UNSIGNED NOT NULL COMMENT '最近收集版本的文件字节数',
    content_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '最近收集版本的文件内容 SHA-256',
    artifact_id CHAR(26) NULL COMMENT '最近收集的不可变 Artifact 标识，未收集时为空',
    source_run_id CHAR(26) NULL COMMENT '最近变更该文件的 Run 标识',
    file_state VARCHAR(24) NOT NULL COMMENT '工作区文件状态：活动、软删除、待清理或已清理',
    deleted_at TIMESTAMP(6) NULL COMMENT '文件移入可恢复删除区的时间',
    delete_expires_at TIMESTAMP(6) NULL COMMENT '文件可恢复删除区到期回收时间',
    created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '文件清单项创建时间',
    updated_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '文件清单项更新时间',
    PRIMARY KEY (platform_id, tenant_id, workspace_id, file_id),
    UNIQUE KEY uk_workspace_active_path (platform_id, tenant_id, workspace_id, active_path_sha256),
    KEY idx_workspace_file_state (platform_id, tenant_id, workspace_id, file_state, updated_at),
    KEY idx_workspace_file_gc (platform_id, tenant_id, file_state, delete_expires_at),
    KEY idx_workspace_file_artifact (platform_id, tenant_id, artifact_id),
    CONSTRAINT fk_workspace_file_workspace FOREIGN KEY (platform_id, tenant_id, workspace_id)
        REFERENCES conversation_workspaces(platform_id, tenant_id, workspace_id),
    CONSTRAINT fk_workspace_file_artifact FOREIGN KEY (platform_id, tenant_id, artifact_id)
        REFERENCES execution_artifacts(platform_id, tenant_id, artifact_id),
    CONSTRAINT fk_workspace_file_run FOREIGN KEY (platform_id, tenant_id, source_run_id)
        REFERENCES runs(platform_id, tenant_id, run_id),
    CONSTRAINT ck_workspace_file_state CHECK (file_state IN ('ACTIVE', 'TOMBSTONED', 'GC_PENDING', 'DELETED')),
    CONSTRAINT ck_workspace_file_delete_fields CHECK (
        (file_state = 'ACTIVE' AND active_path_sha256 IS NOT NULL AND deleted_at IS NULL AND delete_expires_at IS NULL)
        OR (file_state IN ('TOMBSTONED', 'GC_PENDING', 'DELETED') AND active_path_sha256 IS NULL AND deleted_at IS NOT NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='Conversation 工作区文件的租户隔离清单与可恢复删除状态';

INSERT INTO schema_version (version) VALUES (16);
