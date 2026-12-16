import {
  Activity,
  LayoutDashboard,
  Moon,
  RefreshCw,
  ScrollText,
  Settings,
  Sun,
  X,
} from 'lucide-react';
import type { HubSnapshot, NavRoute } from '../types';
import { formatTimeWithSeconds } from '../utils/format';
import { BrandIcon } from './BrandIcon';

interface SidebarProps {
  route: NavRoute;
  snapshot: HubSnapshot | null;
  connected: boolean;
  effectiveTheme: 'dark' | 'light';
  refreshing: boolean;
  mobileOpen: boolean;
  onNavigate: (route: NavRoute) => void;
  onToggleTheme: () => void;
  onRefresh: () => void;
  onCloseMobile: () => void;
}

export function Sidebar({
  route,
  snapshot,
  connected,
  effectiveTheme,
  refreshing,
  mobileOpen,
  onNavigate,
  onToggleTheme,
  onRefresh,
  onCloseMobile,
}: SidebarProps) {
  const claudeSum = snapshot?.platforms.claude?.summary;
  const gptSum = snapshot?.platforms.gpt?.summary;
  const agPlat = snapshot?.platforms.antigravity;
  const agSum = agPlat?.summary;

  const navBtn = (active: boolean) => ({
    backgroundColor: active ? 'var(--bg-active)' : 'transparent',
    color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
    fontWeight: active ? 600 : 500,
  });

  const handleGo = (target: NavRoute) => {
    onNavigate(target);
    onCloseMobile();
  };

  const rail = (
    <aside
      aria-label="主导航栏"
      className="flex h-full w-[228px] shrink-0 flex-col border-r select-none"
      style={{
        backgroundColor: 'var(--bg-sidebar)',
        borderColor: 'var(--border-subtle)',
      }}
    >
      {/* Brand Header */}
      <div
        className="flex h-[54px] items-center justify-between border-b px-4"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <BrandIcon platform="hub" size={22} />
          <div className="min-w-0">
            <div className="truncate text-[14px] font-semibold tracking-[-0.01em]" style={{ color: 'var(--text-primary)' }}>
              AI 账号中枢
            </div>
          </div>
        </div>
        {mobileOpen && (
          <button
            type="button"
            aria-label="关闭导航菜单"
            onClick={onCloseMobile}
            className="hub-icon-btn lg:hidden"
          >
            <X size={16} aria-hidden="true" />
          </button>
        )}
      </div>

      {/* Navigation Tree */}
      <nav className="flex-1 overflow-y-auto px-2.5 py-3">
        <button
          type="button"
          onClick={() => handleGo('overview')}
          aria-current={route === 'overview' ? 'page' : undefined}
          className="flex w-full items-center gap-2.5 rounded-[7px] px-2.5 py-2 text-[13.5px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
          style={navBtn(route === 'overview')}
        >
          <LayoutDashboard size={15} aria-hidden="true" />
          <span>总览</span>
        </button>

        {/* Accounts Group */}
        <div className="mt-5 mb-1.5 px-2.5 text-[11.5px] font-medium" style={{ color: 'var(--text-muted)' }}>
          账号管理
        </div>
        <div className="space-y-0.5">
          <button
            type="button"
            onClick={() => handleGo('accounts/claude')}
            aria-current={route === 'accounts/claude' ? 'page' : undefined}
            className="flex w-full items-center justify-between rounded-[7px] px-2.5 py-2 text-[13.5px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
            style={navBtn(route === 'accounts/claude')}
          >
            <span className="flex items-center gap-2.5">
              <BrandIcon platform="claude" size={15} />
              <span>Claude</span>
            </span>
            {claudeSum && (
              <span className="font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                {claudeSum.available}/{claudeSum.total}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => handleGo('accounts/gpt')}
            aria-current={route === 'accounts/gpt' ? 'page' : undefined}
            className="flex w-full items-center justify-between rounded-[7px] px-2.5 py-2 text-[13.5px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
            style={navBtn(route === 'accounts/gpt')}
          >
            <span className="flex items-center gap-2.5">
              <BrandIcon platform="gpt" size={15} />
              <span>GPT / Codex</span>
            </span>
            {gptSum && (
              <span className="font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                {gptSum.available}/{gptSum.total}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => handleGo('accounts/antigravity')}
            aria-current={route === 'accounts/antigravity' ? 'page' : undefined}
            className="flex w-full items-center justify-between rounded-[7px] px-2.5 py-2 text-[13.5px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
            style={navBtn(route === 'accounts/antigravity')}
          >
            <span className="flex items-center gap-2.5">
              <BrandIcon platform="antigravity" size={15} />
              <span>Antigravity</span>
            </span>
            {agPlat?.platform.status === 'active' && agSum ? (
              <span className="font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                {agSum.available}/{agSum.total}
              </span>
            ) : (
              <span className="hub-tag">待接入</span>
            )}
          </button>
        </div>

        {/* Operations */}
        <div
          className="my-4 border-t"
          style={{ borderColor: 'var(--border-subtle)' }}
        />

        <div className="space-y-0.5">
          <button
            type="button"
            onClick={() => handleGo('scheduler')}
            aria-current={route === 'scheduler' ? 'page' : undefined}
            className="flex w-full items-center justify-between rounded-[7px] px-2.5 py-2 text-[13.5px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
            style={navBtn(route === 'scheduler')}
          >
            <span className="flex items-center gap-2.5">
              <Activity size={15} aria-hidden="true" />
              <span>调度中心</span>
            </span>
            {snapshot && (
              <span className="font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                {snapshot.overview.running_managed_services}/{snapshot.overview.total_managed_services}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => handleGo('logs')}
            aria-current={route === 'logs' ? 'page' : undefined}
            className="flex w-full items-center gap-2.5 rounded-[7px] px-2.5 py-2 text-[13.5px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
            style={navBtn(route === 'logs')}
          >
            <ScrollText size={15} aria-hidden="true" />
            <span>运行日志</span>
          </button>

          <button
            type="button"
            onClick={() => handleGo('settings')}
            aria-current={route === 'settings' ? 'page' : undefined}
            className="flex w-full items-center gap-2.5 rounded-[7px] px-2.5 py-2 text-[13.5px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
            style={navBtn(route === 'settings')}
          >
            <Settings size={15} aria-hidden="true" />
            <span>系统设置</span>
          </button>
        </div>
      </nav>

      {/* Bottom Compact Status & Quick Controls */}
      <div
        className="border-t px-3 py-2.5"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex items-center justify-between gap-2 text-[12px]" style={{ color: 'var(--text-muted)' }}>
          <span className="flex items-center gap-1.5 min-w-0 truncate">
            <span
              aria-hidden="true"
              className="h-1.5 w-1.5 shrink-0 rounded-full"
              style={{ backgroundColor: connected ? 'var(--status-ok-bar)' : 'var(--status-warn-bar)' }}
            />
            <span className="truncate font-mono-data">
              {connected ? `同步 ${formatTimeWithSeconds(snapshot?.polled_at)}` : '重新连接中…'}
            </span>
          </span>
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              aria-label="刷新全部只读状态"
              title="刷新全部只读状态（不消耗模型额度）"
              disabled={refreshing}
              onClick={onRefresh}
              className="hub-icon-btn"
            >
              <RefreshCw size={15} className={refreshing ? 'animate-spin' : ''} aria-hidden="true" />
            </button>
            <button
              type="button"
              aria-label={effectiveTheme === 'dark' ? '切换浅色模式' : '切换深色模式'}
              title={effectiveTheme === 'dark' ? '切换浅色模式' : '切换深色模式'}
              onClick={onToggleTheme}
              className="hub-icon-btn"
            >
              {effectiveTheme === 'dark' ? <Sun size={15} aria-hidden="true" /> : <Moon size={15} aria-hidden="true" />}
            </button>
          </div>
        </div>
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden lg:block h-full">{rail}</div>
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 flex lg:hidden"
          style={{ backgroundColor: 'rgba(0, 0, 0, 0.5)' }}
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) onCloseMobile();
          }}
        >
          {rail}
        </div>
      )}
    </>
  );
}
