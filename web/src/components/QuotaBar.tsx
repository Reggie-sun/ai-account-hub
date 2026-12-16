import type { QuotaWindow } from '../types';
import { formatResetCountdown } from '../utils/format';

interface QuotaBarProps {
  window: QuotaWindow | null | undefined;
  showReset?: boolean;
  compact?: boolean;
}

export function QuotaBar({ window: win, showReset = false, compact = false }: QuotaBarProps) {
  if (!win || !win.known || win.remaining_percent == null) {
    return (
      <div className="min-w-[88px]">
        <span className="text-[12px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
          暂无数据
        </span>
      </div>
    );
  }

  const rem = Math.max(0, Math.min(100, win.remaining_percent));
  const barColor =
    rem <= 10
      ? 'var(--status-err-bar)'
      : rem <= 30
        ? 'var(--status-warn-bar)'
        : 'var(--status-ok-bar)';
  const textColor =
    rem <= 10
      ? 'var(--status-err)'
      : rem <= 30
        ? 'var(--status-warn)'
        : 'var(--text-primary)';

  return (
    <div className={compact ? 'min-w-[92px]' : 'min-w-[110px]'}>
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-mono-data text-[12.5px] font-medium" style={{ color: textColor }}>
          {Number.isInteger(rem) ? rem : rem.toFixed(1)}%
        </span>
        <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
          剩余
        </span>
      </div>
      <div
        className="mt-1 h-[5px] w-full overflow-hidden rounded-full"
        style={{ backgroundColor: 'var(--bg-hover)' }}
        role="progressbar"
        aria-valuenow={Math.round(rem)}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={`${win.label || '额度'}剩余 ${rem}%`}
      >
        <div
          className="h-full rounded-full transition-[width] duration-200"
          style={{ width: `${rem}%`, backgroundColor: barColor }}
        />
      </div>
      {showReset && win.resets_at && (
        <div className="mt-1 text-[11px] tabular-nums" style={{ color: 'var(--text-muted)' }}>
          {formatResetCountdown(win.resets_at)}重置
        </div>
      )}
    </div>
  );
}
