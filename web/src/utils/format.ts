export function formatLocalDateTime(iso: string | null | undefined): string {
  if (!iso) return '暂无';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '暂无';
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  const hh = String(d.getHours()).padStart(2, '0');
  const mi = String(d.getMinutes()).padStart(2, '0');
  return `${mm}-${dd} ${hh}:${mi}`;
}

export function formatTimeWithSeconds(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const hh = String(d.getHours()).padStart(2, '0');
  const mi = String(d.getMinutes()).padStart(2, '0');
  const ss = String(d.getSeconds()).padStart(2, '0');
  return `${hh}:${mi}:${ss}`;
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return '暂无记录';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '暂无记录';
  const diffSec = Math.round((Date.now() - d.getTime()) / 1000);
  if (diffSec < 0) return formatLocalDateTime(iso);
  if (diffSec < 60) return '刚刚';
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`;
  const days = Math.floor(diffSec / 86400);
  if (days < 14) return `${days} 天前`;
  return formatLocalDateTime(iso);
}

export function formatResetCountdown(iso: string | null | undefined): string {
  if (!iso) return '未开始计时';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '未知';
  const secs = Math.floor((d.getTime() - Date.now()) / 1000);
  if (secs <= 0) return '即将重置';
  const days = Math.floor(secs / 86400);
  const hours = Math.floor((secs % 86400) / 3600);
  const mins = Math.floor((secs % 3600) / 60);
  if (days > 0) return `${days} 天 ${hours} 小时后`;
  if (hours > 0) return `${hours} 小时 ${mins} 分后`;
  return `${Math.max(mins, 1)} 分钟后`;
}

export function formatUptime(seconds: number | null | undefined): string {
  if (seconds == null || seconds < 0) return '—';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (h > 24) return `${Math.floor(h / 24)}天 ${h % 24}小时`;
  if (h > 0) return `${h}小时 ${m}分`;
  return `${m}分钟`;
}

export function formatCredits(value: number | null | undefined, supported: boolean): string {
  if (!supported) return '—';
  if (value == null) return '暂无';
  return value.toLocaleString('zh-CN', { minimumFractionDigits: 0, maximumFractionDigits: 2 });
}
