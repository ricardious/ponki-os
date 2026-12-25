import { createApiClient } from "../api/client";
import { pairLocalBridge } from "../api/local";
import { type AdminSession, DEFAULT_API_URL, DEFAULT_BRIDGE_URL } from "./session";

export interface LoginLink {
  code: string;
  pair: string | null;
}

/**
 * Read `#login=…&pair=…` and remove it from the address bar at once, before any request.
 * Only the codes are taken from the link: a server address in it would let a hostile link
 * choose where they are sent.
 */
export function takeLoginLink(): LoginLink | null {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const code = params.get("login");
  if (!code) return null;
  window.history.replaceState(null, "", window.location.pathname + window.location.search);
  return { code, pair: params.get("pair") };
}

/** Exchange a one-use code; the bridge is optional and never blocks the sign-in. */
export async function signInWithCode(
  { code, pair }: LoginLink,
  apiUrl: string = DEFAULT_API_URL,
): Promise<AdminSession> {
  const created = await createApiClient(apiUrl, "").createSession(code);
  let localBridgeToken = "";
  if (pair) {
    try {
      localBridgeToken = await pairLocalBridge(DEFAULT_BRIDGE_URL, pair);
    } catch {
      // The bridge may be off: the local views explain how to connect it.
    }
  }
  return {
    apiUrl,
    token: created.token,
    expiresAt: created.expires_at,
    localBridgeUrl: DEFAULT_BRIDGE_URL,
    localBridgeToken,
  };
}
