import { type FormEvent, useState } from "react";

import { ApiClientError, createApiClient, normalizeBaseUrl } from "../api/client";
import { signInWithCode } from "../auth/login";
import {
  type AdminSession,
  DEFAULT_API_URL,
  DEFAULT_BRIDGE_URL,
} from "../auth/session";
import { BrandMark, Wordmark } from "./Shell";

interface LoginScreenProps {
  onAuthenticated: (session: AdminSession) => void;
  /** A sign-in link is being exchanged. */
  linking?: boolean;
  notice?: string | null;
}

export function LoginScreen({ onAuthenticated, linking = false, notice = null }: LoginScreenProps) {
  const [apiUrl, setApiUrl] = useState(DEFAULT_API_URL);
  const [token, setToken] = useState("");
  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleCode(event: FormEvent) {
    event.preventDefault();
    if (!code.trim()) {
      setError("Escribe el código que te dio el bot.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      onAuthenticated(
        await signInWithCode({ code: code.trim(), pair: null }, normalizeBaseUrl(apiUrl)),
      );
    } catch (err) {
      const rejected = err instanceof ApiClientError && (err.status === 401 || err.status === 422);
      setError(
        rejected
          ? "Código incorrecto, usado o vencido. Pide otro con /entrar."
          : err instanceof ApiClientError
            ? err.message
            : "No se pudo validar el código con la API.",
      );
    } finally {
      setSubmitting(false);
    }
  }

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
                <dd className="mt-1 text-slate-200">30 días por equipo, revocable</dd>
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
              Escribe <code className="text-slate-200">/entrar</code> a tu bot de Telegram y toca el
              botón, o copia aquí el código.
            </p>

            {(error ?? notice) && (
              <div
                role="alert"
                className="mt-5 rounded-lg border border-rose-500/35 bg-rose-500/10 px-3.5 py-2.5 text-sm text-rose-200"
              >
                {error ?? notice}
              </div>
            )}

            <form onSubmit={handleCode} className="mt-7 space-y-5">
              <div>
                <label htmlFor="login-code" className="block text-sm font-medium text-slate-200">
                  Código de acceso
                </label>
                <input
                  id="login-code"
                  type="text"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="ABCDE-01234"
                  autoComplete="one-time-code"
                  autoCapitalize="characters"
                  spellCheck={false}
                  maxLength={16}
                  className="mt-1.5 w-full rounded-lg border border-line bg-sunken px-3.5 py-3 text-center font-mono text-lg uppercase tracking-widest text-fg placeholder:text-faint focus:border-accent focus:outline-none"
                />
                <p className="mt-1.5 text-xs text-faint">
                  Sirve una vez. En tu PC también puedes usar{" "}
                  <code className="text-slate-300">ponki dashboard open</code>.
                </p>
              </div>
              <button
                type="submit"
                disabled={submitting || linking}
                className="w-full rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-ink transition-colors hover:bg-accent-strong disabled:cursor-not-allowed disabled:opacity-60"
              >
                {submitting || linking ? "Entrando..." : "Entrar con código"}
              </button>
            </form>

            <details className="mt-7 border-t border-line pt-5">
              <summary className="cursor-pointer text-sm text-muted hover:text-fg">
                Usar el token de administrador
              </summary>
            <form onSubmit={handleSubmit} className="mt-5 space-y-5">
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

              <button
                type="submit"
                disabled={submitting || linking}
                className="w-full rounded-lg border border-line px-4 py-2.5 text-sm font-semibold text-fg transition-colors hover:border-accent disabled:cursor-not-allowed disabled:opacity-60"
              >
                {submitting ? "Verificando sesión..." : "Entrar al panel"}
              </button>
            </form>
            </details>
          </section>
        </div>
      </main>

      <footer className="border-t border-line px-6 py-4 text-xs text-faint">
        PonkiOS Dashboard v0.6.0. El token de administrador solo se guarda en esta pestaña y
        nunca se envía a terceros.
      </footer>
    </div>
  );
}
