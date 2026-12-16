import { useEffect } from 'react';
import { AlertTriangle, X } from 'lucide-react';

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  bullets?: string[];
  footnote?: string;
  confirmLabel: string;
  danger?: boolean;
  loading?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}

export function ConfirmDialog({
  open,
  title,
  description,
  bullets,
  footnote,
  confirmLabel,
  danger = true,
  loading = false,
  onConfirm,
  onClose,
}: ConfirmDialogProps) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !loading) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, loading, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ backgroundColor: 'rgba(0, 0, 0, 0.54)' }}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !loading) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-dialog-title"
        className="w-full max-w-[460px] rounded-[12px] border p-5"
        style={{
          backgroundColor: 'var(--bg-surface)',
          borderColor: 'var(--border-strong)',
          boxShadow: 'var(--shadow-popover)',
        }}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            {danger && (
              <span
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px]"
                style={{ backgroundColor: 'var(--status-err-bg)', color: 'var(--status-err)' }}
              >
                <AlertTriangle size={16} aria-hidden="true" />
              </span>
            )}
            <h2 id="confirm-dialog-title" className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
              {title}
            </h2>
          </div>
          <button
            type="button"
            aria-label="关闭对话框"
            disabled={loading}
            onClick={onClose}
            className="hub-icon-btn"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        <p className="mt-3 text-[13.5px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          {description}
        </p>

        {bullets && bullets.length > 0 && (
          <ul
            className="mt-3 space-y-1.5 rounded-[8px] border px-3.5 py-2.5 text-[12.5px]"
            style={{
              backgroundColor: 'var(--bg-subtle)',
              borderColor: 'var(--border-subtle)',
              color: 'var(--text-secondary)',
            }}
          >
            {bullets.map((line, i) => (
              <li key={i} className="flex items-start gap-2">
                <span aria-hidden="true" className="mt-1.5 h-1 w-1 shrink-0 rounded-full" style={{ backgroundColor: 'var(--text-muted)' }} />
                <span>{line}</span>
              </li>
            ))}
          </ul>
        )}

        {footnote && (
          <p className="mt-3 text-[12px]" style={{ color: 'var(--text-muted)' }}>
            {footnote}
          </p>
        )}

        <div className="mt-5 flex items-center justify-end gap-2">
          <button type="button" className="hub-btn-secondary" disabled={loading} onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className={danger ? 'hub-btn-danger' : 'hub-btn-primary'}
            disabled={loading}
            onClick={onConfirm}
          >
            {loading ? '正在执行…' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
