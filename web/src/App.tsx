import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertCircle, CheckCircle2, Info, Menu, RefreshCw } from 'lucide-react';
import { api } from './api';
import type {
  AccountRecord,
  HubSettings,
  HubSnapshot,
  NavRoute,
  PlatformId,
  ToastMessage,
} from './types';
import { AccountDrawer } from './components/AccountDrawer';
import { BrandIcon } from './components/BrandIcon';
import { ConfirmDialog } from './components/ConfirmDialog';
import { Sidebar } from './components/Sidebar';
import { AccountsPage } from './pages/AccountsPage';
import { AntigravityPage } from './pages/AntigravityPage';
import { LogsPage } from './pages/LogsPage';
import { OverviewPage } from './pages/OverviewPage';
import { SchedulerPage } from './pages/SchedulerPage';
import { SettingsPage } from './pages/SettingsPage';

const VALID_ROUTES = new Set<NavRoute>([
  'overview',
  'accounts/claude',
  'accounts/gpt',
  'accounts/antigravity',
  'scheduler',
  'logs',
  'settings',
]);

function parseHashRoute(): { route: NavRoute; confirmStopAll: boolean } {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const [pathPart, queryPart] = raw.split('?');
  const route = VALID_ROUTES.has(pathPart as NavRoute) ? (pathPart as NavRoute) : 'overview';
  const params = new URLSearchParams(queryPart || '');
  return { route, confirmStopAll: params.get('confirmStopAll') === '1' };
}

function readUrlThemeOverride(): 'dark' | 'light' | 'system' | null {
  const params = new URLSearchParams(window.location.search);
  const t = params.get('theme');
  if (t === 'dark' || t === 'light' || t === 'system') return t;
  return null;
}

export function App() {
  const initial = useMemo(() => parseHashRoute(), []);
  const [route, setRoute] = useState<NavRoute>(initial.route);
  const [autoOpenStopAll, setAutoOpenStopAll] = useState(initial.confirmStopAll);
  const [snapshot, setSnapshot] = useState<HubSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [selectedRef, setSelectedRef] = useState<{ platform: PlatformId; id: string } | null>(null);
  const [removeTarget, setRemoveTarget] = useState<AccountRecord | null>(null);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const [systemDark, setSystemDark] = useState<boolean>(() =>
    window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)').matches : true,
  );

  const pushToast = useCallback((kind: ToastMessage['kind'], text: string) => {
    const id = Date.now() + Math.floor(Math.random() * 1000);
    setToasts((prev) => [...prev.slice(-3), { id, kind, text }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4200);
  }, []);

  // Listen to OS color scheme changes
  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = (e: MediaQueryListEvent) => setSystemDark(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  // Sync hash routing (used by tray shortcuts and browser back/forward)
  useEffect(() => {
    const onHash = () => {
      const parsed = parseHashRoute();
      setRoute(parsed.route);
      if (parsed.confirmStopAll) setAutoOpenStopAll(true);
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const navigate = useCallback((target: NavRoute) => {
    setRoute(target);
    const nextHash = `#/${target}`;
    if (window.location.hash !== nextHash) {
      window.location.hash = nextHash;
    }
  }, []);

  // Initial load + SSE stream
  const fetchInitial = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const snap = await api.getSnapshot();
      setSnapshot(snap);
      setConnected(true);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : '无法连接本机后台服务');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchInitial();
    let unsub: (() => void) | null = null;
    // Open SSE shortly after initial paint so automated networkidle audits never hang
    const timer = window.setTimeout(() => {
      unsub = api.subscribeEvents(
        (snap) => {
          setSnapshot(snap);
          setLoading(false);
          setLoadError(null);
        },
        (ok) => setConnected(ok),
      );
    }, 1200);
    return () => {
      window.clearTimeout(timer);
      unsub?.();
    };
  }, [fetchInitial]);

  const [manualThemeMode, setManualThemeMode] = useState<'dark' | 'light' | 'system' | null>(null);
  const urlThemeOverride = useMemo(() => readUrlThemeOverride(), []);
  const activeThemeMode = manualThemeMode || urlThemeOverride || snapshot?.settings.theme || 'dark';
  const effectiveTheme: 'dark' | 'light' =
    activeThemeMode === 'system' ? (systemDark ? 'dark' : 'light') : activeThemeMode;

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', effectiveTheme);
    document.documentElement.setAttribute('data-density', snapshot?.settings.density || 'compact');
  }, [effectiveTheme, snapshot?.settings.density]);

  // Resolve currently selected account from latest snapshot so drawer stays live
  const selectedAccount = useMemo(() => {
    if (!selectedRef || !snapshot) return null;
    return snapshot.platforms[selectedRef.platform]?.accounts.find((a) => a.id === selectedRef.id) || null;
  }, [selectedRef, snapshot]);

  // Actions
  const handleRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      const res = await api.refresh(true);
      if (res.snapshot) setSnapshot(res.snapshot);
      pushToast('success', '已刷新所有平台只读状态与额度');
    } catch (err) {
      pushToast('error', err instanceof Error ? err.message : '刷新失败');
    } finally {
      setRefreshing(false);
    }
  }, [pushToast]);

  const handleUpdateSettings = useCallback(
    async (patch: Partial<HubSettings> & { autostart_enabled?: boolean }) => {
      if (patch.theme) {
        setManualThemeMode(patch.theme);
      }
      setBusyKey('settings');
      try {
        const res = await api.updateSettings(patch);
        if (res.snapshot) setSnapshot(res.snapshot);
        pushToast('success', '设置已保存');
      } catch (err) {
        pushToast('error', err instanceof Error ? err.message : '保存设置失败');
      } finally {
        setBusyKey(null);
      }
    },
    [pushToast],
  );

  const handleToggleTheme = useCallback(() => {
    const next = effectiveTheme === 'dark' ? 'light' : 'dark';
    handleUpdateSettings({ theme: next });
  }, [effectiveTheme, handleUpdateSettings]);

  const handleAccountAction = useCallback(
    async (account: AccountRecord, action: string, payload?: Record<string, unknown>) => {
      const key = `${account.platform}:${account.id}:${action}`;
      setBusyKey(key);
      try {
        const res = await api.accountAction(account.platform, account.id, action, payload);
        if (res.snapshot) setSnapshot(res.snapshot);
        if (res.message) pushToast('success', res.message);
      } catch (err) {
        pushToast('error', err instanceof Error ? err.message : '操作执行失败');
      } finally {
        setBusyKey(null);
      }
    },
    [pushToast],
  );

  const handlePlatformAction = useCallback(
    async (platform: PlatformId, action: string, payload?: Record<string, unknown>) => {
      setBusyKey(`platform:${platform}:${action}`);
      try {
        const res = await api.platformAction(platform, action, payload);
        if (res.snapshot) setSnapshot(res.snapshot);
        if (res.message) pushToast('success', res.message);
      } catch (err) {
        pushToast('error', err instanceof Error ? err.message : '操作执行失败');
      } finally {
        setBusyKey(null);
      }
    },
    [pushToast],
  );

  const handleSchedulerAction = useCallback(
    async (platform: PlatformId, action: string, payload?: Record<string, unknown>) => {
      setBusyKey(`scheduler:${platform}`);
      try {
        const res = await api.schedulerAction(platform, action, payload);
        if (res.snapshot) setSnapshot(res.snapshot);
        if (res.message) pushToast('success', res.message);
      } catch (err) {
        pushToast('error', err instanceof Error ? err.message : '调度策略更新失败');
      } finally {
        setBusyKey(null);
      }
    },
    [pushToast],
  );

  const handleServiceAction = useCallback(
    async (platform: PlatformId, action: 'start' | 'stop' | 'restart') => {
      setBusyKey(`service:${platform}`);
      try {
        const res = await api.serviceAction(platform, action);
        if (res.snapshot) setSnapshot(res.snapshot);
        if (res.message) pushToast('success', res.message);
      } catch (err) {
        pushToast('error', err instanceof Error ? err.message : '服务控制失败');
      } finally {
        setBusyKey(null);
      }
    },
    [pushToast],
  );

  const handleServiceToggle = useCallback(
    async (platform: PlatformId, targetRunning: boolean) => {
      await handleServiceAction(platform, targetRunning ? 'start' : 'stop');
    },
    [handleServiceAction],
  );

  const handleStopAllManaged = useCallback(async () => {
    setBusyKey('stop-all');
    try {
      const res = await api.stopAllManagedServices();
      if (res.snapshot) setSnapshot(res.snapshot);
      pushToast(res.ok ? 'success' : 'error', res.message || '已执行一键停止');
    } catch (err) {
      pushToast('error', err instanceof Error ? err.message : '一键停止失败');
    } finally {
      setBusyKey(null);
    }
  }, [pushToast]);

  const handleProbeIps = useCallback(async () => {
    setBusyKey('network:probe');
    try {
      const res = await api.probeNetworkIps();
      if (res.snapshot) setSnapshot(res.snapshot);
      pushToast('success', res.message || '已完成出口 IP 实测');
    } catch (err) {
      pushToast('error', err instanceof Error ? err.message : '实测出口 IP 失败');
    } finally {
      setBusyKey(null);
    }
  }, [pushToast]);

  const handleOpenIpPanel = useCallback(async () => {
    try {
      const res = await api.openFixedIpPanel();
      pushToast('info', res.message || '已打开本机固定 IP 面板');
    } catch (err) {
      pushToast('error', err instanceof Error ? err.message : '打开固定 IP 面板失败');
    }
  }, [pushToast]);

  const confirmRemoveAccount = async () => {
    if (!removeTarget) return;
    await handleAccountAction(removeTarget, 'remove');
    if (selectedRef?.platform === removeTarget.platform && selectedRef?.id === removeTarget.id) {
      setSelectedRef(null);
    }
    setRemoveTarget(null);
  };

  return (
    <div className="flex h-full w-full overflow-hidden" style={{ backgroundColor: 'var(--bg-canvas)' }}>
      <Sidebar
        route={route}
        snapshot={snapshot}
        connected={connected}
        effectiveTheme={effectiveTheme}
        refreshing={refreshing}
        mobileOpen={mobileMenuOpen}
        onNavigate={navigate}
        onToggleTheme={handleToggleTheme}
        onRefresh={handleRefresh}
        onCloseMobile={() => setMobileMenuOpen(false)}
      />

      <div className="flex flex-1 flex-col min-w-0 overflow-hidden">
        {/* Compact Mobile / Tablet Top Bar */}
        <div
          className="flex h-[54px] shrink-0 items-center justify-between border-b px-4 lg:hidden"
          style={{ backgroundColor: 'var(--bg-sidebar)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              aria-label="打开导航菜单"
              onClick={() => setMobileMenuOpen(true)}
              className="hub-icon-btn"
            >
              <Menu size={18} aria-hidden="true" />
            </button>
            <BrandIcon platform="hub" size={20} />
            <span className="text-[14px] font-semibold" style={{ color: 'var(--text-primary)' }}>
              AI 账号中枢
            </span>
          </div>
          <button
            type="button"
            aria-label="刷新状态"
            disabled={refreshing}
            onClick={handleRefresh}
            className="hub-icon-btn"
          >
            <RefreshCw size={16} className={refreshing ? 'animate-spin' : ''} aria-hidden="true" />
          </button>
        </div>

        {/* Main Workspace */}
        <main className="flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-[1400px] px-4 py-5 sm:px-6 lg:px-8 lg:py-6">
            {loading && !snapshot ? (
              <div className="space-y-4">
                <div className="h-7 w-44 rounded-[6px] animate-pulse" style={{ backgroundColor: 'var(--bg-hover)' }} />
                <div className="h-24 w-full rounded-[10px] animate-pulse" style={{ backgroundColor: 'var(--bg-surface)' }} />
                <div className="h-64 w-full rounded-[10px] animate-pulse" style={{ backgroundColor: 'var(--bg-surface)' }} />
              </div>
            ) : loadError && !snapshot ? (
              <div className="hub-surface p-6 max-w-[520px] space-y-3">
                <div className="flex items-center gap-2 text-[15px] font-semibold" style={{ color: 'var(--status-err)' }}>
                  <AlertCircle size={17} aria-hidden="true" />
                  无法读取本地管理服务状态
                </div>
                <p className="text-[13px]" style={{ color: 'var(--text-secondary)' }}>
                  {loadError}
                </p>
                <button type="button" onClick={fetchInitial} className="hub-btn-primary">
                  重试连接
                </button>
              </div>
            ) : snapshot ? (
              <>
                {route === 'overview' && (
                  <OverviewPage
                    snapshot={snapshot}
                    busyKey={busyKey}
                    refreshing={refreshing}
                    onRefresh={handleRefresh}
                    onNavigate={navigate}
                    onSelectAccount={(acc) => setSelectedRef({ platform: acc.platform, id: acc.id })}
                    onAccountAction={handleAccountAction}
                    onPlatformAction={handlePlatformAction}
                    onServiceToggle={handleServiceToggle}
                    onProbeIps={handleProbeIps}
                    onOpenIpPanel={handleOpenIpPanel}
                  />
                )}

                {route === 'accounts/claude' && (
                  <AccountsPage
                    platform={snapshot.platforms.claude}
                    busyKey={busyKey}
                    refreshing={refreshing}
                    onRefresh={handleRefresh}
                    onSelectAccount={(acc) => setSelectedRef({ platform: acc.platform, id: acc.id })}
                    onAccountAction={handleAccountAction}
                    onPlatformAction={(action, payload) => handlePlatformAction('claude', action, payload)}
                    onRequestRemove={setRemoveTarget}
                    onProbeIps={handleProbeIps}
                    onOpenIpPanel={handleOpenIpPanel}
                  />
                )}

                {route === 'accounts/gpt' && (
                  <AccountsPage
                    platform={snapshot.platforms.gpt}
                    busyKey={busyKey}
                    refreshing={refreshing}
                    onRefresh={handleRefresh}
                    onSelectAccount={(acc) => setSelectedRef({ platform: acc.platform, id: acc.id })}
                    onAccountAction={handleAccountAction}
                    onPlatformAction={(action, payload) => handlePlatformAction('gpt', action, payload)}
                    onRequestRemove={setRemoveTarget}
                    onProbeIps={handleProbeIps}
                    onOpenIpPanel={handleOpenIpPanel}
                  />
                )}

                {route === 'accounts/antigravity' && (
                  snapshot.platforms.antigravity.platform.status === 'active' ? (
                    <AccountsPage
                      platform={snapshot.platforms.antigravity}
                      busyKey={busyKey}
                      refreshing={refreshing}
                      onRefresh={handleRefresh}
                      onSelectAccount={(acc) => setSelectedRef({ platform: acc.platform, id: acc.id })}
                      onAccountAction={handleAccountAction}
                      onPlatformAction={(action, payload) => handlePlatformAction('antigravity', action, payload)}
                      onRequestRemove={setRemoveTarget}
                      onProbeIps={handleProbeIps}
                      onOpenIpPanel={handleOpenIpPanel}
                    />
                  ) : (
                    <AntigravityPage platform={snapshot.platforms.antigravity} />
                  )
                )}

                {route === 'scheduler' && (
                  <SchedulerPage
                    snapshot={snapshot}
                    busyKey={busyKey}
                    autoOpenStopAll={autoOpenStopAll}
                    onConsumeAutoStopAll={() => setAutoOpenStopAll(false)}
                    onServiceAction={handleServiceAction}
                    onStopAllManaged={handleStopAllManaged}
                    onSchedulerAction={handleSchedulerAction}
                    onAccountAction={handleAccountAction}
                    onPlatformAction={handlePlatformAction}
                    onProbeIps={handleProbeIps}
                    onOpenIpPanel={handleOpenIpPanel}
                  />
                )}

                {route === 'logs' && <LogsPage onToast={pushToast} />}

                {route === 'settings' && (
                  <SettingsPage
                    snapshot={snapshot}
                    activeThemeMode={activeThemeMode}
                    effectiveTheme={effectiveTheme}
                    busyKey={busyKey}
                    onUpdateSettings={handleUpdateSettings}
                    onToast={pushToast}
                  />
                )}
              </>
            ) : null}
          </div>
        </main>
      </div>

      {/* Account Detail Drawer */}
      <AccountDrawer
        account={selectedAccount}
        busyKey={busyKey}
        onClose={() => setSelectedRef(null)}
        onAction={handleAccountAction}
        onRequestRemove={setRemoveTarget}
      />

      {/* Confirm Remove Account Dialog */}
      <ConfirmDialog
        open={removeTarget !== null}
        title={`确认移除账号 ${removeTarget?.name || ''}？`}
        description="移除后将从对应平台的本地账号管理列表中注销该记录，并清理该账号在本软件中的备注。"
        bullets={
          removeTarget?.platform === 'claude'
            ? ['将调用 ccam remove 注销并移入回收站。', '其他账号及 GPT 账号池不会受影响。']
            : ['将调用 Codex-LB 移除该账号并清理槽位绑定。', '如存在活跃终端持有该账号，后端将自动拒绝移除以保护会话。']
        }
        confirmLabel="确认移除账号"
        danger
        loading={removeTarget ? busyKey === `${removeTarget.platform}:${removeTarget.id}:remove` : false}
        onConfirm={confirmRemoveAccount}
        onClose={() => setRemoveTarget(null)}
      />

      {/* Toast Stack */}
      <div
        aria-live="polite"
        className="pointer-events-none fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-[360px]"
      >
        {toasts.map((t) => (
          <div
            key={t.id}
            className="pointer-events-auto flex items-start gap-2 rounded-[8px] border px-3.5 py-2.5 text-[13px]"
            style={{
              backgroundColor: 'var(--bg-surface)',
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
              boxShadow: 'var(--shadow-popover)',
            }}
          >
            {t.kind === 'success' && <CheckCircle2 size={15} className="mt-0.5 shrink-0" style={{ color: 'var(--status-ok)' }} aria-hidden="true" />}
            {t.kind === 'error' && <AlertCircle size={15} className="mt-0.5 shrink-0" style={{ color: 'var(--status-err)' }} aria-hidden="true" />}
            {t.kind === 'info' && <Info size={15} className="mt-0.5 shrink-0" style={{ color: 'var(--status-info)' }} aria-hidden="true" />}
            <span className="leading-snug">{t.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export default App;
