import { useMemo, useState } from 'react';
import {
  AlertCircle,
  ArrowRight,
  ExternalLink,
  Globe,
  KeyRound,
  Monitor,
  Play,
  RefreshCw,
  Terminal,
} from 'lucide-react';
import type { AccountRecord, HubSnapshot, NavRoute, PlatformId } from '../types';
import {
  formatCredits,
  formatLocalDateTime,
  formatRelativeTime,
  formatResetCountdown,
  formatTimeWithSeconds,
} from '../utils/format';
import { BrandIcon } from '../components/BrandIcon';
import { QuotaBar } from '../components/QuotaBar';
import { StatusBadge } from '../components/StatusBadge';
import { SwitchControl } from '../components/SwitchControl';

interface OverviewPageProps {
  snapshot: HubSnapshot;
  busyKey: string | null;
  refreshing: boolean;
  onRefresh: () => void;
  onNavigate: (route: NavRoute) => void;
  onSelectAccount: (account: AccountRecord) => void;
  onAccountAction: (account: AccountRecord, action: string, payload?: Record<string, unknown>) => Promise<void>;
  onPlatformAction: (platform: PlatformId, action: string, payload?: Record<string, unknown>) => Promise<void>;
  onServiceToggle: (platform: PlatformId, targetRunning: boolean) => Promise<void>;
  onProbeIps: () => Promise<void>;
  onOpenIpPanel: () => Promise<void>;
}

export function OverviewPage({
  snapshot,
  busyKey,
  refreshing,
  onRefresh,
  onNavigate,
  onSelectAccount,
  onAccountAction,
  onPlatformAction,
  onServiceToggle,
  onProbeIps,
  onOpenIpPanel,
}: OverviewPageProps) {
  const [filter, setFilter] = useState<'all' | 'available' | 'claude' | 'gpt' | 'antigravity'>('all');

  const claude = snapshot.platforms.claude;
  const gpt = snapshot.platforms.gpt;
  const antigravity = snapshot.platforms.antigravity;

  const allAccounts = useMemo(() => {
    const merged = [
      ...(claude?.accounts || []),
      ...(gpt?.accounts || []),
      ...(antigravity?.accounts || []),
    ];
    const rank = (s: AccountRecord['status']) => {
      if (s === 'available') return 0;
      if (s === 'warning') return 1;
      if (s === 'limited') return 2;
      if (s === 'exhausted') return 3;
      if (s === 'paused' || s === 'disabled') return 4;
      if (s === 'expired') return 5;
      return 6;
    };
    return merged.sort((a, b) => rank(a.status) - rank(b.status) || Number(b.is_current) - Number(a.is_current));
  }, [claude, gpt, antigravity]);

  const filteredAccounts = useMemo(() => {
    return allAccounts.filter((a) => {
      if (filter === 'available') return a.status === 'available' || a.status === 'warning';
      if (filter === 'claude') return a.platform === 'claude';
      if (filter === 'gpt') return a.platform === 'gpt';
      if (filter === 'antigravity') return a.platform === 'antigravity';
      return true;
    });
  }, [allAccounts, filter]);

  const aurelisService = gpt?.services.find((s) => s.id === 'aurelis-personal');
  const claudeService = claude?.services.find((s) => s.managed_by_hub);
  const gptService = gpt?.services.find((s) => s.managed_by_hub);
  const agService = antigravity?.services.find((s) => s.managed_by_hub);
  const claudeIP = claude?.accounts.find(a => a.name === claude.summary.current_account)?.egress_ip;
  const gptEgress = gpt?.egress;
  const agEgress = antigravity?.egress;
  const lastProbe = snapshot.network?.last_probe;

  const strategyLabel = (platform: PlatformId): string => {
    const sched = snapshot.platforms[platform]?.scheduler;
    if (!sched?.current_strategy) return '待接入';
    const found = sched.strategies.find((s) => s.id === sched.current_strategy);
    return found ? found.label : sched.current_strategy;
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
            总览
          </h1>
          <p className="mt-0.5 text-[13px]" style={{ color: 'var(--text-muted)' }}>
            统一查看所有 AI 平台账号额度、运行服务与异常状态，常用操作可在此直接完成。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={refreshing}
            onClick={onRefresh}
            className="hub-btn-secondary"
          >
            <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} aria-hidden="true" />
            {refreshing ? '正在刷新…' : '刷新全部状态'}
          </button>
          <button
            type="button"
            onClick={() => onNavigate('scheduler')}
            className="hub-btn-primary"
          >
            进入调度中心
            <ArrowRight size={14} aria-hidden="true" />
          </button>
        </div>
      </header>

      {/* Compact Horizontal Operational Ledger (Hairline-divided strip, no nested cards) */}
      <section
        aria-label="全局状态摘要"
        className="hub-surface grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-6 divide-y sm:divide-y-0 sm:divide-x overflow-hidden"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <div className="px-4 py-3.5" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>账号总数</div>
          <div className="mt-1 font-mono-data text-[20px] font-semibold" style={{ color: 'var(--text-primary)' }}>
            {snapshot.overview.total_accounts}
          </div>
          <div className="mt-0.5 text-[11.5px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
            Claude {claude?.summary.total ?? 0} · GPT {gpt?.summary.total ?? 0} · AGY {antigravity?.summary.total ?? 0}
          </div>
        </div>

        <div className="px-4 py-3.5" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>可用账号</div>
          <div className="mt-1 font-mono-data text-[20px] font-semibold" style={{ color: 'var(--status-ok)' }}>
            {snapshot.overview.available_accounts}
          </div>
          <div className="mt-0.5 text-[11.5px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
            Claude {claude?.summary.available ?? 0} · GPT {gpt?.summary.available ?? 0} · AGY {antigravity?.summary.available ?? 0}
          </div>
        </div>

        <div className="px-4 py-3.5" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>运行中调度服务</div>
          <div className="mt-1 font-mono-data text-[20px] font-semibold" style={{ color: 'var(--text-primary)' }}>
            {snapshot.overview.running_managed_services}/{snapshot.overview.total_managed_services}
          </div>
          <div className="mt-0.5 text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
            含外部独立服务共 {snapshot.overview.running_services} 个
          </div>
        </div>

        <div className="px-4 py-3.5" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>活跃终端 / 并发</div>
          <div className="mt-1 font-mono-data text-[20px] font-semibold" style={{ color: 'var(--text-primary)' }}>
            {snapshot.overview.active_sessions}
          </div>
          <div className="mt-0.5 text-[11.5px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
            Claude {claude?.summary.active_sessions ?? 0} · GPT {gpt?.summary.active_sessions ?? 0} · AGY {antigravity?.summary.active_sessions ?? 0}
          </div>
        </div>

        <div className="px-4 py-3.5" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>最近一次调用</div>
          <div className="mt-1 font-mono-data text-[15px] font-semibold leading-[28px]" style={{ color: 'var(--text-primary)' }}>
            {formatRelativeTime(snapshot.overview.last_used_at)}
          </div>
          <div className="mt-0.5 text-[11.5px] font-mono-data" style={{ color: 'var(--text-muted)' }}>
            {formatLocalDateTime(snapshot.overview.last_used_at)}
          </div>
        </div>

        <div className="px-4 py-3.5" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>待处理异常</div>
          <div
            className="mt-1 font-mono-data text-[20px] font-semibold"
            style={{
              color:
                snapshot.overview.error_count > 0
                  ? 'var(--status-err)'
                  : snapshot.overview.warn_count > 0
                    ? 'var(--status-warn)'
                    : 'var(--status-ok)',
            }}
          >
            {snapshot.overview.error_count + snapshot.overview.warn_count}
          </div>
          <div className="mt-0.5 text-[11.5px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
            错误 {snapshot.overview.error_count} · 提醒 {snapshot.overview.warn_count}
          </div>
        </div>
      </section>

      {/* Platform Services & Quick Controls */}
      <section aria-labelledby="overview-platforms-heading" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 id="overview-platforms-heading" className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
              各平台调度服务与出口 IP
            </h2>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busyKey === 'network:probe'}
              onClick={onProbeIps}
              className="hub-btn-ghost h-8 text-[12px]"
            >
              <Globe size={13.5} className={busyKey === 'network:probe' ? 'animate-spin' : ''} aria-hidden="true" />
              {busyKey === 'network:probe' ? '实测出口 IP 中…' : '实测出口 IP'}
            </button>
            {snapshot.network?.panel_online && (
              <button
                type="button"
                onClick={onOpenIpPanel}
                className="hub-btn-ghost h-8 text-[12px]"
              >
                <ExternalLink size={13} aria-hidden="true" />
                固定 IP 面板
              </button>
            )}
          </div>
        </div>

        <div className="hub-surface divide-y overflow-hidden" style={{ borderColor: 'var(--border-subtle)' }}>
          {/* Claude Row */}
          <div className="flex flex-col gap-3 px-4 py-3.5 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex items-start gap-3 min-w-0">
              <div
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[8px] border"
                style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-subtle)' }}
              >
                <BrandIcon platform="claude" size={19} />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[14px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                    Claude
                  </span>
                  <StatusBadge
                    status={claudeService?.running ? 'running' : 'stopped'}
                    label={claudeService?.running ? `CU 运行中 · :${claudeService.port}` : 'CU 已停止'}
                  />
                  <span className="hub-tag font-mono-data">
                    {claudeIP ? `默认账号固定 IP ${claudeIP}` : '默认账号固定 IP 未确认'}
                  </span>
                  {claudeService?.pid && (
                    <span className="font-mono-data text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                      PID {claudeService.pid}
                    </span>
                  )}
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px]" style={{ color: 'var(--text-secondary)' }}>
                  <span>
                    当前默认：<strong className="font-medium" style={{ color: 'var(--text-primary)' }}>{claude?.summary.current_account || '未设置'}</strong>
                  </span>
                  {claude?.summary.recommended_account && (
                    <span>
                      推荐下个：<strong className="font-medium" style={{ color: 'var(--status-ok)' }}>{claude.summary.recommended_account}</strong>
                    </span>
                  )}
                  <span>策略：{strategyLabel('claude')}</span>
                  {claude?.scheduler.guard && (
                    <span
                      className="inline-flex items-center gap-1 text-[12px]"
                      style={{
                        color:
                          claude.scheduler.guard.status === 'fail'
                            ? 'var(--status-err)'
                            : claude.scheduler.guard.status === 'warn'
                              ? 'var(--status-warn)'
                              : 'var(--status-ok)',
                      }}
                    >
                      防封：{claude.scheduler.guard.summary}
                    </span>
                  )}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5 shrink-0">
              <button
                type="button"
                onClick={() => onNavigate('accounts/claude')}
                className="hub-btn-ghost"
              >
                管理账号 ({claude?.summary.total ?? 0})
              </button>
              <div className="flex items-center gap-2 sm:pl-2 sm:border-l" style={{ borderColor: 'var(--border-subtle)' }}>
                <span className="text-[12px]" style={{ color: 'var(--text-muted)' }}>调度服务</span>
                <SwitchControl
                  label="切换 Claude 调度服务开关"
                  checked={Boolean(claudeService?.running)}
                  loading={busyKey === 'service:claude'}
                  onChange={(next) => onServiceToggle('claude', next)}
                />
              </div>
            </div>
          </div>

          {/* GPT / Codex Row */}
          <div className="flex flex-col gap-3 px-4 py-3.5 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex items-start gap-3 min-w-0">
              <div
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[8px] border"
                style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-subtle)' }}
              >
                <BrandIcon platform="gpt" size={19} />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[14px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                    GPT / Codex
                  </span>
                  <StatusBadge
                    status={gptService?.running ? 'running' : 'stopped'}
                    label={gptService?.running ? `GCAM 运行中 · :${gptService.port}` : 'GCAM 已停止'}
                  />
                  {gptEgress?.ip ? (
                    <span
                      className="hub-tag font-mono-data"
                      title={`美国固定 IP 节点：${gptEgress.node || gptEgress.ip}（${gptEgress.proxy || ''}）`}
                    >
                      固定 IP {gptEgress.ip}
                      {gptEgress.auth_ip_version ? ` · 登录 ${gptEgress.auth_ip_version}` : ''}
                    </span>
                  ) : gpt?.summary.fixed_us ? (
                    <span className="hub-tag">美国固定 IP</span>
                  ) : null}
                  {gptService?.pid && (
                    <span className="font-mono-data text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                      PID {gptService.pid}
                    </span>
                  )}
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px]" style={{ color: 'var(--text-secondary)' }}>
                  <span className="whitespace-nowrap">
                    当前优先：<strong className="font-medium" style={{ color: 'var(--text-primary)' }}>{gpt?.summary.current_account || '暂无可用'}</strong>
                  </span>
                  <span className="whitespace-nowrap">模式：{strategyLabel('gpt')}</span>
                  {aurelisService && (
                    <span className="whitespace-nowrap">
                      AURELIS Personal：{aurelisService.running ? '运行中（独立）' : '未运行'}
                      {gptEgress?.aurelis_ip ? ` · IP ${gptEgress.aurelis_ip}` : ''}
                    </span>
                  )}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={() => onPlatformAction('gpt', 'launch_terminal')}
                className="hub-btn-ghost"
              >
                <Terminal size={13.5} aria-hidden="true" />
                启动 Codex
              </button>
              {aurelisService?.installed && (
                <button
                  type="button"
                  onClick={() => onPlatformAction('gpt', 'open_aurelis_personal')}
                  className="hub-btn-ghost"
                >
                  <ExternalLink size={13.5} aria-hidden="true" />
                  个人工作台
                </button>
              )}
              <button
                type="button"
                onClick={() => onNavigate('accounts/gpt')}
                className="hub-btn-ghost"
              >
                管理账号 ({gpt?.summary.total ?? 0})
              </button>
              <div className="flex items-center gap-2 sm:pl-2 sm:border-l" style={{ borderColor: 'var(--border-subtle)' }}>
                <span className="text-[12px]" style={{ color: 'var(--text-muted)' }}>调度服务</span>
                <SwitchControl
                  label="切换 GPT / Codex 调度服务开关"
                  checked={Boolean(gptService?.running)}
                  loading={busyKey === 'service:gpt'}
                  onChange={(next) => onServiceToggle('gpt', next)}
                />
              </div>
            </div>
          </div>

          {/* Antigravity Row */}
          <div className="flex flex-col gap-3 px-4 py-3.5 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex items-start gap-3 min-w-0">
              <div
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[8px] border"
                style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-subtle)' }}
              >
                <BrandIcon platform="antigravity" size={19} />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[14px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                    Antigravity
                  </span>
                  {antigravity?.platform.status === 'active' ? (
                    <StatusBadge
                      status={agService?.running ? 'running' : 'stopped'}
                      label={agService?.running ? `AGU 运行中 · :${agService.port}` : 'AGU 已停止'}
                    />
                  ) : (
                    <StatusBadge status="planned" label="待接入 · 适配层已预留" />
                  )}
                  {agEgress?.ip && (
                    <span className="hub-tag font-mono-data" title={`桌面代理 ${agEgress.proxy || ''}`}>
                      桌面代理 {agEgress.ip}
                    </span>
                  )}
                  {agEgress?.cli_ip && agEgress.cli_ip !== agEgress.ip && (
                    <span className="hub-tag font-mono-data" title="隔离 CLI 代理 http://127.0.0.1:17897">
                      CLI 出口 {agEgress.cli_ip}
                    </span>
                  )}
                  {agService?.pid && (
                    <span className="font-mono-data text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                      PID {agService.pid}
                    </span>
                  )}
                </div>
                {antigravity?.platform.status === 'active' ? (
                  <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px]" style={{ color: 'var(--text-secondary)' }}>
                    <span>
                      当前账号：<strong className="font-medium" style={{ color: 'var(--text-primary)' }}>{antigravity.summary.current_account || '未设置'}</strong>
                    </span>
                    {antigravity.summary.recommended_account && (
                      <span>
                        推荐席位：<strong className="font-medium" style={{ color: 'var(--status-ok)' }}>{antigravity.summary.recommended_account}</strong>
                      </span>
                    )}
                    <span>策略：{strategyLabel('antigravity')}</span>
                  </div>
                ) : (
                  <div className="mt-0.5 text-[12.5px]" style={{ color: 'var(--text-muted)' }}>
                    {antigravity?.platform.description}
                  </div>
                )}
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              {antigravity?.platform.status === 'active' && (
                <>
                  <button
                    type="button"
                    onClick={() => onPlatformAction('antigravity', 'launch_desktop_app')}
                    className="hub-btn-ghost"
                    title="按当前策略自动挑选最高额度席位并启动隔离 Antigravity 桌面端"
                  >
                    <Monitor size={13.5} aria-hidden="true" />
                    启动桌面 APP
                  </button>
                  <button
                    type="button"
                    onClick={() => onPlatformAction('antigravity', 'launch_terminal', { concurrent: true })}
                    className="hub-btn-ghost"
                  >
                    <Terminal size={13.5} aria-hidden="true" />
                    并发启动 AGY
                  </button>
                </>
              )}
              <button
                type="button"
                onClick={() => onNavigate('accounts/antigravity')}
                className="hub-btn-ghost shrink-0"
              >
                {antigravity?.platform.status === 'active'
                  ? `管理账号 (${antigravity.summary.total})`
                  : '查看扩展接口'}
              </button>
              {agService?.can_control && (
                <div className="flex items-center gap-2 sm:pl-2 sm:border-l" style={{ borderColor: 'var(--border-subtle)' }}>
                  <span className="text-[12px]" style={{ color: 'var(--text-muted)' }}>调度服务</span>
                  <SwitchControl
                    label="切换 Antigravity 并发调度服务开关"
                    checked={Boolean(agService.running)}
                    loading={busyKey === 'service:antigravity'}
                    onChange={(next) => onServiceToggle('antigravity', next)}
                  />
                </div>
              )}
            </div>
          </div>

          {/* On-Demand Live IP Probe Readout */}
          {lastProbe && (
            <div className="px-4 py-3 text-[12px]" style={{ backgroundColor: 'var(--bg-subtle)' }}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium" style={{ color: 'var(--text-primary)' }}>
                  最近实测出口 IP（只读公网回显 · {formatTimeWithSeconds(lastProbe.probed_at)}）
                </span>
                {lastProbe.gcam_network_consistent != null && (
                  <span style={{ color: lastProbe.gcam_network_consistent ? 'var(--status-ok)' : 'var(--status-err)' }}>
                    GCAM 与 Chrome 入口{lastProbe.gcam_network_consistent ? '一致' : '不一致'}
                  </span>
                )}
              </div>
              <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 font-mono-data text-[12px]" style={{ color: 'var(--text-secondary)' }}>
                {lastProbe.results.claude_main && (
                  <span>
                    系统代理探测：{lastProbe.results.claude_main.ok ? `${lastProbe.results.claude_main.ip} (${lastProbe.results.claude_main.version})` : '未确认'}
                  </span>
                )}
                {lastProbe.results.claude_company && (
                  <span>
                    公司代理探测：{lastProbe.results.claude_company.ok ? `${lastProbe.results.claude_company.ip} (${lastProbe.results.claude_company.version})` : '未确认'}
                  </span>
                )}
                {lastProbe.results.gpt_chat && (
                  <span>
                    GPT 聊天/API：{lastProbe.results.gpt_chat.ok ? `${lastProbe.results.gpt_chat.ip} (${lastProbe.results.gpt_chat.version})` : '未确认'}
                  </span>
                )}
                {lastProbe.results.gpt_auth && (
                  <span>
                    GPT 登录认证：{lastProbe.results.gpt_auth.ok ? `${lastProbe.results.gpt_auth.ip} (${lastProbe.results.gpt_auth.version})` : '未确认'}
                  </span>
                )}
                {lastProbe.results.antigravity && (
                  <span>
                    Antigravity 代理：{lastProbe.results.antigravity.ok ? `${lastProbe.results.antigravity.ip} (${lastProbe.results.antigravity.version})` : '未确认'}
                  </span>
                )}
              </div>
            </div>
          )}
        </div>
      </section>

      {/* Live Quotas Across Platforms */}
      <section aria-labelledby="overview-quotas-heading" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="overview-quotas-heading" className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
            全平台账号剩余额度
          </h2>
          <div
            className="inline-flex rounded-[7px] border p-0.5 text-[12px]"
            style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-subtle)' }}
            role="tablist"
            aria-label="按平台筛选账号额度"
          >
            {(
              [
                ['all', `全部 (${allAccounts.length})`],
                ['available', `可用 (${snapshot.overview.available_accounts})`],
                ['claude', `Claude (${claude?.accounts.length ?? 0})`],
                ['gpt', `GPT (${gpt?.accounts.length ?? 0})`],
                ['antigravity', `Antigravity (${antigravity?.accounts.length ?? 0})`],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={filter === key}
                onClick={() => setFilter(key)}
                className="rounded-[5px] px-2.5 py-1 font-medium transition-colors duration-150"
                style={{
                  backgroundColor: filter === key ? 'var(--bg-surface)' : 'transparent',
                  color: filter === key ? 'var(--text-primary)' : 'var(--text-muted)',
                }}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="hub-surface overflow-x-auto">
          <table className="w-full min-w-[880px] border-collapse text-left">
            <thead>
              <tr
                className="border-b text-[12px] font-medium whitespace-nowrap"
                style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)', backgroundColor: 'var(--bg-subtle)' }}
              >
                <th scope="col" className="px-4 py-2.5 whitespace-nowrap">平台 / 账号</th>
                <th scope="col" className="w-[140px] px-3 py-2.5 whitespace-nowrap">5 小时额度</th>
                <th scope="col" className="w-[140px] px-3 py-2.5 whitespace-nowrap">周额度</th>
                <th scope="col" className="w-[100px] px-3 py-2.5 whitespace-nowrap">积分余额</th>
                <th scope="col" className="w-[148px] px-3 py-2.5 whitespace-nowrap">预计重置</th>
                <th scope="col" className="w-[126px] px-3 py-2.5 whitespace-nowrap">状态</th>
                <th scope="col" className="w-[152px] px-4 py-2.5 text-right whitespace-nowrap">快捷操作</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {filteredAccounts.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-8 text-center text-[13px]" style={{ color: 'var(--text-muted)' }}>
                    当前筛选条件下没有匹配的账号。
                  </td>
                </tr>
              ) : (
                filteredAccounts.map((acc) => {
                  const nextReset = acc.five_hour?.resets_at || acc.weekly?.resets_at;
                  return (
                    <tr
                      key={`${acc.platform}:${acc.id}`}
                      onClick={() => onSelectAccount(acc)}
                      className="cursor-pointer transition-colors duration-100 hover:bg-[var(--bg-hover)]"
                    >
                      <td className="hub-cell px-4">
                        <div className="flex items-center gap-2.5">
                          <BrandIcon platform={acc.platform} size={16} />
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span className="font-medium text-[13.5px] whitespace-nowrap" style={{ color: 'var(--text-primary)' }}>
                                {acc.name}
                              </span>
                              {acc.is_current && <span className="hub-tag-accent">当前</span>}
                            </div>
                            <div className="text-[12px] flex flex-wrap items-center gap-x-1.5" style={{ color: 'var(--text-muted)' }}>
                              <span>{acc.display_email}</span>
                              {(acc.egress_ip || acc.egress_label) && (
                                <span
                                  className="font-mono-data"
                                  style={{ color: 'var(--text-secondary)' }}
                                  title={acc.egress_label || undefined}
                                >
                                  · {acc.egress_ip ? `IP ${acc.egress_ip}` : acc.egress_label}
                                </span>
                              )}
                              {acc.note && <span>· {acc.note}</span>}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="hub-cell px-3">
                        <QuotaBar window={acc.five_hour} compact />
                      </td>
                      <td className="hub-cell px-3">
                        <QuotaBar window={acc.weekly} compact />
                      </td>
                      <td className="hub-cell px-3 font-mono-data text-[13px] whitespace-nowrap" style={{ color: acc.credits_supported ? 'var(--text-primary)' : 'var(--text-muted)' }}>
                        {formatCredits(acc.credits_balance, acc.credits_supported)}
                      </td>
                      <td className="hub-cell px-3 text-[12px] tabular-nums whitespace-nowrap" style={{ color: 'var(--text-secondary)' }}>
                        {nextReset ? (
                          <div>
                            <div>{formatResetCountdown(nextReset)}</div>
                            <div className="text-[11.5px] font-mono-data" style={{ color: 'var(--text-muted)' }}>
                              {formatLocalDateTime(nextReset)}
                            </div>
                          </div>
                        ) : (
                          <span style={{ color: 'var(--text-muted)' }}>—</span>
                        )}
                      </td>
                      <td className="hub-cell px-3 whitespace-nowrap">
                        <StatusBadge status={acc.status} label={acc.status_label} />
                      </td>
                      <td className="hub-cell px-4 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                        <div className="inline-flex items-center gap-1">
                          {acc.status === 'expired' || acc.status === 'logged_out' ? (
                            <button
                              type="button"
                              onClick={() => onAccountAction(acc, 'reauth')}
                              className="hub-btn-ghost text-[12px]"
                            >
                              <KeyRound size={13} aria-hidden="true" />
                              重新授权
                            </button>
                          ) : (
                            <button
                              type="button"
                              disabled={busyKey === `${acc.platform}:${acc.id}:set_current`}
                              onClick={() => onAccountAction(acc, 'set_current')}
                              className="hub-btn-ghost text-[12px]"
                            >
                              设为当前
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => onSelectAccount(acc)}
                            className="hub-btn-ghost text-[12px]"
                          >
                            详情
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Recent Anomalies */}
      <section aria-labelledby="overview-alerts-heading" className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 id="overview-alerts-heading" className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
            最近出现的异常与提醒
          </h2>
          <button type="button" onClick={() => onNavigate('logs')} className="hub-btn-ghost text-[12.5px]">
            查看完整运行日志
            <ArrowRight size={13} aria-hidden="true" />
          </button>
        </div>

        <div className="hub-surface divide-y overflow-hidden" style={{ borderColor: 'var(--border-subtle)' }}>
          {snapshot.alerts.length === 0 ? (
            <div className="px-4 py-6 text-[13px]" style={{ color: 'var(--text-muted)' }}>
              所有平台与账号运行正常，当前无待处理异常。
            </div>
          ) : (
            snapshot.alerts.slice(0, 6).map((al) => {
              const color =
                al.severity === 'error'
                  ? 'var(--status-err)'
                  : al.severity === 'warn'
                    ? 'var(--status-warn)'
                    : 'var(--status-info)';
              return (
                <div
                  key={al.id}
                  className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <div className="flex items-start gap-2.5 min-w-0">
                    <AlertCircle size={15} className="mt-0.5 shrink-0" style={{ color }} aria-hidden="true" />
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>
                          {al.title}
                        </span>
                        {al.timestamp && (
                          <span className="font-mono-data text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                            {formatRelativeTime(al.timestamp)}
                          </span>
                        )}
                      </div>
                      <p className="mt-0.5 text-[12.5px]" style={{ color: 'var(--text-secondary)' }}>
                        {al.detail}
                      </p>
                    </div>
                  </div>

                  {al.action_type === 'start_service' && (
                    <button
                      type="button"
                      disabled={busyKey === `service:${al.platform}`}
                      onClick={() => onServiceToggle(al.platform, true)}
                      className="hub-btn-secondary h-8 shrink-0 text-[12px]"
                    >
                      <Play size={12.5} aria-hidden="true" />
                      {al.action_label || '启动服务'}
                    </button>
                  )}

                  {al.action_type === 'reauth' && al.account_id && (
                    <button
                      type="button"
                      onClick={() => {
                        const target = snapshot.platforms[al.platform]?.accounts.find((a) => a.id === al.account_id);
                        if (target) onAccountAction(target, 'reauth');
                      }}
                      className="hub-btn-secondary h-8 shrink-0 text-[12px]"
                    >
                      <KeyRound size={12.5} aria-hidden="true" />
                      {al.action_label || '重新授权'}
                    </button>
                  )}

                  {al.action_type === 'open_account' && al.account_id && (
                    <button
                      type="button"
                      onClick={() => {
                        const target = snapshot.platforms[al.platform]?.accounts.find((a) => a.id === al.account_id);
                        if (target) onSelectAccount(target);
                      }}
                      className="hub-btn-ghost h-8 shrink-0 text-[12px]"
                    >
                      {al.action_label || '查看详情'}
                    </button>
                  )}
                </div>
              );
            })
          )}
        </div>
      </section>
    </div>
  );
}
