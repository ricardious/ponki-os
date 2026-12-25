/**
 * Two kinds of credential, two lifetimes (ADR-0029):
 *  - a dashboard session (pks_) expires and can be revoked, so it survives closing the browser;
 *  - the administrator token (pka_) does neither, so it stays in this tab only.
 * Neither is ever embedded in the bundle or logged.
 */

export interface AdminSession {
  apiUrl: string;
  token: string;
  localBridgeUrl: string;
  localBridgeToken: string;
  /** Only for dashboard sessions. */
  expiresAt?: string;
}

const STORAGE_KEY = "ponki.dashboard.session.v1";

export const DEFAULT_API_URL = import.meta.env.DEV ? "/api-proxy" : "https://ponki-api.vercel.app";
export const DEFAULT_BRIDGE_URL = "http://127.0.0.1:8766";

export function isDashboardSession(session: Pick<AdminSession, "token">): boolean {
  return session.token.startsWith("pks_");
}

function parseSession(raw: string | null): AdminSession | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<AdminSession>;
    if (typeof parsed.apiUrl !== "string" || typeof parsed.token !== "string" || !parsed.token) {
      return null;
    }
    const expiresAt = typeof parsed.expiresAt === "string" ? parsed.expiresAt : undefined;
    if (expiresAt && !(Date.parse(expiresAt) > Date.now())) return null;
    return {
      apiUrl: parsed.apiUrl,
      token: parsed.token,
      localBridgeUrl:
        typeof parsed.localBridgeUrl === "string" && parsed.localBridgeUrl
          ? parsed.localBridgeUrl
          : DEFAULT_BRIDGE_URL,
      localBridgeToken:
        typeof parsed.localBridgeToken === "string" ? parsed.localBridgeToken : "",
      ...(expiresAt ? { expiresAt } : {}),
    };
  } catch {
    return null;
  }
}

export function loadSession(): AdminSession | null {
  try {
    return (
      parseSession(window.sessionStorage.getItem(STORAGE_KEY)) ??
      parseSession(window.localStorage.getItem(STORAGE_KEY))
    );
  } catch {
    return null;
  }
}

export function saveSession(session: AdminSession): void {
  clearSession();
  const storage = isDashboardSession(session) ? window.localStorage : window.sessionStorage;
  storage.setItem(STORAGE_KEY, JSON.stringify(session));
}

export function clearSession(): void {
  window.sessionStorage.removeItem(STORAGE_KEY);
  window.localStorage.removeItem(STORAGE_KEY);
}
