import { useEffect, useState } from 'react';
import {
  AlertCircle,
  Check,
  KeyRound,
  Monitor,
  Pause,
  Play,
  RefreshCw,
  Terminal,
  Trash2,
  X,
} from 'lucide-react';
import type { AccountRecord } from '../types';
import {
  formatCredits,
  formatLocalDateTime,
  formatRelativeTime,
  formatResetCountdown,
} from '../utils/format';
import { BrandIcon } from './BrandIcon';
import { QuotaBar } from './QuotaBar';
import { StatusBadge } from './StatusBadge';
import { SwitchControl } from './SwitchControl';

interface AccountDrawerProps {
  account: AccountRecord | null;
  busyKey: string | null;
  onClose: () => void;
  onAction: (account: AccountRecord, action: string, payload?: Record<string, unknown>) => Promise<void>;
  onRequestRemove: (account: AccountRecord) => void;
}

function renderCleanReason(reason: string) {
  const parts = reason.split(/`([^`]+)`/g);
  return parts.map((segment, index) =>
    index % 2 === 1 ? (
      <code
        key={index}
        className="mx-0.5 rounded-[4px] px-1.5 py-0.5 font-mono-data text-[12px]"
        style={{ backgroundColor: 'var(--bg-surface)', color: 'var(--text-primary)' }}
      >
        {segment}
      </code>
    ) : (
      <span key={index}>{segment}</span>
    ),
  );
}

export function AccountDrawer({
  account,
  busyKey,
  onClose,
  onAction,
  onRequestRemove,
}: AccountDrawerProps) {
  const [note, setNote] = useState('');
  const [savingNote, setSavingNote] = useState(false);

  useEffect(() => {
    setNote(account?.note || '');
  }, [account?.id, account?.note]);

  useEffect(() => {
    if (!account) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [account, onClose]);

  if (!account) return null;

  const isBusy = (key: string) => busyKey === `${account.platform}:${account.id}:${key}`;

  const saveNote = async () => {
    setSavingNote(true);
    try {
      await onAction(account, 'set_note', { note });
    } finally {
      setSavingNote(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-40 flex justify-end"
      style={{ backgroundColor: 'rgba(0, 0, 0, 0.45)' }}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={`${account.name} 账号详情`}
        className="flex h-full w-full max-w-[440px] flex-col border-l overflow-hidden"
        style={{
          backgroundColor: 'var(--bg-surface)',
          borderColor: 'var(--border-strong)',
          boxShadow: 'var(--shadow-popover)',
        }}
      >
        {/* Header */}
        <div
          className="flex shrink-0 items-center justify-between gap-3 border-b px-5 py-4"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex items-center gap-2.5 min-w-0">
            <BrandIcon platform={account.platform} size={20} />
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="truncate text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                  {account.name}
                </h2>
                {account.slot != null && (
                  <span className="font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                    #{account.slot}
                  </span>
                )}
              </div>
              <div className="truncate text-[12px]" style={{ color: 'var(--text-muted)' }}>
                {account.display_email} {account.plan ? `· ${account.plan}` : ''}
              </div>
            </div>
          </div>
          <button type="button" aria-label="关闭详情面板" onClick={onClose} className="hub-icon-btn">
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        {/* Scrollable Body (compact rhythm so 备注 fits cleanly above footer at 900px) */}
        <div className="flex-1 min-h-0 overflow-y-auto px-5 pt-3.5 pb-6 space-y-4">
          {/* Status + Session Info */}
          <div className="flex items-center justify-between gap-2">
            <StatusBadge status={account.status} label={account.status_label} />
            <div className="flex items-center gap-2 text-[12px]" style={{ color: 'var(--text-muted)' }}>
              {account.is_current && <span className="hub-tag-accent">当前账号</span>}
              <span className="font-mono-data">活跃会话 {account.active_sessions}</span>
            </div>
          </div>

          {account.error_reason && (
            <div
              className="rounded-[8px] border p-2.5 text-[12.5px]"
              style={{
                backgroundColor: account.status === 'expired' ? 'var(--status-err-bg)' : 'var(--status-warn-bg)',
                borderColor: 'var(--border-subtle)',
                color: account.status === 'expired' ? 'var(--status-err)' : 'var(--status-warn)',
              }}
            >
              <div className="flex items-start gap-2">
                <AlertCircle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <div className="font-medium">异常与状态原因</div>
                  <div className="mt-0.5 break-words leading-snug">{renderCleanReason(account.error_reason)}</div>
                </div>
              </div>
              {account.status === 'expired' && account.capabilities.reauth && (
                <button
                  type="button"
                  onClick={() => onAction(account, 'reauth')}
                  className="hub-btn-secondary mt-2 h-7.5 text-[12px]"
                >
                  <KeyRound size={13} aria-hidden="true" />
                  立即重新授权登录
                </button>
              )}
            </div>
          )}

          {/* Quota Breakdown */}
          <section className="space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="text-[12.5px] font-semibold" style={{ color: 'var(--text-secondary)' }}>
                额度与重置详情
              </h3>
              <button
                type="button"
                disabled={!account.capabilities.refresh || isBusy('refresh')}
                onClick={() => onAction(account, 'refresh')}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <RefreshCw size={12.5} className={isBusy('refresh') ? 'animate-spin' : ''} aria-hidden="true" />
                刷新只读额度
              </button>
            </div>

            <div
              className="hub-divide-y rounded-[8px] border"
              style={{ borderColor: 'var(--border-subtle)', backgroundColor: 'var(--bg-subtle)' }}
            >
              <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
                <div>
                  <div className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                    5 小时额度
                  </div>
                  <div className="mt-0.5 text-[11.5px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
                    {account.five_hour?.resets_at
                      ? `预计 ${formatResetCountdown(account.five_hour.resets_at)}（${formatLocalDateTime(account.five_hour.resets_at)}）`
                      : '未提供重置时间'}
                  </div>
                </div>
                <div className="w-[140px]">
                  <QuotaBar window={account.five_hour} compact />
                </div>
              </div>

              <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
                <div>
                  <div className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                    周额度
                  </div>
                  <div className="mt-0.5 text-[11.5px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
                    {account.weekly?.resets_at
                      ? `预计 ${formatResetCountdown(account.weekly.resets_at)}（${formatLocalDateTime(account.weekly.resets_at)}）`
                      : '未提供重置时间'}
                  </div>
                </div>
                <div className="w-[140px]">
                  <QuotaBar window={account.weekly} compact />
                </div>
              </div>

              {account.scoped_windows.map((sw, idx) => (
                <div key={idx} className="flex items-center justify-between gap-4 px-3.5 py-2">
                  <div className="text-[12.5px]" style={{ color: 'var(--text-secondary)' }}>
                    {sw.label} 独立额度
                  </div>
                  <div className="w-[140px]">
                    <QuotaBar window={sw} compact />
                  </div>
                </div>
              ))}

              <div className="flex items-center justify-between px-3.5 py-2 text-[12.5px]">
                <span style={{ color: 'var(--text-secondary)' }}>积分余额</span>
                <span className="font-mono-data font-medium" style={{ color: 'var(--text-primary)' }}>
                  {account.credits_supported
                    ? formatCredits(account.credits_balance, true)
                    : '平台不支持'}
                </span>
              </div>

              {account.burn_rate_tps != null && (
                <div className="flex items-center justify-between px-3.5 py-2 text-[12.5px]">
                  <span style={{ color: 'var(--text-secondary)' }}>实时消耗速率</span>
                  <span className="font-mono-data" style={{ color: 'var(--status-ok)' }}>
                    {account.burn_rate_tps} token/s
                    {account.eta_minutes != null ? ` · 约 ${Math.round(account.eta_minutes)} 分钟用满` : ''}
                  </span>
                </div>
              )}

              <div className="flex items-center justify-between px-3.5 py-2 text-[12px]" style={{ color: 'var(--text-muted)' }}>
                <span>数据更新时间</span>
                <span className="font-mono-data">{formatLocalDateTime(account.updated_at)}</span>
              </div>
              {(account.egress_ip || account.egress_label) && (
                <div className="flex items-center justify-between gap-3 px-3.5 py-2 text-[12px]" style={{ color: 'var(--text-muted)' }}>
                  <span className="shrink-0">出口 IP / 路由</span>
                  <span className="font-mono-data text-right" style={{ color: 'var(--text-primary)' }}>
                    {account.egress_ip
                      ? `${account.egress_ip}${account.egress_label ? `（${account.egress_label}）` : ''}`
                      : account.egress_label}
                  </span>
                </div>
              )}
              <div className="flex items-center justify-between px-3.5 py-2 text-[12px]" style={{ color: 'var(--text-muted)' }}>
                <span>最近一次调用</span>
                <span className="font-mono-data">{formatRelativeTime(account.last_used_at)}</span>
              </div>
            </div>
          </section>

          {/* Scheduler Controls */}
          <section className="space-y-2">
            <h3 className="text-[12.5px] font-semibold" style={{ color: 'var(--text-secondary)' }}>
              调度控制
            </h3>
            <div className="hub-divide-y rounded-[8px] border" style={{ borderColor: 'var(--border-subtle)' }}>
              <div className="flex items-center justify-between gap-3 px-3.5 py-2.5">
                <div>
                  <div className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                    参与自动调度
                  </div>
                  <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                    {account.capabilities.toggle_scheduler
                      ? '开启后允许本平台调度器自动分配该账号'
                      : '该账号尚未绑定到自动调度池'}
                  </div>
                </div>
                <SwitchControl
                  label="切换是否参与自动调度"
                  checked={Boolean(account.in_scheduler)}
                  disabled={!account.capabilities.toggle_scheduler}
                  loading={isBusy('join_scheduler') || isBusy('leave_scheduler')}
                  onChange={(next) => onAction(account, next ? 'join_scheduler' : 'leave_scheduler')}
                />
              </div>

              <div className="flex items-center justify-between gap-3 px-3.5 py-2.5">
                <div>
                  <div className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                    启用账号状态
                  </div>
                  <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                    停用/暂停后不再接受新调度，保留登录状态
                  </div>
                </div>
                <SwitchControl
                  label="启用或停用账号"
                  checked={account.enabled && !account.paused}
                  disabled={!account.capabilities.toggle_enabled}
                  loading={isBusy('enable') || isBusy('disable') || isBusy('pause') || isBusy('resume')}
                  onChange={(next) =>
                    onAction(account, account.platform === 'gpt' ? (next ? 'resume' : 'pause') : next ? 'enable' : 'disable')
                  }
                />
              </div>
            </div>
          </section>

          {/* Remark */}
          <section className="space-y-2">
            <label htmlFor="account-note-input" className="block text-[12.5px] font-semibold" style={{ color: 'var(--text-secondary)' }}>
              备注
            </label>
            <div className="flex items-center gap-2">
              <input
                id="account-note-input"
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="输入用途说明，如主力开发、备用池…"
                maxLength={120}
                className="hub-input flex-1"
              />
              <button
                type="button"
                disabled={savingNote || note === (account.note || '')}
                onClick={saveNote}
                className="hub-btn-secondary"
              >
                <Check size={14} aria-hidden="true" />
                保存
              </button>
            </div>
          </section>
        </div>

        {/* Sticky Footer Quick Actions */}
        <div
          className="shrink-0 border-t px-5 py-3.5 flex flex-wrap items-center justify-between gap-2"
          style={{ borderColor: 'var(--border-subtle)', backgroundColor: 'var(--bg-subtle)' }}
        >
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={!account.capabilities.set_current || isBusy('set_current')}
              onClick={() => onAction(account, 'set_current')}
              className="hub-btn-primary h-8 text-[12.5px]"
            >
              设为当前账号
            </button>
            <button
              type="button"
              disabled={!account.capabilities.open_terminal}
              onClick={() => onAction(account, 'open_terminal')}
              className="hub-btn-secondary h-8 text-[12.5px]"
            >
              <Terminal size={13.5} aria-hidden="true" />
              打开终端
            </button>
            {account.capabilities.open_desktop_app && (
              <button
                type="button"
                disabled={isBusy('open_desktop_app')}
                onClick={() => onAction(account, 'open_desktop_app')}
                className="hub-btn-secondary h-8 text-[12.5px]"
              >
                <Monitor size={13.5} aria-hidden="true" />
                启动桌面端
              </button>
            )}
            <button
              type="button"
              disabled={!account.capabilities.reauth}
              onClick={() => onAction(account, 'reauth')}
              className="hub-btn-secondary h-8 text-[12.5px]"
            >
              <KeyRound size={13.5} aria-hidden="true" />
              重新授权
            </button>
            {account.capabilities.toggle_enabled && (
              <button
                type="button"
                onClick={() =>
                  onAction(
                    account,
                    account.enabled && !account.paused
                      ? account.platform === 'gpt'
                        ? 'pause'
                        : 'disable'
                      : account.platform === 'gpt'
                        ? 'resume'
                        : 'enable',
                  )
                }
                className="hub-btn-secondary h-8 text-[12.5px]"
              >
                {account.enabled && !account.paused ? (
                  <>
                    <Pause size={13.5} aria-hidden="true" />
                    暂停
                  </>
                ) : (
                  <>
                    <Play size={13.5} aria-hidden="true" />
                    恢复
                  </>
                )}
              </button>
            )}
          </div>

          <button
            type="button"
            disabled={!account.capabilities.remove}
            onClick={() => onRequestRemove(account)}
            className="hub-btn-danger h-8 px-2.5 text-[12.5px]"
            title={account.capabilities.remove ? '移除该账号' : '请先启动本地服务后再移除'}
          >
            <Trash2 size={13.5} aria-hidden="true" />
            移除
          </button>
        </div>
      </aside>
    </div>
  );
}
