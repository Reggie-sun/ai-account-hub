import { useCallback, useEffect, useState } from 'react';
import { Copy, RefreshCw, Search } from 'lucide-react';
import { api } from '../api';
import type { LogEntry } from '../types';
import { formatLocalDateTime } from '../utils/format';

interface LogsPageProps {
  onToast: (kind: 'success' | 'error' | 'info', text: string) => void;
}

export function LogsPage({ onToast }: LogsPageProps) {
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [platform, setPlatform] = useState('all');
  const [level, setLevel] = useState('all');
  const [query, setQuery] = useState('');

  const loadLogs = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getLogs({ platform, level, q: query, limit: 150 });
      setLogs(res.logs);
    } catch (err) {
      onToast('error', err instanceof Error ? err.message : '加载日志失败');
    } finally {
      setLoading(false);
    }
  }, [platform, level, query, onToast]);

  useEffect(() => {
    const timer = window.setTimeout(loadLogs, 120);
    return () => window.clearTimeout(timer);
  }, [loadLogs]);

  const copyLogs = async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(logs, null, 2));
      onToast('success', `已复制 ${logs.length} 条脱敏运行日志`);
    } catch {
      onToast('error', '复制失败，请检查系统剪贴板权限');
    }
  };

  const levelBadge = (lv: LogEntry['level']) => {
    if (lv === 'error') {
      return { text: '异常', color: 'var(--status-err)', bg: 'var(--status-err-bg)' };
    }
    if (lv === 'warn') {
      return { text: '警告', color: 'var(--status-warn)', bg: 'var(--status-warn-bg)' };
    }
    return { text: '正常', color: 'var(--text-secondary)', bg: 'var(--bg-subtle)' };
  };

  const platformName = (p: string) => {
    if (p === 'claude') return 'Claude';
    if (p === 'gpt') return 'GPT / Codex';
    if (p === 'antigravity') return 'Antigravity';
    return '中枢审计';
  };

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[20px] font-semibold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
            运行日志
          </h1>
          <p className="mt-0.5 text-[13px]" style={{ color: 'var(--text-muted)' }}>
            汇聚本软件操作审计、Claude CU 活动事件与 GPT / Codex 请求元数据（全程脱敏，不含凭据与对话正文）。
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button type="button" onClick={copyLogs} disabled={logs.length === 0} className="hub-btn-secondary">
            <Copy size={13.5} aria-hidden="true" />
            复制脱敏日志
          </button>
          <button type="button" onClick={loadLogs} disabled={loading} className="hub-btn-primary">
            <RefreshCw size={13.5} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
            刷新日志
          </button>
        </div>
      </header>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="relative flex-1 min-w-[200px] max-w-[320px]">
          <Search
            size={14}
            aria-hidden="true"
            className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2"
            style={{ color: 'var(--text-muted)' }}
          />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索账号、模型、错误码或事件…"
            aria-label="搜索运行日志"
            className="hub-input w-full pl-8"
          />
        </div>

        <select
          aria-label="按平台筛选日志"
          value={platform}
          onChange={(e) => setPlatform(e.target.value)}
          className="hub-input"
        >
          <option value="all">全部平台</option>
          <option value="claude">Claude</option>
          <option value="gpt">GPT / Codex</option>
          <option value="system">应用审计</option>
        </select>

        <select
          aria-label="按级别筛选日志"
          value={level}
          onChange={(e) => setLevel(e.target.value)}
          className="hub-input"
        >
          <option value="all">全部级别</option>
          <option value="info">正常</option>
          <option value="warn">警告</option>
          <option value="error">异常</option>
        </select>
      </div>

      {/* Log Stream Table */}
      <div className="hub-surface overflow-x-auto">
        <table className="w-full min-w-[740px] border-collapse text-left">
          <thead>
            <tr
              className="border-b text-[12px] font-medium whitespace-nowrap"
              style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)', backgroundColor: 'var(--bg-subtle)' }}
            >
              <th scope="col" className="w-[126px] px-3.5 py-2.5 whitespace-nowrap">时间</th>
              <th scope="col" className="w-[104px] px-3 py-2.5 whitespace-nowrap">来源平台</th>
              <th scope="col" className="w-[72px] px-3 py-2.5 whitespace-nowrap">级别</th>
              <th scope="col" className="px-3 py-2.5 whitespace-nowrap">事件摘要</th>
              <th scope="col" className="px-3.5 py-2.5 whitespace-nowrap">详细信息</th>
            </tr>
          </thead>
          <tbody className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
            {loading && logs.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-4 py-10 text-center text-[13px]" style={{ color: 'var(--text-muted)' }}>
                  正在加载运行日志…
                </td>
              </tr>
            ) : logs.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-4 py-10 text-center text-[13px]" style={{ color: 'var(--text-muted)' }}>
                  当前筛选条件下暂无日志记录。
                </td>
              </tr>
            ) : (
              logs.map((item, idx) => {
                const lv = levelBadge(item.level);
                return (
                  <tr key={`${item.timestamp}-${idx}`} style={{ borderColor: 'var(--border-subtle)' }}>
                    <td className="px-3.5 py-2.5 font-mono-data text-[12px] whitespace-nowrap" style={{ color: 'var(--text-muted)' }}>
                      {formatLocalDateTime(item.timestamp)}
                    </td>
                    <td className="px-3 py-2.5 text-[12.5px] whitespace-nowrap" style={{ color: 'var(--text-secondary)' }}>
                      {platformName(item.platform)}
                    </td>
                    <td className="px-3 py-2.5 whitespace-nowrap">
                      <span
                        className="inline-block rounded-[5px] px-2 py-0.5 text-[11.5px] font-medium"
                        style={{ color: lv.color, backgroundColor: lv.bg }}
                      >
                        {lv.text}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-[13px]" style={{ color: 'var(--text-primary)' }}>
                      {item.message || item.source || '—'}
                    </td>
                    <td className="px-3.5 py-2.5 font-mono-data text-[12px]" style={{ color: 'var(--text-muted)' }}>
                      {item.detail || item.source || '—'}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
