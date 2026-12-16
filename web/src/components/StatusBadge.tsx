import type { AccountRecord } from '../types';

interface StatusBadgeProps {
  status: AccountRecord['status'] | 'running' | 'stopped' | 'planned';
  label: string;
}

export function StatusBadge({ status, label }: StatusBadgeProps) {
  let color = 'var(--text-secondary)';
  let bg = 'var(--bg-subtle)';
  let dot = 'var(--text-muted)';

  if (status === 'available' || status === 'running') {
    color = 'var(--status-ok)';
    bg = 'var(--status-ok-bg)';
    dot = 'var(--status-ok-bar)';
  } else if (status === 'warning' || status === 'limited' || status === 'paused') {
    color = 'var(--status-warn)';
    bg = 'var(--status-warn-bg)';
    dot = 'var(--status-warn-bar)';
  } else if (status === 'exhausted' || status === 'expired') {
    color = 'var(--status-err)';
    bg = 'var(--status-err-bg)';
    dot = 'var(--status-err-bar)';
  } else if (status === 'planned') {
    color = 'var(--status-info)';
    bg = 'var(--status-info-bg)';
    dot = 'var(--status-info)';
  }

  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-[6px] px-2 py-0.5 text-[12px] font-medium whitespace-nowrap"
      style={{ color, backgroundColor: bg }}
    >
      <span
        aria-hidden="true"
        className="inline-block h-1.5 w-1.5 rounded-full shrink-0"
        style={{ backgroundColor: dot }}
      />
      {label}
    </span>
  );
}
