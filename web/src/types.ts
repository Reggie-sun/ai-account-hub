export type PlatformId = 'claude' | 'gpt' | 'antigravity';

export type NavRoute =
  | 'overview'
  | 'accounts/claude'
  | 'accounts/gpt'
  | 'accounts/antigravity'
  | 'scheduler'
  | 'logs'
  | 'settings';

export interface QuotaWindow {
  remaining_percent: number | null;
  used_percent: number | null;
  resets_at: string | null;
  window_minutes: number | null;
  known: boolean;
  label: string;
}

export interface AccountRecord {
  platform: PlatformId;
  id: string;
  slot: number | null;
  alias: string;
  name: string;
  note: string;
  email: string | null;
  masked_email: string;
  display_email: string;
  plan: string | null;
  five_hour: QuotaWindow | null;
  weekly: QuotaWindow | null;
  scoped_windows: QuotaWindow[];
  credits_balance: number | null;
  credits_supported: boolean;
  status: 'available' | 'warning' | 'exhausted' | 'limited' | 'expired' | 'logged_out' | 'paused' | 'disabled' | 'unknown';
  status_label: string;
  error_reason: string | null;
  is_current: boolean;
  in_scheduler: boolean | null;
  enabled: boolean;
  paused: boolean;
  priority: number | null;
  active_sessions: number;
  burn_rate_tps: number | null;
  eta_minutes: number | null;
  last_used_at: string | null;
  updated_at: string | null;
  egress_ip?: string | null;
  egress_label?: string | null;
  capabilities: Record<string, boolean>;
  meta: Record<string, unknown>;
}

export interface ServiceState {
  id: string;
  name: string;
  platform: PlatformId;
  managed_by_hub: boolean;
  installed: boolean;
  running: boolean;
  pid: number | null;
  endpoint: string | null;
  port: number | null;
  uptime_seconds: number | null;
  memory_mb: number | null;
  version: string | null;
  detail: string;
  can_control: boolean;
}

export interface StrategyOption {
  id: string;
  label: string;
  description: string;
  group: string;
}

export interface BranchPin {
  session_id?: string;
  agent_id?: string;
  profile_id?: string;
  profile_name?: string;
  is_subagent?: boolean;
}

export interface ClaudeGuardItem {
  key: string;
  status: 'ok' | 'warn' | 'fail' | 'info';
  detail: string;
}

export interface ClaudeGuardStatus {
  enabled: boolean;
  status: 'ok' | 'warn' | 'fail';
  summary: string;
  source: string;
  checked_at: string;
  critical_failures: string[];
  advisory_warnings: string[];
  telemetry_isolation: boolean;
  items: ClaudeGuardItem[];
}

export interface SchedulerState {
  platform: PlatformId;
  service: ServiceState | null;
  current_strategy: string | null;
  strategies: StrategyOption[];
  secondary_label?: string;
  secondary_strategy?: string;
  secondary_strategies?: StrategyOption[];
  settings: Record<string, unknown>;
  guard?: ClaudeGuardStatus;
  current_account: string | null;
  active_accounts: string[];
  concurrency: number;
  branch_pins: BranchPin[];
  notes: string[];
}

export interface AlertItem {
  id: string;
  platform: PlatformId;
  severity: 'error' | 'warn' | 'info';
  title: string;
  detail: string;
  account_id?: string | null;
  account_name?: string | null;
  timestamp?: string | null;
  action_label?: string | null;
  action_type?: string | null;
}

export interface AdapterDescriptor {
  id: PlatformId;
  name: string;
  brand_icon: string;
  brand_color: string;
  status: 'active' | 'planned';
  version: string;
  description: string;
  capabilities: Record<string, boolean>;
}

export interface SecondaryEgress {
  available: boolean;
  running: boolean;
  ip: string | null;
  proxy: string | null;
  port: number | null;
  label: string;
}

export interface PlatformEgress {
  ip: string | null;
  cli_ip?: string | null;
  probed_ip?: string | null;
  auth_probed_ip?: string | null;
  node: string | null;
  chain?: string[];
  proxy: string | null;
  chrome_proxy?: string | null;
  auth_ip_version?: string | null;
  chat_ip_version?: string | null;
  candidates?: string[];
  aurelis_ip?: string | null;
  aurelis_node?: string | null;
  aurelis_name?: string | null;
  secondary?: SecondaryEgress | null;
}

export interface IpProbeEntry {
  ok: boolean;
  ip: string | null;
  version?: string;
  error?: string | null;
}

export interface IpProbeResult {
  ok: boolean;
  probed_at: string;
  results: Record<string, IpProbeEntry>;
  gcam_network_consistent: boolean | null;
  gcam_network_lines: string[];
}

export interface NetworkState {
  panel_online: boolean;
  panel_url: string;
  checked_at: string;
  effective_chain: string[];
  platforms: Record<PlatformId, PlatformEgress>;
  last_probe?: IpProbeResult;
}

export interface PlatformSnapshot {
  platform: AdapterDescriptor;
  accounts: AccountRecord[];
  services: ServiceState[];
  scheduler: SchedulerState;
  alerts: AlertItem[];
  egress?: PlatformEgress;
  summary: {
    total: number;
    available: number;
    in_scheduler: number;
    current_account: string | null;
    recommended_account?: string | null;
    active_sessions: number;
    last_used_at: string | null;
    service_running: boolean;
    aurelis_personal_running?: boolean;
    fixed_us?: boolean;
  };
  planned?: {
    local_env: {
      desktop_entry_present: boolean;
      detected_path: string | null;
    };
    adapter_file: string;
    contract_methods: Array<{ method: string; role: string; status: string }>;
    planned_columns: string[];
  };
  error: string | null;
}

export interface HubSettings {
  theme: 'dark' | 'light' | 'system';
  density: 'compact' | 'comfortable';
  mask_emails: boolean;
  close_to_tray: boolean;
  start_minimized: boolean;
  refresh_interval_sec: number;
  gpt_dispatch_mode: 'gu' | 'gud' | 'pinned';
  gpt_pinned_slot: number | null;
  claude_guard_enabled?: boolean;
}

export interface AutostartStatus {
  enabled: boolean;
  minimized: boolean;
  path: string;
}

export interface HubSnapshot {
  app: { id: string; name: string; version: string };
  polled_at: string;
  overview: {
    total_accounts: number;
    available_accounts: number;
    running_services: number;
    running_managed_services: number;
    total_managed_services: number;
    active_sessions: number;
    last_used_at: string | null;
    error_count: number;
    warn_count: number;
  };
  network?: NetworkState;
  adapters: AdapterDescriptor[];
  platforms: Record<PlatformId, PlatformSnapshot>;
  services: ServiceState[];
  alerts: AlertItem[];
  settings: HubSettings;
  autostart: AutostartStatus;
}

export interface LogEntry {
  timestamp: string;
  platform: string;
  source: string;
  level: 'info' | 'warn' | 'error';
  message: string;
  detail: string;
  account: string | null;
}

export interface DiagnosticsResult {
  platform: string;
  ok: boolean;
  summary: string;
  lines: string[];
}

export interface ToastMessage {
  id: number;
  kind: 'success' | 'error' | 'info';
  text: string;
}
