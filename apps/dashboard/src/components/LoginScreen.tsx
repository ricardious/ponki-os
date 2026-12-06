import { type FormEvent, useState } from "react";

import { ApiClientError, createApiClient, normalizeBaseUrl } from "../api/client";
import {
  type AdminSession,
  DEFAULT_API_URL,
  DEFAULT_BRIDGE_URL,
} from "../auth/session";
import { BrandMark, Wordmark } from "./Shell";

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
    <div className="flex min-h-screen flex-col bg-ink text-fg">
      <main className="mx-auto flex w-full max-w-5xl flex-1 items-center px-6 py-12">
        <div className="grid w-full gap-14 lg:grid-cols-[1.1fr_0.9fr] lg:items-center">
          <section>
            <div className="flex items-center gap-3">
              <BrandMark className="h-9 w-9" />
              <Wordmark className="text-2xl" />
            </div>

            <h1 className="mt-10 max-w-lg text-3xl font-semibold leading-[1.12] sm:text-[40px]">
              Tu PC hace el trabajo. Tú decides qué se acepta.
              <span
                className="ml-2 inline-block h-[0.9em] w-[0.5em] translate-y-[0.1em] animate-cursor bg-accent"
                aria-hidden="true"
              />
            </h1>

            <p className="mt-5 max-w-md text-[15px] leading-relaxed text-muted">
              Supervisa tus workers, revisa lo que entregan los agentes y aprueba cada resultado
              por su hash. Tus cursos, notas y calificaciones se quedan en tu computadora.
            </p>

            <dl className="mt-10 grid max-w-md grid-cols-2 gap-6 border-t border-line pt-6 text-sm">
              <div>
                <dt className="text-faint">Sesión</dt>
                <dd className="mt-1 text-slate-200">Solo dura en esta pestaña</dd>
              </div>
              <div>
                <dt className="text-faint">Material académico</dt>
                <dd className="mt-1 text-slate-200">Siempre en tu PC</dd>
              </div>
            </dl>
          </section>

          <section className="rounded-xl border border-line bg-panel p-6 sm:p-8">
            <h2 className="text-xl font-semibold">Entrar al panel</h2>
            <p className="mt-1 text-sm text-muted">
              Usa la URL de tu API y tu token de administrador.
            </p>

            <form onSubmit={handleSubmit} className="mt-7 space-y-5">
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
                  className="mt-1.5 w-full rounded-lg border border-line bg-sunken px-3.5 py-2.5 font-mono text-sm text-fg placeholder:text-faint focus:border-accent focus:outline-none"
                />
                <p className="mt-1.5 text-xs text-faint">
                  En desarrollo local usa <code className="text-slate-300">/api-proxy</code> con{" "}
                  <code className="text-slate-300">PONKI_DEV_API_URL</code>.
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
                  className="mt-1.5 w-full rounded-lg border border-line bg-sunken px-3.5 py-2.5 font-mono text-sm text-fg placeholder:text-faint focus:border-accent focus:outline-none"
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
                className="w-full rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-ink transition-colors hover:bg-accent-strong disabled:cursor-not-allowed disabled:opacity-60"
              >
                {submitting ? "Verificando sesión..." : "Entrar al panel"}
              </button>
            </form>
          </section>
        </div>
      </main>

      <footer className="border-t border-line px-6 py-4 text-xs text-faint">
        PonkiOS Dashboard v0.6.0. El token se guarda solo en sessionStorage y nunca se envía a
        terceros.
      </footer>
    </div>
  );
}
