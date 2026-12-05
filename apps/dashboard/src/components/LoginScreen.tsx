import { type FormEvent, useState } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";

import { ApiClientError, createApiClient, normalizeBaseUrl } from "../api/client";
import {
  type AdminSession,
  DEFAULT_API_URL,
  DEFAULT_BRIDGE_URL,
} from "../auth/session";

interface LoginScreenProps {
  onAuthenticated: (session: AdminSession) => void;
}

export function LoginScreen({ onAuthenticated }: LoginScreenProps) {
  const [apiUrl, setApiUrl] = useState(DEFAULT_API_URL);
  const [token, setToken] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const cleanedUrl = normalizeBaseUrl(apiUrl);
    const cleanedToken = token.trim();
    if (!cleanedUrl) {
      setError("Indica la URL de la API de PonkiOS.");
      return;
    }
    if (!cleanedToken) {
      setError("Introduce tu token de administrador.");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const client = createApiClient(cleanedUrl, cleanedToken);
      await client.status();
      onAuthenticated({
        apiUrl: cleanedUrl,
        token: cleanedToken,
        localBridgeUrl: DEFAULT_BRIDGE_URL,
        localBridgeToken: "",
      });
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(err.message);
      } else {
        setError("No se pudo validar la sesión con la API.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen bg-[#070812] text-[#E6E8F5] flex flex-col justify-between">
      <div className="h-[2px] w-full bg-gradient-to-r from-[#8B5CF6] via-[#2563EB] to-[#38BDF8]" />

      <main className="mx-auto flex w-full max-w-5xl flex-1 items-center px-6 py-12">
        <div className="grid w-full gap-12 lg:grid-cols-[1.1fr_0.9fr] lg:items-center">
          <section className="space-y-6">
            <div className="inline-flex items-center gap-2 rounded-md border border-[#232744] bg-[#0F1121] px-3 py-1 text-xs text-[#A5B4FC]">
              <ShieldCheck className="h-3.5 w-3.5 text-[#38BDF8]" />
              Plano de control personal
            </div>

            <h1 className="text-4xl font-semibold leading-tight text-white sm:text-5xl">
              PonkiOS
            </h1>

            <p className="max-w-lg text-base leading-relaxed text-slate-300">
              Supervisa tus workers locales, revisa y aprueba resultados de agentes ligados por
              SHA-256 y coordina tu entorno académico sin exponer datos privados en la nube.
            </p>

            <dl className="grid max-w-md grid-cols-2 gap-6 border-t border-[#232744] pt-6 text-sm">
              <div>
                <dt className="text-slate-400">Sesión en navegador</dt>
                <dd className="mt-1 font-medium text-slate-100">Solo pestaña activa</dd>
              </div>
              <div>
                <dt className="text-slate-400">Material académico</dt>
                <dd className="mt-1 font-medium text-slate-100">Siempre en tu PC</dd>
              </div>
            </dl>
          </section>

          <section className="rounded-xl border border-[#232744] bg-[#0F1121] p-6 sm:p-8">
            <div className="mb-6 flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-[#8B5CF6]/40 bg-[#8B5CF6]/15 text-[#C4B5FD]">
                <KeyRound className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-lg font-semibold text-white">Conectar con la API</h2>
                <p className="text-sm text-slate-400">
                  Se valida contra <code className="text-slate-300">/api/v1/status</code>.
                </p>
              </div>
            </div>

            <form onSubmit={handleSubmit} className="space-y-5">
              <div>
                <label htmlFor="api-url" className="block text-sm font-medium text-slate-200">
                  URL de la API
                </label>
                <input
                  id="api-url"
                  type="text"
                  value={apiUrl}
                  onChange={(e) => setApiUrl(e.target.value)}
                  placeholder="https://ponki-api.vercel.app"
                  autoComplete="url"
                  className="mt-1.5 w-full rounded-lg border border-[#232744] bg-[#070812] px-3.5 py-2.5 font-mono text-sm text-white placeholder:text-slate-500 focus:border-[#38BDF8] focus:outline-none"
                />
                <p className="mt-1.5 text-xs text-slate-400">
                  En desarrollo local usa <code className="text-slate-300">/api-proxy</code> junto
                  con <code className="text-slate-300">PONKI_DEV_API_URL</code>.
                </p>
              </div>

              <div>
                <label htmlFor="admin-token" className="block text-sm font-medium text-slate-200">
                  Token de administrador
                </label>
                <input
                  id="admin-token"
                  type="password"
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  placeholder="pka_..."
                  autoComplete="off"
                  className="mt-1.5 w-full rounded-lg border border-[#232744] bg-[#070812] px-3.5 py-2.5 font-mono text-sm text-white placeholder:text-slate-500 focus:border-[#8B5CF6] focus:outline-none"
                />
              </div>

              {error && (
                <div
                  role="alert"
                  className="rounded-lg border border-rose-500/35 bg-rose-500/10 px-3.5 py-2.5 text-sm text-rose-200"
                >
                  {error}
                </div>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="w-full rounded-lg bg-[#2563EB] px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-[#1D4ED8] disabled:cursor-not-allowed disabled:opacity-60"
              >
                {submitting ? "Verificando sesión..." : "Entrar al panel"}
              </button>
            </form>
          </section>
        </div>
      </main>

      <footer className="border-t border-[#232744]/70 px-6 py-4 text-xs text-slate-500">
        PonkiOS Dashboard v0.6.0 — el token se guarda solo en sessionStorage y nunca se envía a
        terceros.
      </footer>
    </div>
  );
}
