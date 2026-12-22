import type { DiagnosticsResult, HubSettings, HubSnapshot, LogEntry, PlatformId } from './types';

function readToken(): string {
  const el = document.querySelector<HTMLMetaElement>('meta[name="hub-token"]');
  return el?.content || '';
}

function writeToken(token: string): void {
  let el = document.querySelector<HTMLMetaElement>('meta[name="hub-token"]');
  if (!el) {
    el = document.createElement('meta');
    el.name = 'hub-token';
    document.head.appendChild(el);
  }
  el.content = token;
}

let tokenRefreshPromise: Promise<string | null> | null = null;

async function refreshTokenFromSameOrigin(): Promise<string | null> {
  if (tokenRefreshPromise) return tokenRefreshPromise;
  tokenRefreshPromise = (async () => {
    try {
      const resp = await fetch('/', { cache: 'no-store' });
      if (!resp.ok) return null;
      const html = await resp.text();
      const doc = new DOMParser().parseFromString(html, 'text/html');
      const fresh = doc.querySelector<HTMLMetaElement>('meta[name="hub-token"]')?.content || '';
      if (fresh) {
        writeToken(fresh);
        return fresh;
      }
      return null;
    } catch {
      return null;
    } finally {
      tokenRefreshPromise = null;
    }
  })();
  return tokenRefreshPromise;
}

async function requestJson<T>(url: string, init?: RequestInit, retried = false): Promise<T> {
  const headers: Record<string, string> = {
    'X-Hub-Token': readToken(),
    ...(init?.headers as Record<string, string> | undefined),
  };
  if (init?.body && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  const resp = await fetch(url, { ...init, headers });
  const text = await resp.text();
  const data = text ? JSON.parse(text) : {};
  if (resp.status === 403 && data?.error === 'invalid_token' && !retried) {
    const fresh = await refreshTokenFromSameOrigin();
    if (fresh) {
      return requestJson<T>(url, init, true);
    }
  }
  if (!resp.ok) {
    throw new Error(data?.message || data?.error || `请求失败 (${resp.status})`);
  }
  return data as T;
}

export interface ActionResponse {
  ok: boolean;
  message?: string;
  snapshot?: HubSnapshot;
  results?: Array<{ platform: string; name: string; ok: boolean; message: string }>;
}

export const api = {
  getSnapshot(): Promise<HubSnapshot> {
    return requestJson<HubSnapshot>('/api/snapshot');
  },
  refresh(force = true): Promise<ActionResponse> {
    return requestJson<ActionResponse>('/api/refresh', {
      method: 'POST',
      body: JSON.stringify({ force }),
    });
  },
  platformAction(platform: PlatformId, action: string, payload?: Record<string, unknown>): Promise<ActionResponse> {
    return requestJson<ActionResponse>(`/api/platforms/${platform}/action`, {
      method: 'POST',
      body: JSON.stringify({ action, payload: payload || {} }),
    });
  },
  accountAction(
    platform: PlatformId,
    accountId: string,
    action: string,
    payload?: Record<string, unknown>,
  ): Promise<ActionResponse> {
    return requestJson<ActionResponse>(
      `/api/platforms/${platform}/accounts/${encodeURIComponent(accountId)}/action`,
      {
        method: 'POST',
        body: JSON.stringify({ action, payload: payload || {} }),
      },
    );
  },
  schedulerAction(platform: PlatformId, action: string, payload?: Record<string, unknown>): Promise<ActionResponse> {
    return requestJson<ActionResponse>(`/api/platforms/${platform}/scheduler`, {
      method: 'POST',
      body: JSON.stringify({ action, payload: payload || {} }),
    });
  },
  serviceAction(platform: PlatformId, action: 'start' | 'stop' | 'restart'): Promise<ActionResponse> {
    return requestJson<ActionResponse>(`/api/platforms/${platform}/service`, {
      method: 'POST',
      body: JSON.stringify({ action }),
    });
  },
  stopAllManagedServices(): Promise<ActionResponse> {
    return requestJson<ActionResponse>('/api/services/stop-all', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },
  probeNetworkIps(): Promise<ActionResponse> {
    return requestJson<ActionResponse>('/api/network/probe', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },
  openFixedIpPanel(): Promise<ActionResponse> {
    return requestJson<ActionResponse>('/api/network/open-panel', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },
  getLogs(params: { platform?: string; level?: string; q?: string; limit?: number }): Promise<{ logs: LogEntry[] }> {
    const qs = new URLSearchParams();
    if (params.platform && params.platform !== 'all') qs.set('platform', params.platform);
    if (params.level && params.level !== 'all') qs.set('level', params.level);
    if (params.q) qs.set('q', params.q);
    if (params.limit) qs.set('limit', String(params.limit));
    return requestJson<{ logs: LogEntry[] }>(`/api/logs?${qs.toString()}`);
  },
  updateSettings(patch: Partial<HubSettings> & { autostart_enabled?: boolean }): Promise<ActionResponse> {
    return requestJson<ActionResponse>('/api/settings', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    });
  },
  runDiagnostics(platform: PlatformId): Promise<DiagnosticsResult> {
    return requestJson<DiagnosticsResult>(`/api/diagnostics/${platform}`, {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },
  minimizeToTray(): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>('/api/window/minimize-to-tray', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },
  quitApp(): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>('/api/window/quit', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },
  subscribeEvents(onUpdate: (snap: HubSnapshot) => void, onStatus: (connected: boolean) => void): () => void {
    const es = new EventSource('/api/events');
    es.onopen = () => onStatus(true);
    es.onmessage = (evt) => {
      try {
        const parsed = JSON.parse(evt.data) as HubSnapshot;
        onUpdate(parsed);
        onStatus(true);
      } catch {
        // ignore keepalive parse errors
      }
    };
    es.onerror = () => onStatus(false);
    return () => es.close();
  },
};
