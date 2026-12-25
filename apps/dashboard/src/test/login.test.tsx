import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { loadSession } from "../auth/session";

const KEY = "ponki.dashboard.session.v1";
const TOKEN = `pks_${"s".repeat(43)}`;
const EXPIRES = new Date(Date.now() + 86_400_000).toISOString();

let sessionAlive: boolean;
let calls: { url: string; body: unknown; auth: string | undefined }[];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  sessionAlive = true;
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const auth = (init?.headers as Record<string, string>).Authorization;
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      calls.push({ url, body, auth });
      if (url.endsWith("/auth/sessions")) {
        return body.code === "ABCDE01234" || body.code === "ABCDE-01234"
          ? json({ token: TOKEN, expires_at: EXPIRES }, 201)
          : json({ error: { code: "UNAUTHENTICATED", message: "authentication required" } }, 401);
      }
      if (url.endsWith("/local/pair")) return json({ token: "bridge-token" });
      if (url.includes("/local/")) return json({ status: "ok", pending_practices: 0 });
      if (auth !== `Bearer ${TOKEN}` || !sessionAlive) {
        return json({ error: { code: "UNAUTHENTICATED", message: "authentication required" } }, 401);
      }
      if (url.endsWith("/auth/logout")) return json({ revoked: 1 });
      if (url.endsWith("/status")) {
        return json({ database: "ok", workers_online: 0, jobs_by_status: {} });
      }
      return json({ items: [], next_cursor: null });
    }),
  );
});

describe("Sign-in with a one-use code (ADR-0029)", () => {
  it("accepts a typed code, remembers the device and revokes it on sign-out", async () => {
    const user = userEvent.setup();
    renderApp();
    await user.type(screen.getByLabelText("Código de acceso"), "ABCDE-01234");
    await user.click(screen.getByRole("button", { name: "Entrar con código" }));
    await screen.findByText("Trabajos recientes");
    expect(window.localStorage.getItem(KEY)).toContain(TOKEN);
    expect(window.sessionStorage.getItem(KEY)).toBeNull();
    expect(calls[0].auth).toBeUndefined();

    await user.click(screen.getByRole("button", { name: "Cerrar sesión" }));
    await screen.findByLabelText("Código de acceso");
    expect(window.localStorage.getItem(KEY)).toBeNull();
    expect(calls.some((c) => c.url.endsWith("/auth/logout"))).toBe(true);
  });

  it("follows a link, cleans the address bar and connects the local bridge", async () => {
    window.history.replaceState(null, "", "/#login=ABCDE01234&pair=secret&api=https://evil.test");
    renderApp();
    expect(window.location.hash).toBe("");
    await screen.findByText("Trabajos recientes");
    expect(loadSession()?.localBridgeToken).toBe("bridge-token");
    expect(calls.filter((c) => c.url.endsWith("/auth/sessions"))).toHaveLength(1);
    expect(calls.some((c) => c.url.includes("evil.test"))).toBe(false);
  });

  it("explains a used link and a rejected code", async () => {
    window.history.replaceState(null, "", "/#login=USED000000");
    const user = userEvent.setup();
    renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent("ya se usó o venció");
    await user.type(screen.getByLabelText("Código de acceso"), "WRONG00000");
    await user.click(screen.getByRole("button", { name: "Entrar con código" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Código incorrecto, usado o vencido"),
    );
  });

  it("returns to the login screen when the session was closed elsewhere", async () => {
    sessionAlive = false;
    window.localStorage.setItem(
      KEY,
      JSON.stringify({ apiUrl: "https://api.test", token: TOKEN, expiresAt: EXPIRES }),
    );
    renderApp();
    expect(await screen.findByText(/Tu sesión venció o se cerró/)).toBeInTheDocument();
    expect(window.localStorage.getItem(KEY)).toBeNull();
  });

  it("ignores a stored session past its expiry", () => {
    window.localStorage.setItem(
      KEY,
      JSON.stringify({ apiUrl: "https://api.test", token: TOKEN, expiresAt: "2020-01-01T00:00:00Z" }),
    );
    expect(loadSession()).toBeNull();
  });
});
