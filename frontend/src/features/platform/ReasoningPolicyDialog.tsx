import { useEffect, useRef, useState, type FormEvent } from 'react'

export interface ReasoningPolicyDialogValue {
  enabled: boolean
  retention_days: number
  max_bytes: number
  redaction_version: string
  encryption_enabled: boolean
  can_manage_reasoning: boolean
}

interface ReasoningPolicyDialogProps {
  open: boolean
  policy: ReasoningPolicyDialogValue | null
  busy?: boolean
  onClose: () => void
  onSave: (value: Pick<ReasoningPolicyDialogValue, 'enabled' | 'retention_days' | 'max_bytes' | 'redaction_version'>) => void | Promise<unknown>
}

/** 管理员租户范围思考链策略弹框；普通成员不会渲染入口。 */
export function ReasoningPolicyDialog({ open, policy, busy = false, onClose, onSave }: ReasoningPolicyDialogProps) {
  const [enabled, setEnabled] = useState(false)
  const [retentionDays, setRetentionDays] = useState(7)
  const [maxBytes, setMaxBytes] = useState(2 * 1024 * 1024)
  const [redactionVersion, setRedactionVersion] = useState('USER_SAFE_V1')
  const [confirmingEnable, setConfirmingEnable] = useState(false)
  const dialogRef = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const element = dialogRef.current
    if (!element) return
    if (open && !element.open) {
      if (typeof element.showModal === 'function') {
        try { element.showModal() } catch { element.setAttribute('open', '') }
      } else {
        element.setAttribute('open', '')
      }
    } else if (!open && element.open) {
      if (typeof element.close === 'function') element.close()
      else element.removeAttribute('open')
    }
  }, [open])

  useEffect(() => {
    if (!policy) return
    setEnabled(policy.enabled)
    setRetentionDays(policy.retention_days)
    setMaxBytes(policy.max_bytes)
    setRedactionVersion(policy.redaction_version)
  }, [policy])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (enabled && !policy?.enabled && !confirmingEnable) {
      setConfirmingEnable(true)
      return
    }
    void onSave({ enabled, retention_days: retentionDays, max_bytes: maxBytes, redaction_version: redactionVersion })
  }

  if (!open || !policy) return null

  return (
    <dialog
      ref={dialogRef}
      className="workbench-reasoning-policy-dialog"
      aria-labelledby="reasoning-policy-title"
      onCancel={(event) => { event.preventDefault(); onClose() }}
    >
      <form method="dialog" onSubmit={submit}>
        <header>
          <div>
            <h2 id="reasoning-policy-title">原始思考策略</h2>
            <p>只影响新 Run；正文使用加密 ObjectStore 保存。</p>
          </div>
          <button type="button" className="workbench-dialog-close" onClick={onClose} aria-label="关闭思考链策略">×</button>
        </header>
        <div className="workbench-reasoning-policy-body">
          <label className="workbench-policy-switch">
            <span><strong>保存新 Run 的原始思考</strong><small>参与者读取 USER_SAFE，管理员读取 ADMIN_DEBUG。</small></span>
            <input aria-label="保存新 Run 的原始思考" type="checkbox" checked={enabled} onChange={(event) => { setEnabled(event.target.checked); setConfirmingEnable(false) }} />
          </label>
          <div className="workbench-policy-grid">
            <label>保留天数<input type="number" min={1} max={30} value={retentionDays} onChange={(event) => setRetentionDays(Math.max(1, Math.min(30, Number(event.target.value))))} /></label>
            <label>单 Run 上限（字节）<input type="number" min={1024} max={10485760} value={maxBytes} onChange={(event) => setMaxBytes(Math.max(1024, Math.min(10485760, Number(event.target.value))))} /></label>
          </div>
          <div className="workbench-policy-context"><span>脱敏规则：{redactionVersion}</span><span>加密存储：{policy.encryption_enabled ? '已启用' : '未启用'}</span><span>租户范围：当前租户</span></div>
          {confirmingEnable && <div className="workbench-policy-warning" role="alert">开启后，新 Run 可能保存敏感的模型推理内容。内容会加密保存，并按保留期限自动删除。再次点击“确认开启”继续。</div>}
          {!policy.encryption_enabled && enabled && <div className="workbench-policy-warning" role="alert">当前 ObjectStore 未启用加密，保存策略提交会被后端拒绝。</div>}
        </div>
        <footer>
          <button type="button" className="workbench-dialog-secondary" onClick={onClose}>取消</button>
          <button type="submit" className="workbench-dialog-primary" disabled={busy || (!policy.encryption_enabled && enabled)}>{busy ? '保存中…' : confirmingEnable ? '确认开启' : '保存策略'}</button>
        </footer>
      </form>
    </dialog>
  )
}
