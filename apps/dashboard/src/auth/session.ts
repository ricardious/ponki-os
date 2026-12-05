/**
 * Admin session stays strictly in sessionStorage (tab-scoped, cleared on sign-out).
 * Never embedded in bundles, never logged.
 */

export interface AdminSession {
  apiUrl: string;
  token: string;
  localBridgeUrl: string;
  localBridgeToken: string;
}

const STORAGE_KEY = "ponki.dashboard.session.v1";

export const DEFAULT_API_URL = import.meta.env.DEV ? "/api-proxy" : "https://ponki-api.vercel.app";
export const DEFAULT_BRIDGE_URL = "http://127.0.0.1:8766";

export function loadSession(): AdminSession | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<AdminSession>;
    if (typeof parsed.apiUrl !== "string" || typeof parsed.token !== "string" || !parsed.token) {
      return null;
    }
    return {
      apiUrl: parsed.apiUrl,
      token: parsed.token,
      localBridgeUrl:
        typeof parsed.localBridgeUrl === "string" && parsed.localBridgeUrl
          ? parsed.localBridgeUrl
          : DEFAULT_BRIDGE_URL,
      localBridgeToken:
        typeof parsed.localBridgeToken === "string" ? parsed.localBridgeToken : "",
    };
  } catch {
    return null;
  }
}

export function saveSession(session: AdminSession): void {
  window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(session));
}

export function clearSession(): void {
  window.sessionStorage.removeItem(STORAGE_KEY);
}
