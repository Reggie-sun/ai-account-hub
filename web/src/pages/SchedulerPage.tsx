import { useEffect, useState } from 'react';
import {
  ExternalLink,
  Globe,
  Monitor,
  OctagonX,
  Pause,
  Play,
  RotateCw,
  ShieldCheck,
  Square,
  Terminal,
} from 'lucide-react';
import type { AccountRecord, HubSnapshot, PlatformId } from '../types';
import { formatUptime } from '../utils/format';
import { BrandIcon } from '../components/BrandIcon';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { StatusBadge } from '../components/StatusBadge';
import { SwitchControl } from '../components/SwitchControl';

interface SchedulerPageProps {
  snapshot: HubSnapshot;
  busyKey: string | null;
  autoOpenStopAll?: boolean;
  onConsumeAutoStopAll?: () => void;
  onServiceAction: (platform: PlatformId, action: 'start' | 'stop' | 'restart') => Promise<void>;
  onStopAllManaged: () => Promise<void>;
  onSchedulerAction: (platform: PlatformId, action: string, payload?: Record<string, unknown>) => Promise<void>;
  onAccountAction: (account: AccountRecord, action: string, payload?: Record<string, unknown>) => Promise<void>;
  onPlatformAction: (platform: PlatformId, action: string, payload?: Record<string, unknown>) => Promise<void>;
  onProbeIps: () => Promise<void>;
  onOpenIpPanel: () => Promise<void>;
}

export function SchedulerPage({
  snapshot,
  busyKey,
  autoOpenStopAll,
  onConsumeAutoStopAll,
  onServiceAction,
  onStopAllManaged,
  onSchedulerAction,
  onAccountAction,
  onPlatformAction,
  onProbeIps,
  onOpenIpPanel,
}: SchedulerPageProps) {
  const [confirmStopAll, setConfirmStopAll] = useState(false);

  useEffect(() => {
    if (autoOpenStopAll) {
      setConfirmStopAll(true);
      onConsumeAutoStopAll?.();
    }
  }, [autoOpenStopAll, onConsumeAutoStopAll]);

  const claude = snapshot.platforms.claude;
  const gpt = snapshot.platforms.gpt;
  const antigravity = snapshot.platforms.antigravity;
  const claudeSched = claude.scheduler;
  const gptSched = gpt.scheduler;
  const agSched = antigravity.scheduler;
  const claudeSvc = claudeSched.service;
  const gptSvc = gptSched.service;
  const agSvc = agSched.service;

  const runningManagedList = snapshot.services.filter((s) => s.managed_by_hub && s.running);
  const pinnedSlot = Number(gptSched.settings.pinned_slot || gpt.accounts[0]?.slot || 1);

  return (
    <div className="space-y-6">
      {/* Header */}
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
            调度中心
          </h1>
          <p className="mt-0.5 text-[13px]" style={{ color: 'var(--text-muted)' }}>
            各平台调度引擎与代理服务完全独立控制；Claude 与 GPT / Codex 任何操作互不影响。
          </p>
        </div>

        <button
          type="button"
          disabled={busyKey === 'stop-all'}
          onClick={() => setConfirmStopAll(true)}
          className="hub-btn-danger"
        >
          <OctagonX size={14.5} aria-hidden="true" />
          一键停止全部受管调度服务
        </button>
      </header>

      {/* CLAUDE INDEPENDENT SCHEDULER */}
      <section aria-labelledby="sched-claude-title" className="hub-surface overflow-hidden">
        {/* Service Bar */}
        <div
          className="flex flex-col gap-3 border-b px-5 py-4 lg:flex-row lg:items-center lg:justify-between"
          style={{ borderColor: 'var(--border-subtle)', backgroundColor: 'var(--bg-subtle)' }}
        >
          <div className="flex items-start gap-3 min-w-0">
            <div
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[8px] border"
              style={{ backgroundColor: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <BrandIcon platform="claude" size={19} />
            </div>
            <div>
              <div className="flex shrink-0 flex-wrap items-center gap-2">
                <h2 id="sched-claude-title" className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                  Claude 调度引擎（CU + CCAM）
                </h2>
                <StatusBadge
                  status={claudeSvc?.running ? 'running' : 'stopped'}
                  label={claudeSvc?.running ? 'CU 服务运行中' : 'CU 服务已停止'}
                />
                {claudeSched.guard && (
                  <StatusBadge
                    status={
                      claudeSched.guard.status === 'fail'
                        ? 'exhausted'
                        : claudeSched.guard.status === 'warn'
                          ? 'warning'
                          : 'available'
                    }
                    label={claudeSched.guard.enabled ? claudeSched.guard.summary : '防封拦截已关闭'}
                  />
                )}
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                <span>端点 {claudeSvc?.endpoint || 'http://127.0.0.1:4317'}</span>
                <span>按账号固定 IP · 禁止换线</span>
                {claudeSvc?.pid && <span>PID {claudeSvc.pid}</span>}
                {claudeSvc?.uptime_seconds != null && <span>运行 {formatUptime(claudeSvc.uptime_seconds)}</span>}
                {claudeSvc?.memory_mb != null && <span>内存 {claudeSvc.memory_mb} MB</span>}
                <span>当前并发 {claudeSched.concurrency}</span>
              </div>
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={Boolean(claudeSvc?.running) || busyKey === 'service:claude'}
              onClick={() => onServiceAction('claude', 'start')}
              className={`${claudeSvc?.running ? 'hub-btn-secondary' : 'hub-btn-primary'} h-8 text-[12.5px]`}
            >
              <Play size={13} aria-hidden="true" />
              启动
            </button>
            <button
              type="button"
              disabled={!claudeSvc?.running || busyKey === 'service:claude'}
              onClick={() => onServiceAction('claude', 'stop')}
              className="hub-btn-secondary h-8 text-[12.5px]"
            >
              <Square size={12.5} aria-hidden="true" />
              停止
            </button>
            <button
              type="button"
              disabled={busyKey === 'service:claude'}
              onClick={() => onServiceAction('claude', 'restart')}
              className="hub-btn-secondary h-8 text-[12.5px]"
            >
              <RotateCw size={13} className={busyKey === 'service:claude' ? 'animate-spin' : ''} aria-hidden="true" />
              重启
            </button>
          </div>
        </div>

        {/* Claude Strategy & Live State */}
        <div className="grid grid-cols-1 gap-6 p-5 xl:grid-cols-12">
          {/* Left: Strategies */}
          <div className="space-y-5 xl:col-span-5">
            <div className="space-y-2.5">
              <div className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                CU 代理调度策略
              </div>
              <div className="space-y-2">
                {claudeSched.strategies.map((st) => {
                  const selected = claudeSched.current_strategy === st.id;
                  return (
                    <button
                      key={st.id}
                      type="button"
                      disabled={busyKey === 'scheduler:claude'}
                      onClick={() => onSchedulerAction('claude', 'set_strategy', { group: 'cu', strategy: st.id })}
                      className="flex w-full items-start gap-2.5 rounded-[8px] border px-3.5 py-2.5 text-left transition-colors duration-150"
                      style={{
                        borderColor: selected ? 'var(--border-strong)' : 'var(--border-subtle)',
                        backgroundColor: selected ? 'var(--bg-hover)' : 'transparent',
                      }}
                    >
                      <span
                        aria-hidden="true"
                        className="mt-1 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border-[1.5px]"
                        style={{ borderColor: selected ? 'var(--text-primary)' : 'var(--border-control)' }}
                      >
                        {selected && <span className="h-2 w-2 rounded-full" style={{ backgroundColor: 'var(--text-primary)' }} />}
                      </span>
                      <span className="min-w-0">
                        <span className="block text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                          {st.label}
                        </span>
                        <span className="mt-0.5 block text-[12px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                          {st.description}
                        </span>
                      </span>
                    </button>
                  );
                })}
              </div>

              <div className="space-y-2 pt-1">
                <div className="flex items-center justify-between text-[12.5px]">
                  <span style={{ color: 'var(--text-secondary)' }}>主号恢复后空闲自动回切</span>
                  <SwitchControl
                    label="主号恢复后空闲自动回切"
                    checked={Boolean(claudeSched.settings.return_to_preferred)}
                    loading={busyKey === 'scheduler:claude'}
                    onChange={(next) => onSchedulerAction('claude', 'update_settings', { return_to_preferred: next })}
                  />
                </div>
                <div className="flex items-center justify-between text-[12.5px]">
                  <span style={{ color: 'var(--text-secondary)' }}>后台自动刷新只读额度</span>
                  <SwitchControl
                    label="后台自动刷新只读额度"
                    checked={Boolean(claudeSched.settings.keep_usage_fresh)}
                    loading={busyKey === 'scheduler:claude'}
                    onChange={(next) => onSchedulerAction('claude', 'update_settings', { keep_usage_fresh: next })}
                  />
                </div>
              </div>
            </div>

            {/* CCAM CLI Strategy */}
            <div className="space-y-2.5 border-t pt-4" style={{ borderColor: 'var(--border-subtle)' }}>
              <div className="flex items-center justify-between">
                <label htmlFor="ccam-strategy-select" className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                  CCAM 终端选号策略
                </label>
                <div className="flex items-center gap-2 text-[12px]" style={{ color: 'var(--text-muted)' }}>
                  <span>满额自动切号</span>
                  <SwitchControl
                    label="CCAM 满额自动切号"
                    checked={Boolean(claudeSched.settings.ccam_auto_switch)}
                    loading={busyKey === 'scheduler:claude'}
                    onChange={(next) => onSchedulerAction('claude', 'update_settings', { ccam_auto_switch: next })}
                  />
                </div>
              </div>
              <select
                id="ccam-strategy-select"
                value={claudeSched.secondary_strategy || 'headroom'}
                disabled={busyKey === 'scheduler:claude'}
                onChange={(e) => onSchedulerAction('claude', 'set_strategy', { group: 'ccam', strategy: e.target.value })}
                className="hub-input w-full"
              >
                {(claudeSched.secondary_strategies || []).map((opt) => (
                  <option key={opt.id} value={opt.id}>
                    {opt.label}
                  </option>
                ))}
              </select>
              <p className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                {(claudeSched.secondary_strategies || []).find((s) => s.id === claudeSched.secondary_strategy)?.description}
              </p>

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  disabled={!claudeSvc?.running || busyKey === 'platform:claude:launch_cu_pool'}
                  onClick={() => onPlatformAction('claude', 'launch_cu_pool')}
                  className="hub-btn-secondary h-8 text-[12.5px]"
                  title="以 CU 并发负载均衡模式启动 Claude 终端（自动隔离非必要遥测并过防封守卫）"
                >
                  <Terminal size={13} aria-hidden="true" />
                  启动 CU 并发调度终端
                </button>
                <button
                  type="button"
                  disabled={busyKey === 'platform:claude:run_antiban_check'}
                  onClick={() => onPlatformAction('claude', 'run_antiban_check')}
                  className="hub-btn-ghost h-8 text-[12.5px]"
                >
                  <ShieldCheck size={13} aria-hidden="true" />
                  {busyKey === 'platform:claude:run_antiban_check' ? '检测中…' : '防封自检'}
                </button>
              </div>
            </div>

            {/* Claude Anti-Ban Guard */}
            {claudeSched.guard && (
              <div className="space-y-2.5 border-t pt-4" style={{ borderColor: 'var(--border-subtle)' }}>
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                    <ShieldCheck size={14} aria-hidden="true" />
                    防封号守卫与环境隔离
                  </span>
                  <SwitchControl
                    label="启动 Claude 终端前启用防封号前置检查"
                    checked={Boolean(claudeSched.guard.enabled)}
                    loading={busyKey === 'scheduler:claude'}
                    onChange={(next) => onSchedulerAction('claude', 'update_settings', { claude_guard_enabled: next })}
                  />
                </div>
                <p className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                  仅对 Claude 账号与 CU 并发终端生效：启动前校验代理/DNS/WebRTC，并为 Claude 进程单独隔离 en_US、公网 IPv6 与遥测（不改系统全局语言与 GPT/AGY）。
                </p>
                <div className="grid grid-cols-2 gap-1.5">
                  {claudeSched.guard.items.slice(0, 8).map((item) => (
                    <div
                      key={item.key}
                      className="flex items-center justify-between gap-2 rounded-[6px] border px-2 py-1 text-[11.5px]"
                      style={{ borderColor: 'var(--border-subtle)', backgroundColor: 'var(--bg-subtle)' }}
                      title={item.detail}
                    >
                      <span className="truncate" style={{ color: 'var(--text-secondary)' }}>{item.key}</span>
                      <span
                        className="shrink-0 font-mono-data font-medium"
                        style={{
                          color:
                            item.status === 'fail'
                              ? 'var(--status-err)'
                              : item.status === 'warn'
                                ? 'var(--status-warn)'
                                : 'var(--status-ok)',
                        }}
                      >
                        {item.status === 'ok' ? '正常' : item.status === 'warn' ? '提醒' : item.status === 'fail' ? '异常' : '信息'}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Right: Participating Accounts */}
          <div className="space-y-3 xl:col-span-7">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                参与调度账号与手动指定（{claude.summary.in_scheduler} 个已入池）
              </div>
              <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                当前工作：{claudeSched.active_accounts.length > 0 ? claudeSched.active_accounts.join(', ') : claudeSched.current_account || '空闲'}
              </div>
            </div>

            <div className="max-h-[340px] overflow-auto rounded-[8px] border" style={{ borderColor: 'var(--border-subtle)' }}>
              <table className="w-full min-w-[520px] border-collapse text-left">
                <thead className="sticky top-0 z-10">
                  <tr
                    className="border-b text-[12px] font-medium whitespace-nowrap"
                    style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)', backgroundColor: 'var(--bg-subtle)' }}
                  >
                    <th scope="col" className="px-3 py-2 whitespace-nowrap">账号</th>
                    <th scope="col" className="px-2.5 py-2 whitespace-nowrap">状态</th>
                    <th scope="col" className="px-2.5 py-2 whitespace-nowrap">优先级</th>
                    <th scope="col" className="px-2.5 py-2 whitespace-nowrap">自动调度</th>
                    <th scope="col" className="px-3 py-2 text-right whitespace-nowrap">控制</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {claude.accounts.map((acc) => (
                    <tr key={acc.id}>
                      <td className="px-3 py-2">
                        <div className="flex items-center gap-1.5">
                          <span className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                            {acc.name}
                          </span>
                          {acc.is_current && <span className="hub-tag-accent">当前</span>}
                        </div>
                        <div className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                          {acc.display_email}
                        </div>
                      </td>
                      <td className="px-2.5 py-2">
                        <StatusBadge status={acc.status} label={acc.status_label} />
                      </td>
                      <td className="px-2.5 py-2 font-mono-data text-[12px]" style={{ color: 'var(--text-secondary)' }}>
                        {acc.priority != null ? `#${acc.priority}` : '未入 CU'}
                      </td>
                      <td className="px-2.5 py-2">
                        {acc.capabilities.toggle_scheduler ? (
                          <SwitchControl
                            label={`切换 ${acc.name} 自动调度`}
                            checked={Boolean(acc.in_scheduler)}
                            loading={busyKey === `claude:${acc.id}:join_scheduler` || busyKey === `claude:${acc.id}:leave_scheduler`}
                            onChange={(next) => onAccountAction(acc, next ? 'join_scheduler' : 'leave_scheduler')}
                          />
                        ) : (
                          <span className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>仅 CCAM</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-right">
                        <div className="inline-flex items-center gap-1">
                          {acc.capabilities.toggle_enabled && (
                            <button
                              type="button"
                              onClick={() => onAccountAction(acc, acc.enabled ? 'disable' : 'enable')}
                              className="hub-btn-ghost h-7 px-2 text-[12px]"
                            >
                              {acc.enabled ? (
                                <>
                                  <Pause size={12} aria-hidden="true" />
                                  暂停
                                </>
                              ) : (
                                <>
                                  <Play size={12} aria-hidden="true" />
                                  恢复
                                </>
                              )}
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={!acc.capabilities.set_current}
                            onClick={() => onAccountAction(acc, 'set_current')}
                            className="hub-btn-secondary h-7 px-2.5 text-[12px]"
                          >
                            设为当前
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </section>

      {/* GPT / CODEX INDEPENDENT SCHEDULER */}
      <section aria-labelledby="sched-gpt-title" className="hub-surface overflow-hidden">
        <div
          className="flex flex-col gap-3 border-b px-5 py-4 lg:flex-row lg:items-center lg:justify-between"
          style={{ borderColor: 'var(--border-subtle)', backgroundColor: 'var(--bg-subtle)' }}
        >
          <div className="flex items-start gap-3 min-w-0">
            <div
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[8px] border"
              style={{ backgroundColor: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <BrandIcon platform="gpt" size={19} />
            </div>
            <div>
              <div className="flex shrink-0 flex-wrap items-center gap-2">
                <h2 id="sched-gpt-title" className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                  GPT / Codex 调度引擎（GCAM · GU / GUD）
                </h2>
                <StatusBadge
                  status={gptSvc?.running ? 'running' : 'stopped'}
                  label={gptSvc?.running ? 'Codex-LB 运行中' : 'Codex-LB 已停止'}
                />
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                <span>端点 {gptSvc?.endpoint || 'http://127.0.0.1:24553'}</span>
                {gptSvc?.pid && <span>PID {gptSvc.pid}</span>}
                <span>活跃终端 {gptSched.concurrency}</span>
                {Boolean(gptSched.settings.fixed_us) && (
                  <span className="inline-flex items-center gap-1" style={{ color: 'var(--text-primary)' }}>
                    <ShieldCheck size={12.5} style={{ color: 'var(--status-ok)' }} aria-hidden="true" />
                    固定 IP {gpt.egress?.ip || '未解析'}
                    {gpt.egress?.auth_ip_version ? `（登录 ${gpt.egress.auth_ip_version} · :17989）` : '（:17989）'}
                  </span>
                )}
              </div>
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={Boolean(gptSvc?.running) || busyKey === 'service:gpt'}
              onClick={() => onServiceAction('gpt', 'start')}
              className={`${gptSvc?.running ? 'hub-btn-secondary' : 'hub-btn-primary'} h-8 text-[12.5px]`}
            >
              <Play size={13} aria-hidden="true" />
              启动
            </button>
            <button
              type="button"
              disabled={!gptSvc?.running || busyKey === 'service:gpt'}
              onClick={() => onServiceAction('gpt', 'stop')}
              className="hub-btn-secondary h-8 text-[12.5px]"
            >
              <Square size={12.5} aria-hidden="true" />
              停止
            </button>
            <button
              type="button"
              disabled={busyKey === 'service:gpt'}
              onClick={() => onServiceAction('gpt', 'restart')}
              className="hub-btn-secondary h-8 text-[12.5px]"
            >
              <RotateCw size={13} className={busyKey === 'service:gpt' ? 'animate-spin' : ''} aria-hidden="true" />
              重启
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-6 p-5 xl:grid-cols-12">
          {/* Left: GPT Strategy */}
          <div className="space-y-4 xl:col-span-5">
            <div className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
              调度模式（完全兼容 gcam / gu / gud CLI）
            </div>
            <div className="space-y-2">
              {gptSched.strategies.map((st) => {
                const selected = gptSched.current_strategy === st.id;
                return (
                  <button
                    key={st.id}
                    type="button"
                    disabled={busyKey === 'scheduler:gpt'}
                    onClick={() =>
                      onSchedulerAction('gpt', 'set_strategy', {
                        strategy: st.id,
                        ...(st.id === 'pinned' ? { pinned_slot: pinnedSlot } : {}),
                      })
                    }
                    className="flex w-full items-start gap-2.5 rounded-[8px] border px-3.5 py-2.5 text-left transition-colors duration-150"
                    style={{
                      borderColor: selected ? 'var(--border-strong)' : 'var(--border-subtle)',
                      backgroundColor: selected ? 'var(--bg-hover)' : 'transparent',
                    }}
                  >
                    <span
                      aria-hidden="true"
                      className="mt-1 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border-[1.5px]"
                      style={{ borderColor: selected ? 'var(--text-primary)' : 'var(--border-control)' }}
                    >
                      {selected && <span className="h-2 w-2 rounded-full" style={{ backgroundColor: 'var(--text-primary)' }} />}
                    </span>
                    <span className="min-w-0">
                      <span className="block text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                        {st.label}
                      </span>
                      <span className="mt-0.5 block text-[12px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                        {st.description}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>

            {gptSched.current_strategy === 'pinned' && gpt.accounts.length > 0 && (
              <div className="flex items-center justify-between gap-3 pt-1">
                <label htmlFor="gpt-pinned-select" className="text-[12.5px]" style={{ color: 'var(--text-secondary)' }}>
                  锁定固定账号
                </label>
                <select
                  id="gpt-pinned-select"
                  value={pinnedSlot}
                  onChange={(e) =>
                    onSchedulerAction('gpt', 'set_strategy', {
                      strategy: 'pinned',
                      pinned_slot: Number(e.target.value),
                    })
                  }
                  className="hub-input w-[180px]"
                >
                  {gpt.accounts.map((a) => (
                    <option key={a.id} value={a.slot ?? a.id}>
                      #{a.slot} {a.name}（{a.status_label}）
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2 pt-2 border-t" style={{ borderColor: 'var(--border-subtle)' }}>
              <button
                type="button"
                onClick={() => onPlatformAction('gpt', 'launch_terminal', { mode: gptSched.current_strategy || 'gu', slot: pinnedSlot })}
                className="hub-btn-secondary h-8 text-[12.5px]"
              >
                <Terminal size={13} aria-hidden="true" />
                按当前模式启动 Codex 终端
              </button>
              <button
                type="button"
                disabled={busyKey === 'network:probe'}
                onClick={onProbeIps}
                className="hub-btn-ghost h-8 text-[12px]"
              >
                <Globe size={13} aria-hidden="true" />
                {busyKey === 'network:probe' ? '实测中…' : '实测出口 IP'}
              </button>
              <button
                type="button"
                onClick={onOpenIpPanel}
                className="hub-btn-ghost h-8 text-[12px]"
              >
                <ExternalLink size={13} aria-hidden="true" />
                IP 面板
              </button>
            </div>
          </div>

          {/* Right: GPT Pool Accounts */}
          <div className="space-y-3 xl:col-span-7">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                GPT 账号池成员（{gpt.summary.in_scheduler}/{gpt.summary.total} 参与调度）
              </div>
              <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                积分自动续费：{gptSched.settings.auto_redeem_credits ? '已开启' : '遵循原规则（关闭）'}
              </div>
            </div>

            <div className="overflow-x-auto rounded-[8px] border" style={{ borderColor: 'var(--border-subtle)' }}>
              <table className="w-full min-w-[500px] border-collapse text-left">
                <thead>
                  <tr
                    className="border-b text-[11.5px] font-medium"
                    style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)', backgroundColor: 'var(--bg-subtle)' }}
                  >
                    <th scope="col" className="px-3 py-2">账号</th>
                    <th scope="col" className="px-2.5 py-2">周剩余 / 积分</th>
                    <th scope="col" className="px-2.5 py-2">状态</th>
                    <th scope="col" className="px-2.5 py-2">参与调度</th>
                    <th scope="col" className="px-3 py-2 text-right">控制</th>
                  </tr>
                </thead>
                <tbody className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
                  {gpt.accounts.map((acc) => (
                    <tr key={acc.id} style={{ borderColor: 'var(--border-subtle)' }}>
                      <td className="px-3 py-2.5">
                        <div className="flex items-center gap-1.5">
                          <span className="font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                            #{acc.slot}
                          </span>
                          <span className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                            {acc.name}
                          </span>
                          {acc.is_current && <span className="hub-tag-accent">当前</span>}
                        </div>
                        <div className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                          {acc.display_email} · 活跃终端 {acc.active_sessions}
                        </div>
                      </td>
                      <td className="px-2.5 py-2.5 font-mono-data text-[12px]">
                        <div style={{ color: 'var(--text-primary)' }}>
                          周 {acc.weekly?.remaining_percent != null ? `${acc.weekly.remaining_percent}%` : '暂无'}
                        </div>
                        <div className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                          积分 {acc.credits_balance != null ? acc.credits_balance.toLocaleString('zh-CN') : '—'}
                        </div>
                      </td>
                      <td className="px-2.5 py-2.5">
                        <StatusBadge status={acc.status} label={acc.status_label} />
                      </td>
                      <td className="px-2.5 py-2.5">
                        <SwitchControl
                          label={`切换 GPT ${acc.name} 参与调度`}
                          checked={Boolean(acc.in_scheduler)}
                          loading={busyKey === `gpt:${acc.id}:join_scheduler` || busyKey === `gpt:${acc.id}:leave_scheduler`}
                          onChange={(next) => onAccountAction(acc, next ? 'join_scheduler' : 'leave_scheduler')}
                        />
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => onAccountAction(acc, acc.enabled && !acc.paused ? 'pause' : 'resume')}
                            className="hub-btn-ghost h-7 px-2 text-[12px]"
                          >
                            {acc.enabled && !acc.paused ? (
                              <>
                                <Pause size={12} aria-hidden="true" />
                                暂停
                              </>
                            ) : (
                              <>
                                <Play size={12} aria-hidden="true" />
                                恢复
                              </>
                            )}
                          </button>
                          <button
                            type="button"
                            onClick={() => onAccountAction(acc, 'set_current')}
                            className="hub-btn-secondary h-7 px-2.5 text-[12px]"
                          >
                            设为当前
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="space-y-1 text-[12px]" style={{ color: 'var(--text-muted)' }}>
              {gptSched.notes.map((n, i) => (
                <div key={i}>• {n}</div>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* ANTIGRAVITY INDEPENDENT CONCURRENT SCHEDULER */}
      <section aria-labelledby="sched-ag-title" className="hub-surface overflow-hidden">
        <div
          className="flex flex-col gap-3 border-b px-5 py-4 lg:flex-row lg:items-center lg:justify-between"
          style={{ borderColor: 'var(--border-subtle)', backgroundColor: 'var(--bg-subtle)' }}
        >
          <div className="flex items-start gap-3 min-w-0">
            <div
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[8px] border"
              style={{ backgroundColor: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
            >
              <BrandIcon platform="antigravity" size={19} />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 id="sched-ag-title" className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                  Antigravity 并发调度引擎（AGU / AGUD）
                </h2>
                <StatusBadge
                  status={agSvc?.running ? 'running' : 'stopped'}
                  label={agSvc?.running ? 'AGU 服务运行中' : 'AGU 服务已停止'}
                />
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                <span>端点 {agSvc?.endpoint || 'http://127.0.0.1:4319'}</span>
                {antigravity.egress?.ip && (
                  <span style={{ color: 'var(--text-primary)' }}>桌面代理 IP {antigravity.egress.ip}</span>
                )}
                {antigravity.egress?.cli_ip && (
                  <span>CLI 出口 {antigravity.egress.cli_ip}</span>
                )}
                {agSvc?.pid && <span>PID {agSvc.pid}</span>}
                {agSvc?.uptime_seconds != null && <span>运行 {formatUptime(agSvc.uptime_seconds)}</span>}
                {agSvc?.memory_mb != null && <span>内存 {agSvc.memory_mb} MB</span>}
                <span>当前并发 {agSched.concurrency}</span>
              </div>
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={Boolean(agSvc?.running) || busyKey === 'service:antigravity'}
              onClick={() => onServiceAction('antigravity', 'start')}
              className={`${agSvc?.running ? 'hub-btn-secondary' : 'hub-btn-primary'} h-8 text-[12.5px]`}
            >
              <Play size={13} aria-hidden="true" />
              启动
            </button>
            <button
              type="button"
              disabled={!agSvc?.running || busyKey === 'service:antigravity'}
              onClick={() => onServiceAction('antigravity', 'stop')}
              className="hub-btn-secondary h-8 text-[12.5px]"
            >
              <Square size={12.5} aria-hidden="true" />
              停止
            </button>
            <button
              type="button"
              disabled={busyKey === 'service:antigravity'}
              onClick={() => onServiceAction('antigravity', 'restart')}
              className="hub-btn-secondary h-8 text-[12.5px]"
            >
              <RotateCw size={13} className={busyKey === 'service:antigravity' ? 'animate-spin' : ''} aria-hidden="true" />
              重启
            </button>
          </div>
        </div>

        {antigravity.platform.status === 'active' && (
          <div className="grid grid-cols-1 gap-6 p-5 xl:grid-cols-12">
            <div className="space-y-4 xl:col-span-5">
              <div className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                并发调度策略（与 Claude / GPT 完全独立）
              </div>
              <div className="space-y-2">
                {agSched.strategies.map((st) => {
                  const selected = agSched.current_strategy === st.id;
                  return (
                    <button
                      key={st.id}
                      type="button"
                      disabled={busyKey === 'scheduler:antigravity'}
                      onClick={() => onSchedulerAction('antigravity', 'set_strategy', { strategy: st.id })}
                      className="flex w-full items-start gap-2.5 rounded-[8px] border px-3.5 py-2.5 text-left transition-colors duration-150"
                      style={{
                        borderColor: selected ? 'var(--border-strong)' : 'var(--border-subtle)',
                        backgroundColor: selected ? 'var(--bg-hover)' : 'transparent',
                      }}
                    >
                      <span
                        aria-hidden="true"
                        className="mt-1 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border-[1.5px]"
                        style={{ borderColor: selected ? 'var(--text-primary)' : 'var(--border-control)' }}
                      >
                        {selected && <span className="h-2 w-2 rounded-full" style={{ backgroundColor: 'var(--text-primary)' }} />}
                      </span>
                      <span className="min-w-0">
                        <span className="block text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                          {st.label}
                        </span>
                        <span className="mt-0.5 block text-[12px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                          {st.description}
                        </span>
                      </span>
                    </button>
                  );
                })}
              </div>

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => onPlatformAction('antigravity', 'launch_terminal', { concurrent: false })}
                  className="hub-btn-secondary h-8 text-[12.5px]"
                >
                  <Terminal size={13} aria-hidden="true" />
                  按当前策略启动 (agu)
                </button>
                <button
                  type="button"
                  onClick={() => onPlatformAction('antigravity', 'launch_terminal', { concurrent: true })}
                  className="hub-btn-secondary h-8 text-[12.5px]"
                >
                  <Terminal size={13} aria-hidden="true" />
                  并发负载均衡启动 (agud)
                </button>
                <button
                  type="button"
                  onClick={() => onPlatformAction('antigravity', 'launch_desktop_app')}
                  className="hub-btn-secondary h-8 text-[12.5px]"
                >
                  <Monitor size={13} aria-hidden="true" />
                  按当前策略启动桌面 APP (agu-app)
                </button>
              </div>

              <div className="space-y-1 text-[12px]" style={{ color: 'var(--text-muted)' }}>
                {agSched.notes.map((n, i) => (
                  <div key={i}>• {n}</div>
                ))}
              </div>
            </div>

            <div className="space-y-3 xl:col-span-7">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                  账号席位池（{antigravity.summary.in_scheduler}/{antigravity.summary.total} 参与调度）
                </div>
                <span className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                  当前工作：{agSched.active_accounts.length > 0 ? agSched.active_accounts.join(', ') : '空闲'}
                </span>
              </div>
              <div className="overflow-x-auto rounded-[8px] border" style={{ borderColor: 'var(--border-subtle)' }}>
                <table className="w-full min-w-[520px] border-collapse text-left">
                  <thead>
                    <tr
                      className="border-b text-[12px] font-medium"
                      style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)', backgroundColor: 'var(--bg-subtle)' }}
                    >
                      <th scope="col" className="px-3 py-2">席位 / 账号</th>
                      <th scope="col" className="px-3 py-2">周剩余</th>
                      <th scope="col" className="px-3 py-2">状态</th>
                      <th scope="col" className="px-3 py-2">参与池</th>
                      <th scope="col" className="px-3 py-2 text-right">控制</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {antigravity.accounts.map((acc) => (
                      <tr key={acc.id}>
                        <td className="px-3 py-2.5">
                          <div className="flex items-center gap-1.5">
                            <span className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                              {acc.name}
                            </span>
                            {acc.is_current && <span className="hub-tag-accent">当前</span>}
                          </div>
                          <div className="flex flex-wrap items-center gap-x-1.5 text-[12px]" style={{ color: 'var(--text-muted)' }}>
                            <span>{acc.display_email}</span>
                            <span className="whitespace-nowrap">· 并发 {acc.active_sessions}</span>
                          </div>
                        </td>
                        <td className="px-3 py-2.5 font-mono-data text-[12.5px] whitespace-nowrap" style={{ color: 'var(--text-secondary)' }}>
                          {acc.weekly?.known && acc.weekly.remaining_percent != null
                            ? `${Math.round(acc.weekly.remaining_percent)}%`
                            : '暂无数据'}
                        </td>
                        <td className="px-3 py-2.5">
                          <StatusBadge status={acc.status} label={acc.status_label} />
                        </td>
                        <td className="px-3 py-2.5">
                          <SwitchControl
                            label={`切换 ${acc.name} 是否参与调度池`}
                            checked={Boolean(acc.in_scheduler)}
                            loading={
                              busyKey === `antigravity:${acc.id}:join_scheduler` ||
                              busyKey === `antigravity:${acc.id}:leave_scheduler`
                            }
                            onChange={(next) => onAccountAction(acc, next ? 'join_scheduler' : 'leave_scheduler')}
                          />
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          <div className="inline-flex items-center gap-1.5">
                            {acc.status === 'logged_out' ? (
                              <button
                                type="button"
                                onClick={() => onAccountAction(acc, 'reauth')}
                                className="hub-btn-secondary h-7 px-2 text-[12px]"
                              >
                                去登录
                              </button>
                            ) : (
                              <>
                                <button
                                  type="button"
                                  onClick={() => onAccountAction(acc, acc.enabled ? 'disable' : 'enable')}
                                  className="hub-btn-ghost h-7 px-2 text-[12px]"
                                >
                                  {acc.enabled ? <Pause size={12.5} aria-hidden="true" /> : <Play size={12.5} aria-hidden="true" />}
                                  {acc.enabled ? '暂停' : '恢复'}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => onAccountAction(acc, 'set_current')}
                                  className="hub-btn-secondary h-7 px-2 text-[12px]"
                                >
                                  设为当前
                                </button>
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}
      </section>

      {/* Stop All Confirmation Modal */}
      <ConfirmDialog
        open={confirmStopAll}
        title="确认一键停止全部受管调度服务？"
        description={
          runningManagedList.length > 0
            ? '即将停止以下由本软件统一管理的本地调度服务：'
            : '当前受管调度服务均未处于运行状态，仍可执行安全复核。'
        }
        bullets={[
          ...(runningManagedList.length > 0
            ? runningManagedList.map((s) => `${s.name}（${s.endpoint || '本机服务'}${s.pid ? ` · PID ${s.pid}` : ''}）`)
            : ['Claude 调度服务 (CU) — 当前已停止', 'GPT / Codex 调度服务 (GCAM) — 当前已停止']),
          '说明：如 GPT 仍有活跃 Codex 终端，GCAM 会按原安全策略拒绝强制中断以保护正在进行的会话。',
        ]}
        footnote="不会停止或影响外部独立工作台、第三方 API 中转、固定 IP 代理 (Mihomo) 及现有账号登录状态。"
        confirmLabel="确认停止全部受管服务"
        danger
        loading={busyKey === 'stop-all'}
        onConfirm={async () => {
          await onStopAllManaged();
          setConfirmStopAll(false);
        }}
        onClose={() => setConfirmStopAll(false)}
      />
    </div>
  );
}
