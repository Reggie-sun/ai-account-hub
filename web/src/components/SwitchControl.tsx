interface SwitchControlProps {
  checked: boolean;
  disabled?: boolean;
  loading?: boolean;
  label: string;
  onChange: (next: boolean) => void;
}

export function SwitchControl({ checked, disabled = false, loading = false, label, onChange }: SwitchControlProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled || loading}
      onClick={() => onChange(!checked)}
      className="hub-switch-btn"
    >
      <span
        aria-hidden="true"
        className="relative inline-flex h-[20px] w-[36px] shrink-0 items-center rounded-full border transition-colors duration-150"
        style={{
          backgroundColor: checked ? 'var(--status-ok-bar)' : 'var(--bg-hover)',
          borderColor: checked ? 'transparent' : 'var(--border-control)',
        }}
      >
        <span
          className="inline-block h-[14px] w-[14px] rounded-full bg-white transition-transform duration-150"
          style={{
            transform: checked ? 'translateX(18px)' : 'translateX(2px)',
            opacity: loading ? 0.65 : 1,
          }}
        />
      </span>
    </button>
  );
}
