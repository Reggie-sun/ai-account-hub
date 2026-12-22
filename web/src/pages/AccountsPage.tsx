import { useMemo, useState } from 'react';
import {
  ExternalLink,
  Globe,
  KeyRound,
  Monitor,
  MoreHorizontal,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Terminal,
  Trash2,
} from 'lucide-react';
import type { AccountRecord, PlatformSnapshot } from '../types';
import {
  formatCredits,
  formatLocalDateTime,
  formatResetCountdown,
} from '../utils/format';
import { BrandIcon } from '../components/BrandIcon';
import { QuotaBar } from '../components/QuotaBar';
import { StatusBadge } from '../components/StatusBadge';

interface AccountsPageProps {
  platform: PlatformSnapshot;
  busyKey: string | null;
  refreshing: boolean;
  onRefresh: () => void;
  onSelectAccount: (account: AccountRecord) => void;
  onAccountAction: (account: AccountRecord, action: string, payload?: Record<string, unknown>) => Promise<void>;
  onPlatformAction: (action: string, payload?: Record<string, unknown>) => Promise<void>;
  onRequestRemove: (account: AccountRecord) => void;
  onProbeIps: () => Promise<void>;
  onOpenIpPanel: () => Promise<void>;
}

export function AccountsPage({
  platform,
  busyKey,
  refreshing,
  onRefresh,
  onSelectAccount,
  onAccountAction,
  onPlatformAction,
  onRequestRemove,
  onProbeIps,
  onOpenIpPanel,
}: AccountsPageProps) {
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [addMenuOpen, setAddMenuOpen] = useState(false);

  const pid = platform.platform.id;
  const accounts = platform.accounts;

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return accounts.filter((a) => {
      if (statusFilter === 'available' && a.status !== 'available' && a.status !== 'warning') return false;
      if (statusFilter === 'exhausted' && a.status !== 'exhausted' && a.status !== 'limited') return false;
      if (statusFilter === 'auth' && a.status !== 'expired' && a.status !== 'logged_out') return false;
      if (statusFilter === 'disabled' && a.status !== 'disabled' && a.status !== 'paused') return false;
      if (q) {
        const hay = `${a.slot ?? ''} ${a.name} ${a.alias} ${a.display_email} ${a.note} ${a.plan || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [accounts, search, statusFilter]);

  const aurelisService = platform.services.find((s) => s.id === 'aurelis-personal');
  const managedService = platform.services.find((s) => s.managed_by_hub);

  return (
    <div className="space-y-5" onClick={() => { if (openMenuId) setOpenMenuId(null); if (addMenuOpen) setAddMenuOpen(false); }}>
      {/* Header */}
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div
            className="flex h-9 w-9 items-center justify-center rounded-[9px] border"
            style={{ backgroundColor: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <BrandIcon platform={pid} size={20} />
          </div>
          <div>
            <h1 className="text-[20px] font-semibold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {platform.platform.name} 账号管理
            </h1>
            <p className="text-[12.5px]" style={{ color: 'var(--text-muted)' }}>
              共 {platform.summary.total} 个账号，当前可用 {platform.summary.available} 个，参与自动调度 {platform.summary.in_scheduler} 个。
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={refreshing}
            onClick={onRefresh}
            className="hub-btn-secondary"
          >
            <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} aria-hidden="true" />
            刷新只读状态
          </button>

          {pid === 'claude' ? (
            <div className="relative" onClick={(e) => e.stopPropagation()}>
              <button
                type="button"
                onClick={() => setAddMenuOpen((v) => !v)}
                className="hub-btn-primary"
                aria-expanded={addMenuOpen}
              >
                <Plus size={14} aria-hidden="true" />
                添加账号
              </button>
              {addMenuOpen && (
                <div
                  className="absolute right-0 mt-1.5 w-[220px] rounded-[9px] border p-1.5 z-30"
                  style={{
                    backgroundColor: 'var(--bg-surface)',
                    borderColor: 'var(--border-strong)',
                    boxShadow: 'var(--shadow-popover)',
                  }}
                >
                  <button
                    type="button"
                    onClick={() => {
                      setAddMenuOpen(false);
                      onPlatformAction('add_account', { target: 'ccam' });
                    }}
                    className="flex w-full flex-col items-start rounded-[6px] px-2.5 py-2 text-left transition-colors hover:bg-[var(--bg-hover)]"
                  >
                    <span className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                      通过 CCAM 添加账号
                    </span>
                    <span className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                      创建独立配置目录并打开官方登录
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setAddMenuOpen(false);
                      onPlatformAction('add_account', { target: 'cu' });
                    }}
                    className="flex w-full flex-col items-start rounded-[6px] px-2.5 py-2 text-left transition-colors hover:bg-[var(--bg-hover)]"
                  >
                    <span className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                      添加到 CU 调度池
                    </span>
                    <span className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                      运行 cu add-account 绑定代理轮换
                    </span>
                  </button>
                </div>
              )}
            </div>
          ) : (
            <button
              type="button"
              onClick={() => onPlatformAction('add_account')}
              className="hub-btn-primary"
            >
              <Plus size={14} aria-hidden="true" />
              添加账号
            </button>
          )}
        </div>
      </header>

      {/* Platform-Specific Authentic Info Strip (with Live Egress IP) */}
      <div
        className="hub-surface flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-[12.5px]"
        style={{ backgroundColor: 'var(--bg-subtle)' }}
      >
        {pid === 'claude' ? (
          <>
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5" style={{ color: 'var(--text-secondary)' }}>
              <span className="inline-flex items-center gap-1.5">
                <Globe size={14} style={{ color: 'var(--text-muted)' }} aria-hidden="true" />
                每个账号固定一个 IP，验证失败时停止连接
              </span>
              <span>
                默认账号：<strong className="font-medium" style={{ color: 'var(--text-primary)' }}>{platform.summary.current_account || '未设置'}</strong>
              </span>
              <span>
                推荐下个：<strong className="font-medium" style={{ color: 'var(--status-ok)' }}>{platform.summary.recommended_account || '暂无'}</strong>
              </span>
              {platform.scheduler.guard && (
                <span
                  className="inline-flex items-center gap-1 rounded-[5px] border px-2 py-0.5 text-[11.5px]"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    color:
                      platform.scheduler.guard.status === 'fail'
                        ? 'var(--status-err)'
                        : platform.scheduler.guard.status === 'warn'
                          ? 'var(--status-warn)'
                          : 'var(--status-ok)',
                  }}
                  title={platform.scheduler.guard.summary}
                >
                  <ShieldCheck size={12} aria-hidden="true" />
                  {platform.scheduler.guard.enabled
                    ? platform.scheduler.guard.status === 'fail'
                      ? '防封拦截中'
                      : platform.scheduler.guard.status === 'warn'
                        ? '防封已开启 · 环境提醒'
                        : '防封已守护'
                    : '防封前置已关闭'}
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                disabled={busyKey === 'platform:claude:run_antiban_check'}
                onClick={() => onPlatformAction('run_antiban_check')}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <ShieldCheck size={12.5} aria-hidden="true" />
                {busyKey === 'platform:claude:run_antiban_check' ? '检测中…' : '防封自检'}
              </button>
              <button
                type="button"
                disabled={busyKey === 'platform:claude:launch_cu_pool'}
                onClick={() => onPlatformAction('launch_cu_pool')}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
                title="按 CU 并发调度自动轮换池启动 Claude 终端（含防封守卫）"
              >
                <Terminal size={12.5} aria-hidden="true" />
                CU 并发终端
              </button>
              <button
                type="button"
                disabled={busyKey === 'network:probe'}
                onClick={onProbeIps}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <Globe size={12.5} aria-hidden="true" />
                {busyKey === 'network:probe' ? '实测中…' : '实测 IP'}
              </button>
              <button
                type="button"
                onClick={onOpenIpPanel}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <ExternalLink size={12.5} aria-hidden="true" />
                IP 面板
              </button>
              {managedService?.running && (
                <button
                  type="button"
                  onClick={() => onPlatformAction('open_cu_dashboard')}
                  className="hub-btn-ghost h-7 px-2 text-[12px]"
                >
                  <ExternalLink size={12.5} aria-hidden="true" />
                  CU 原生面板
                </button>
              )}
            </div>
          </>
        ) : pid === 'antigravity' ? (
          <>
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5" style={{ color: 'var(--text-secondary)' }}>
              <span className="inline-flex items-center gap-1.5">
                <Globe size={14} style={{ color: 'var(--text-muted)' }} aria-hidden="true" />
                桌面代理 IP：
                <strong className="font-mono-data font-medium" style={{ color: 'var(--text-primary)' }}>
                  {platform.egress?.ip || '未知'}
                </strong>
                <span style={{ color: 'var(--text-muted)' }}> (:17988)</span>
              </span>
              {platform.egress?.cli_ip && (
                <span>
                  隔离 CLI 出口 IP：
                  <strong className="font-mono-data font-medium" style={{ color: 'var(--text-primary)' }}>
                    {platform.egress.cli_ip}
                  </strong>
                  <span style={{ color: 'var(--text-muted)' }}> (:17897)</span>
                </span>
              )}
              <span>
                当前账号：<strong className="font-medium" style={{ color: 'var(--text-primary)' }}>{platform.summary.current_account || '未设置'}</strong>
              </span>
              {platform.summary.recommended_account && (
                <span>
                  推荐席位：<strong className="font-medium" style={{ color: 'var(--status-ok)' }}>{platform.summary.recommended_account}</strong>
                </span>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={busyKey === 'network:probe'}
                onClick={onProbeIps}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <Globe size={12.5} aria-hidden="true" />
                {busyKey === 'network:probe' ? '实测中…' : '实测 IP'}
              </button>
              <button
                type="button"
                onClick={onOpenIpPanel}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <ExternalLink size={12.5} aria-hidden="true" />
                IP 面板
              </button>
              <button
                type="button"
                onClick={() => onPlatformAction('launch_desktop_app')}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
                title="按当前调度策略自动选席位并启动隔离 Antigravity 桌面端"
              >
                <Monitor size={12.5} aria-hidden="true" />
                启动桌面 APP
              </button>
              <button
                type="button"
                onClick={() => onPlatformAction('launch_terminal')}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <Terminal size={12.5} aria-hidden="true" />
                启动当前 AGY
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5" style={{ color: 'var(--text-secondary)' }}>
              <span className="inline-flex items-center gap-1.5">
                <ShieldCheck size={14} style={{ color: platform.summary.fixed_us ? 'var(--status-ok)' : 'var(--text-muted)' }} aria-hidden="true" />
                固定出口 IP：
                <strong className="font-mono-data font-medium" style={{ color: 'var(--text-primary)' }}>
                  {platform.egress?.ip || '未解析'}
                </strong>
                {platform.egress?.auth_ip_version && (
                  <span style={{ color: 'var(--text-muted)' }}>
                    (登录 {platform.egress.auth_ip_version} / API IPv4 · :17989)
                  </span>
                )}
              </span>
              {platform.egress?.aurelis_ip && (
                <span>
                  AURELIS Personal IP：
                  <strong className="font-mono-data font-medium" style={{ color: 'var(--text-primary)' }}>
                    {platform.egress.aurelis_ip}
                  </strong>
                  <span style={{ color: 'var(--text-muted)' }}> ({aurelisService?.running ? '运行中' : '未运行'})</span>
                </span>
              )}
              <span>
                Codex-LB：{managedService?.running ? '运行中 (:24553)' : '已停止'}
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={busyKey === 'network:probe'}
                onClick={onProbeIps}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <Globe size={12.5} aria-hidden="true" />
                {busyKey === 'network:probe' ? '实测中…' : '实测 IP'}
              </button>
              <button
                type="button"
                onClick={onOpenIpPanel}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <ExternalLink size={12.5} aria-hidden="true" />
                固定 IP 面板
              </button>
              <button
                type="button"
                onClick={() => onPlatformAction('open_dashboard')}
                className="hub-btn-ghost h-7 px-2 text-[12px]"
              >
                <ExternalLink size={12.5} aria-hidden="true" />
                Codex-LB 后台
              </button>
              {aurelisService?.installed && (
                <button
                  type="button"
                  onClick={() => onPlatformAction('open_aurelis_personal')}
                  className="hub-btn-ghost h-7 px-2 text-[12px]"
                >
                  <ExternalLink size={12.5} aria-hidden="true" />
                  AURELIS 个人工作台
                </button>
              )}
            </div>
          </>
        )}
      </div>

      {/* Filter Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="relative w-full sm:w-[260px]">
          <Search
            size={14}
            aria-hidden="true"
            className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2"
            style={{ color: 'var(--text-muted)' }}
          />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索编号、名称、邮箱或备注…"
            aria-label="搜索账号"
            className="hub-input w-full pl-8"
          />
        </div>

        <div
          className="inline-flex flex-wrap rounded-[7px] border p-0.5 text-[12px]"
          style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-subtle)' }}
          role="tablist"
          aria-label="按状态筛选账号"
        >
          {(
            [
              ['all', '全部'],
              ['available', '可用'],
              ['exhausted', '额度耗尽/限流'],
              ['auth', '需登录授权'],
              ['disabled', '已停用/暂停'],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={statusFilter === key}
              onClick={() => setStatusFilter(key)}
              className="rounded-[5px] px-2.5 py-1 font-medium transition-colors duration-150"
              style={{
                backgroundColor: statusFilter === key ? 'var(--bg-surface)' : 'transparent',
                color: statusFilter === key ? 'var(--text-primary)' : 'var(--text-muted)',
              }}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* Unified 9-Column Accounts Table */}
      <div className="hub-surface overflow-x-auto">
        <table className="w-full min-w-[1040px] border-collapse text-left">
          <thead>
            <tr
              className="border-b text-[12px] font-medium whitespace-nowrap"
              style={{
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-muted)',
                backgroundColor: 'var(--bg-subtle)',
              }}
            >
              <th scope="col" className="w-[88px] min-w-[88px] px-3.5 py-2.5 whitespace-nowrap">账号编号</th>
              <th scope="col" className="px-3 py-2.5 whitespace-nowrap">账号名称</th>
              <th scope="col" className="w-[116px] px-3 py-2.5 whitespace-nowrap">套餐</th>
              <th scope="col" className="w-[140px] px-3 py-2.5 whitespace-nowrap">5 小时额度</th>
              <th scope="col" className="w-[140px] px-3 py-2.5 whitespace-nowrap">周额度</th>
              <th scope="col" className="w-[100px] px-3 py-2.5 whitespace-nowrap">积分余额</th>
              <th scope="col" className="w-[150px] px-3 py-2.5 whitespace-nowrap">重置时间</th>
              <th scope="col" className="w-[130px] px-3 py-2.5 whitespace-nowrap">运行状态</th>
              <th scope="col" className="w-[164px] px-3.5 py-2.5 text-right whitespace-nowrap">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={9} className="px-4 py-10 text-center text-[13px]" style={{ color: 'var(--text-muted)' }}>
                  {accounts.length === 0
                    ? `暂无已登记的 ${platform.platform.name} 账号，点击右上角「添加账号」完成官方授权登录。`
                    : '没有符合搜索或筛选条件的账号。'}
                </td>
              </tr>
            ) : (
              filtered.map((acc) => {
                const nextReset = acc.five_hour?.resets_at || acc.weekly?.resets_at;
                const menuOpen = openMenuId === acc.id;
                const isSettingCurrent = busyKey === `${acc.platform}:${acc.id}:set_current`;
                return (
                  <tr
                    key={acc.id}
                    onClick={() => onSelectAccount(acc)}
                    className="cursor-pointer transition-colors duration-100 hover:bg-[var(--bg-hover)]"
                  >
                    {/* 账号编号 */}
                    <td className="hub-cell px-3.5 font-mono-data text-[13px] whitespace-nowrap" style={{ color: 'var(--text-secondary)' }}>
                      {acc.slot != null ? `#${acc.slot}` : '—'}
                    </td>

                    {/* 账号名称 */}
                    <td className="hub-cell px-3 min-w-[196px]">
                      <div className="flex items-center gap-1.5 whitespace-nowrap">
                        <span className="font-medium text-[13.5px]" style={{ color: 'var(--text-primary)' }}>
                          {acc.name}
                        </span>
                        {acc.is_current && <span className="hub-tag-accent">当前</span>}
                        {acc.in_scheduler && acc.enabled && <span className="hub-tag">调度中</span>}
                      </div>
                      <div className="mt-0.5 text-[12px]" style={{ color: 'var(--text-muted)' }}>
                        <span>{acc.display_email}</span>
                        {acc.note && <span style={{ color: 'var(--text-secondary)' }}> · {acc.note}</span>}
                      </div>
                      {(acc.egress_ip || acc.egress_label) && (
                        <div
                          className="mt-0.5 font-mono-data text-[12px]"
                          style={{ color: 'var(--text-secondary)' }}
                          title={acc.egress_label || undefined}
                        >
                          {acc.egress_ip ? `${pid === "claude" ? "固定 IP" : "IP"} ${acc.egress_ip}` : acc.egress_label}
                        </div>
                      )}
                    </td>

                    {/* 套餐 */}
                    <td className="hub-cell px-3 text-[12.5px] whitespace-nowrap" style={{ color: 'var(--text-secondary)' }}>
                      {acc.plan || '—'}
                    </td>

                    {/* 5小时额度 */}
                    <td className="hub-cell px-3">
                      <QuotaBar window={acc.five_hour} compact />
                    </td>

                    {/* 周额度 */}
                    <td className="hub-cell px-3">
                      <QuotaBar window={acc.weekly} compact />
                    </td>

                    {/* 积分余额 */}
                    <td
                      className="hub-cell px-3 font-mono-data text-[13px] whitespace-nowrap"
                      style={{ color: acc.credits_supported ? 'var(--text-primary)' : 'var(--text-muted)' }}
                    >
                      {formatCredits(acc.credits_balance, acc.credits_supported)}
                    </td>

                    {/* 重置时间 */}
                    <td className="hub-cell px-3 text-[12px] tabular-nums whitespace-nowrap">
                      {nextReset ? (
                        <div>
                          <div style={{ color: 'var(--text-primary)' }}>{formatResetCountdown(nextReset)}</div>
                          <div className="font-mono-data text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                            {formatLocalDateTime(nextReset)}
                          </div>
                        </div>
                      ) : (
                        <span style={{ color: 'var(--text-muted)' }}>暂无数据</span>
                      )}
                      {acc.updated_at && (
                        <div className="mt-0.5 text-[11.5px] font-mono-data" style={{ color: 'var(--text-muted)' }}>
                          更新 {formatLocalDateTime(acc.updated_at)}
                        </div>
                      )}
                    </td>

                    {/* 运行状态 */}
                    <td className="hub-cell px-3 whitespace-nowrap">
                      <StatusBadge status={acc.status} label={acc.status_label} />
                      {acc.active_sessions > 0 && (
                        <div className="mt-1 font-mono-data text-[11.5px]" style={{ color: 'var(--status-ok)' }}>
                          {acc.active_sessions} 个活跃会话
                        </div>
                      )}
                      {acc.error_reason && (acc.status === 'unknown' || acc.status === 'expired' || (acc.status === 'logged_out' && acc.status_label !== '待登录授权')) && (
                        <div
                          className="mt-1 max-w-[230px] truncate text-[11.5px]"
                          style={{ color: acc.status === 'expired' ? 'var(--status-err)' : 'var(--status-warn)' }}
                          title={acc.error_reason}
                        >
                          {acc.error_reason}
                        </div>
                      )}
                    </td>

                    {/* 操作 */}
                    <td className="hub-cell px-3.5 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                      <div className="relative inline-flex items-center justify-end gap-1">
                        {acc.status === 'expired' || acc.status === 'logged_out' ? (
                          <button
                            type="button"
                            onClick={() => onAccountAction(acc, 'reauth')}
                            className="hub-btn-secondary h-7 px-2.5 text-[12px]"
                          >
                            重新授权
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={!acc.capabilities.set_current || isSettingCurrent}
                            onClick={() => onAccountAction(acc, 'set_current')}
                            className="hub-btn-secondary h-7 px-2.5 text-[12px]"
                          >
                            {isSettingCurrent ? '切换中…' : '设为当前'}
                          </button>
                        )}

                        <button
                          type="button"
                          aria-label={`更多 ${acc.name} 操作`}
                          aria-expanded={menuOpen}
                          onClick={() => setOpenMenuId(menuOpen ? null : acc.id)}
                          className="hub-icon-btn"
                        >
                          <MoreHorizontal size={16} aria-hidden="true" />
                        </button>

                        {menuOpen && (
                          <div
                            role="menu"
                            className="absolute right-0 top-8 z-30 w-[184px] rounded-[9px] border p-1 text-left"
                            style={{
                              backgroundColor: 'var(--bg-surface)',
                              borderColor: 'var(--border-strong)',
                              boxShadow: 'var(--shadow-popover)',
                            }}
                          >
                            <button
                              type="button"
                              role="menuitem"
                              onClick={() => {
                                setOpenMenuId(null);
                                onSelectAccount(acc);
                              }}
                              className="flex w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-[12.5px] hover:bg-[var(--bg-hover)]"
                              style={{ color: 'var(--text-primary)' }}
                            >
                              查看额度与备注
                            </button>
                            <button
                              type="button"
                              role="menuitem"
                              disabled={!acc.capabilities.refresh}
                              onClick={() => {
                                setOpenMenuId(null);
                                onAccountAction(acc, 'refresh');
                              }}
                              className="flex w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-[12.5px] hover:bg-[var(--bg-hover)]"
                              style={{ color: 'var(--text-primary)' }}
                            >
                              <RefreshCw size={13} aria-hidden="true" />
                              刷新只读状态
                            </button>
                            <button
                              type="button"
                              role="menuitem"
                              disabled={!acc.capabilities.open_terminal}
                              onClick={() => {
                                setOpenMenuId(null);
                                onAccountAction(acc, 'open_terminal');
                              }}
                              className="flex w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-[12.5px] hover:bg-[var(--bg-hover)]"
                              style={{ color: 'var(--text-primary)' }}
                            >
                              <Terminal size={13} aria-hidden="true" />
                              用此账号打开终端
                            </button>
                            {acc.capabilities.open_desktop_app && (
                              <button
                                type="button"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null);
                                  onAccountAction(acc, 'open_desktop_app');
                                }}
                                className="flex w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-[12.5px] hover:bg-[var(--bg-hover)]"
                                style={{ color: 'var(--text-primary)' }}
                              >
                                <Monitor size={13} aria-hidden="true" />
                                用此账号启动桌面 APP
                              </button>
                            )}
                            <button
                              type="button"
                              role="menuitem"
                              disabled={!acc.capabilities.reauth}
                              onClick={() => {
                                setOpenMenuId(null);
                                onAccountAction(acc, 'reauth');
                              }}
                              className="flex w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-[12.5px] hover:bg-[var(--bg-hover)]"
                              style={{ color: 'var(--text-primary)' }}
                            >
                              <KeyRound size={13} aria-hidden="true" />
                              登录 / 重新授权
                            </button>

                            <div className="my-1 border-t" style={{ borderColor: 'var(--border-subtle)' }} />

                            <button
                              type="button"
                              role="menuitem"
                              disabled={!acc.capabilities.toggle_scheduler}
                              onClick={() => {
                                setOpenMenuId(null);
                                onAccountAction(acc, acc.in_scheduler ? 'leave_scheduler' : 'join_scheduler');
                              }}
                              className="flex w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-[12.5px] hover:bg-[var(--bg-hover)]"
                              style={{ color: 'var(--text-primary)' }}
                            >
                              {acc.in_scheduler ? '退出自动调度' : '加入自动调度'}
                            </button>

                            <button
                              type="button"
                              role="menuitem"
                              disabled={!acc.capabilities.toggle_enabled}
                              onClick={() => {
                                setOpenMenuId(null);
                                onAccountAction(
                                  acc,
                                  acc.enabled && !acc.paused
                                    ? pid === 'gpt'
                                      ? 'pause'
                                      : 'disable'
                                    : pid === 'gpt'
                                      ? 'resume'
                                      : 'enable',
                                );
                              }}
                              className="flex w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-[12.5px] hover:bg-[var(--bg-hover)]"
                              style={{ color: 'var(--text-primary)' }}
                            >
                              {acc.enabled && !acc.paused ? (
                                <>
                                  <Pause size={13} aria-hidden="true" />
                                  停用 / 暂停账号
                                </>
                              ) : (
                                <>
                                  <Play size={13} aria-hidden="true" />
                                  启用 / 恢复账号
                                </>
                              )}
                            </button>

                            <div className="my-1 border-t" style={{ borderColor: 'var(--border-subtle)' }} />

                            <button
                              type="button"
                              role="menuitem"
                              disabled={!acc.capabilities.remove}
                              onClick={() => {
                                setOpenMenuId(null);
                                onRequestRemove(acc);
                              }}
                              className="flex w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-[12.5px] hover:bg-[var(--status-err-bg)]"
                              style={{ color: 'var(--status-err)' }}
                            >
                              <Trash2 size={13} aria-hidden="true" />
                              移除账号…
                            </button>
                          </div>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      <p className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
        点击任意账号行可展开右侧详情面板查看完整额度窗口、异常原因与备注编辑。所有额度查询均走只读接口，不会消耗模型额度。
      </p>
    </div>
  );
}
