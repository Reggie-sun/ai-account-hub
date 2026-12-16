import { useState } from 'react';
import { CheckCircle2, LogOut, Minimize2, Stethoscope } from 'lucide-react';
import { api } from '../api';
import type { DiagnosticsResult, HubSettings, HubSnapshot, PlatformId } from '../types';
import { BrandIcon } from '../components/BrandIcon';
import { StatusBadge } from '../components/StatusBadge';
import { SwitchControl } from '../components/SwitchControl';

interface SettingsPageProps {
  snapshot: HubSnapshot;
  activeThemeMode: 'dark' | 'light' | 'system';
  effectiveTheme: 'dark' | 'light';
  busyKey: string | null;
  onUpdateSettings: (patch: Partial<HubSettings> & { autostart_enabled?: boolean }) => Promise<void>;
  onToast: (kind: 'success' | 'error' | 'info', text: string) => void;
}

export function SettingsPage({
  snapshot,
  activeThemeMode,
  effectiveTheme,
  busyKey,
  onUpdateSettings,
  onToast,
}: SettingsPageProps) {
  const { settings, autostart, adapters } = snapshot;
  const [diagLoading, setDiagLoading] = useState<PlatformId | null>(null);
  const [diagResult, setDiagResult] = useState<DiagnosticsResult | null>(null);

  const runDiag = async (pid: PlatformId) => {
    setDiagLoading(pid);
    try {
      const res = await api.runDiagnostics(pid);
      setDiagResult(res);
      onToast(res.ok ? 'success' : 'info', `${res.summary}`);
    } catch (err) {
      onToast('error', err instanceof Error ? err.message : '诊断执行失败');
    } finally {
      setDiagLoading(null);
    }
  };

  return (
    <div className="space-y-6 max-w-[960px]">
      <header>
        <h1 className="text-[20px] font-semibold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
          系统设置
        </h1>
        <p className="mt-0.5 text-[13px]" style={{ color: 'var(--text-muted)' }}>
          管理界面外观、桌面托盘与自启动行为、后台诊断与模块化平台适配器注册表。
        </p>
      </header>

      {/* Appearance & Privacy */}
      <section aria-labelledby="set-appearance-title" className="space-y-2.5">
        <h2 id="set-appearance-title" className="text-[14.5px] font-semibold" style={{ color: 'var(--text-primary)' }}>
          外观与隐私显示
        </h2>
        <div className="hub-surface divide-y overflow-hidden" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
            <div>
              <div className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>主题模式</div>
              <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                支持深色、浅色或跟随 Ubuntu 系统外观（当前渲染：{effectiveTheme === 'dark' ? '深色' : '浅色'}）
              </div>
            </div>
            <div
              className="inline-flex rounded-[7px] border p-0.5 text-[12.5px]"
              style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-subtle)' }}
            >
              {(
                [
                  ['dark', '深色'],
                  ['light', '浅色'],
                  ['system', '跟随系统'],
                ] as const
              ).map(([mode, label]) => (
                <button
                  key={mode}
                  type="button"
                  disabled={busyKey === 'settings'}
                  onClick={() => onUpdateSettings({ theme: mode })}
                  className="rounded-[5px] px-3 py-1 font-medium transition-colors"
                  style={{
                    backgroundColor: activeThemeMode === mode ? 'var(--bg-surface)' : 'transparent',
                    color: activeThemeMode === mode ? 'var(--text-primary)' : 'var(--text-muted)',
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
            <div>
              <div className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>信息密度</div>
              <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>紧凑模式适合在单屏内浏览更多账号</div>
            </div>
            <div
              className="inline-flex rounded-[7px] border p-0.5 text-[12.5px]"
              style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-subtle)' }}
            >
              {(
                [
                  ['compact', '紧凑'],
                  ['comfortable', '标准'],
                ] as const
              ).map(([val, label]) => (
                <button
                  key={val}
                  type="button"
                  disabled={busyKey === 'settings'}
                  onClick={() => onUpdateSettings({ density: val })}
                  className="rounded-[5px] px-3 py-1 font-medium transition-colors"
                  style={{
                    backgroundColor: settings.density === val ? 'var(--bg-surface)' : 'transparent',
                    color: settings.density === val ? 'var(--text-primary)' : 'var(--text-muted)',
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center justify-between gap-3 px-4 py-3.5">
            <div>
              <div className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>邮箱脱敏显示</div>
              <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>默认隐藏账号邮箱中间字符，便于日常录屏或共享桌面</div>
            </div>
            <SwitchControl
              label="切换邮箱脱敏显示"
              checked={settings.mask_emails}
              loading={busyKey === 'settings'}
              onChange={(next) => onUpdateSettings({ mask_emails: next })}
            />
          </div>
        </div>
      </section>

      {/* Desktop, Tray & Autostart */}
      <section aria-labelledby="set-desktop-title" className="space-y-2.5">
        <h2 id="set-desktop-title" className="text-[14.5px] font-semibold" style={{ color: 'var(--text-primary)' }}>
          桌面窗口、系统托盘与后台行为
        </h2>
        <div className="hub-surface divide-y overflow-hidden" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="flex items-center justify-between gap-3 px-4 py-3.5">
            <div>
              <div className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>关闭窗口时最小化到系统托盘</div>
              <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                关闭管理窗口仅隐藏界面，不会停止 Claude CU 或 GPT GCAM 等后台调度服务
              </div>
            </div>
            <SwitchControl
              label="关闭窗口时最小化到系统托盘"
              checked={settings.close_to_tray}
              loading={busyKey === 'settings'}
              onChange={(next) => onUpdateSettings({ close_to_tray: next })}
            />
          </div>

          <div className="flex items-center justify-between gap-3 px-4 py-3.5">
            <div>
              <div className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>开机自启动</div>
              <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                管理 XDG 自启动项：<span className="font-mono-data">{autostart.path}</span>
              </div>
            </div>
            <SwitchControl
              label="开机自启动"
              checked={autostart.enabled}
              loading={busyKey === 'settings'}
              onChange={(next) => onUpdateSettings({ autostart_enabled: next })}
            />
          </div>

          <div className="flex items-center justify-between gap-3 px-4 py-3.5">
            <div>
              <div className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>自启动时静默最小化到托盘</div>
              <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>登录后在顶部托盘常驻，不主动弹出主窗口</div>
            </div>
            <SwitchControl
              label="自启动时静默最小化到托盘"
              checked={settings.start_minimized}
              loading={busyKey === 'settings'}
              onChange={(next) => onUpdateSettings({ start_minimized: next })}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
            <div>
              <div className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>自动刷新间隔（只读）</div>
              <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>仅读取本地缓存与只读接口，绝不消耗模型调用额度</div>
            </div>
            <select
              aria-label="自动刷新间隔"
              value={settings.refresh_interval_sec}
              onChange={(e) => onUpdateSettings({ refresh_interval_sec: Number(e.target.value) })}
              className="hub-input w-[140px]"
            >
              <option value={15}>每 15 秒</option>
              <option value={30}>每 30 秒</option>
              <option value={60}>每 60 秒</option>
              <option value={120}>每 2 分钟</option>
              <option value={0}>仅手动刷新</option>
            </select>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5" style={{ backgroundColor: 'var(--bg-subtle)' }}>
            <div className="text-[12.5px]" style={{ color: 'var(--text-secondary)' }}>
              窗口与后台服务分离：退出此界面不会关闭任何运行中的调度服务。
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={async () => {
                  await api.minimizeToTray();
                  onToast('info', '已尝试隐藏到系统托盘');
                }}
                className="hub-btn-secondary h-8 text-[12.5px]"
              >
                <Minimize2 size={13} aria-hidden="true" />
                最小化到托盘
              </button>
              <button
                type="button"
                onClick={() => api.quitApp()}
                className="hub-btn-secondary h-8 text-[12.5px]"
              >
                <LogOut size={13} aria-hidden="true" />
                仅退出界面
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* Backend Diagnostics */}
      <section aria-labelledby="set-diag-title" className="space-y-2.5">
        <h2 id="set-diag-title" className="text-[14.5px] font-semibold" style={{ color: 'var(--text-primary)' }}>
          后端诊断（只读检查）
        </h2>
        <div className="hub-surface p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={diagLoading !== null}
              onClick={() => runDiag('claude')}
              className="hub-btn-secondary"
            >
              <Stethoscope size={14} aria-hidden="true" />
              {diagLoading === 'claude' ? '检查中…' : '运行 Claude 诊断 (ccam / cu doctor)'}
            </button>
            <button
              type="button"
              disabled={diagLoading !== null}
              onClick={() => runDiag('gpt')}
              className="hub-btn-secondary"
            >
              <Stethoscope size={14} aria-hidden="true" />
              {diagLoading === 'gpt' ? '检查中…' : '运行 GPT 诊断 (gcam doctor)'}
            </button>
          </div>

          {diagResult && (
            <div
              className="rounded-[8px] border p-3.5"
              style={{ backgroundColor: 'var(--bg-subtle)', borderColor: 'var(--border-subtle)' }}
            >
              <div className="flex items-center justify-between text-[12.5px] font-medium">
                <span className="flex items-center gap-1.5" style={{ color: 'var(--text-primary)' }}>
                  <CheckCircle2
                    size={14}
                    style={{ color: diagResult.ok ? 'var(--status-ok)' : 'var(--status-warn)' }}
                    aria-hidden="true"
                  />
                  {diagResult.summary}
                </span>
                <span className="font-mono-data text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                  {diagResult.platform}
                </span>
              </div>
              <pre
                className="mt-2 max-h-[220px] overflow-auto whitespace-pre-wrap font-mono-data text-[12px] leading-relaxed"
                style={{ color: 'var(--text-secondary)' }}
              >
                {diagResult.lines.join('\n') || '无输出'}
              </pre>
            </div>
          )}
        </div>
      </section>

      {/* Modular Adapter Registry */}
      <section aria-labelledby="set-adapters-title" className="space-y-2.5">
        <h2 id="set-adapters-title" className="text-[14.5px] font-semibold" style={{ color: 'var(--text-primary)' }}>
          平台适配层注册表
        </h2>
        <div className="hub-surface divide-y overflow-hidden" style={{ borderColor: 'var(--border-subtle)' }}>
          {adapters.map((ad) => (
            <div
              key={ad.id}
              className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
              style={{ borderColor: 'var(--border-subtle)' }}
            >
              <div className="flex items-center gap-3">
                <BrandIcon platform={ad.id} size={18} />
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>
                      {ad.name}
                    </span>
                    <span className="font-mono-data text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                      v{ad.version}
                    </span>
                  </div>
                  <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>
                    {ad.description}
                  </div>
                </div>
              </div>
              <StatusBadge
                status={ad.status === 'active' ? 'running' : 'planned'}
                label={ad.status === 'active' ? '已接入' : '扩展预留'}
              />
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
