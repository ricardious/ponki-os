import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiClientError, createApiClient } from "./api/client";
import { createLocalBridgeClient } from "./api/local";
import { signInWithCode, takeLoginLink } from "./auth/login";
import {
  type AdminSession,
  clearSession,
  isDashboardSession,
  loadSession,
  saveSession,
} from "./auth/session";
import { LoginScreen } from "./components/LoginScreen";
import { type NavSection, Shell } from "./components/Shell";
import { ActivityView } from "./views/ActivityView";
import { AgentsView } from "./views/AgentsView";
import { ApprovalsView } from "./views/ApprovalsView";
import { QuizzesView } from "./views/QuizzesView";
import { CalendarView } from "./views/CalendarView";
import { CoursesView } from "./views/CoursesView";
import { IntegrationsView } from "./views/IntegrationsView";
import { KnowledgeView } from "./views/KnowledgeView";
import { LocalBridgeView } from "./views/LocalBridgeView";
import { OverviewView } from "./views/OverviewView";
import { PracticeView } from "./views/PracticeView";
import { SettingsView } from "./views/SettingsView";
import { TasksView } from "./views/TasksView";
import { WorkersView } from "./views/WorkersView";

export function App() {
  const [session, setSession] = useState<AdminSession | null>(() => loadSession());
  const [section, setSection] = useState<NavSection>("overview");

  const [linking, setLinking] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  function handleAuthenticated(next: AdminSession) {
    saveSession(next);
    setNotice(null);
    setSession(next);
  }

  function leave(message: string | null) {
    clearSession();
    setNotice(message);
    setSession(null);
    setSection("overview");
  }

  function handleSignOut() {
    if (session && isDashboardSession(session)) {
      // Best effort: signing out here must work even when the API is unreachable.
      void createApiClient(session.apiUrl, session.token)
        .logout()
        .catch(() => undefined);
    }
    leave(null);
  }

  // A link from /entrar or `ponki dashboard open`, on load or in a tab already open.
  useEffect(() => {
    function followLink() {
      const link = takeLoginLink();
      if (!link) return;
      setLinking(true);
      signInWithCode(link)
        .then(handleAuthenticated)
        .catch((err: unknown) =>
          setNotice(
            err instanceof ApiClientError && err.status !== 401 && err.status !== 422
              ? err.message
              : "El enlace ya se usó o venció. Pide otro con /entrar.",
          ),
        )
        .finally(() => setLinking(false));
    }
    followLink();
    window.addEventListener("hashchange", followLink);
    return () => window.removeEventListener("hashchange", followLink);
  }, []);

  if (!session) {
    return (
      <LoginScreen onAuthenticated={handleAuthenticated} linking={linking} notice={notice} />
    );
  }

  return (
    <AuthenticatedDashboard
      session={session}
      section={section}
      onSelect={setSection}
      onUpdateBridge={(url, token) => {
        const updated = { ...session, localBridgeUrl: url, localBridgeToken: token };
        saveSession(updated);
        setSession(updated);
      }}
      onSignOut={handleSignOut}
      onExpired={() => leave("Tu sesión venció o se cerró. Pide otro código con /entrar.")}
    />
  );
}

interface AuthenticatedProps {
  session: AdminSession;
  section: NavSection;
  onSelect: (section: NavSection) => void;
  onUpdateBridge: (url: string, token: string) => void;
  onSignOut: () => void;
  onExpired: () => void;
}

function AuthenticatedDashboard({
  session,
  section,
  onSelect,
  onUpdateBridge,
  onSignOut,
  onExpired,
}: AuthenticatedProps) {
  const queryClient = useQueryClient();
  const [focusApprovalId, setFocusApprovalId] = useState<string | null>(null);
  const client = useMemo(
    () => createApiClient(session.apiUrl, session.token),
    [session.apiUrl, session.token],
  );

  const bridgeEnabled = Boolean(session.localBridgeUrl && session.localBridgeToken);
  const bridge = useMemo(
    () =>
      bridgeEnabled
        ? createLocalBridgeClient(session.localBridgeUrl, session.localBridgeToken)
        : null,
    [bridgeEnabled, session.localBridgeUrl, session.localBridgeToken],
  );

  const statusQuery = useQuery({
    queryKey: ["status", session.apiUrl],
    queryFn: () => client.status(),
    refetchInterval: 30_000,
  });

  const workersQuery = useQuery({
    queryKey: ["workers", session.apiUrl],
    queryFn: () => client.listWorkers(),
    refetchInterval: 30_000,
  });

  const jobsQuery = useQuery({
    queryKey: ["jobs", session.apiUrl],
    queryFn: () => client.listJobs({ limit: 50 }),
    refetchInterval: 15_000,
  });

  const bridgeHealth = useQuery({
    queryKey: ["local", "health", session.localBridgeUrl, session.localBridgeToken],
    queryFn: () => bridge!.health(),
    enabled: bridgeEnabled,
    retry: false,
    refetchInterval: 30_000,
  });

  const bridgeOnline = bridgeEnabled && Boolean(bridgeHealth.data) && !bridgeHealth.isError;

  const coursesQuery = useQuery({
    queryKey: ["local", "courses", session.localBridgeUrl],
    queryFn: () => bridge!.courses(),
    enabled: bridgeOnline && section === "courses",
  });

  const tasksQuery = useQuery({
    queryKey: ["local", "tasks", session.localBridgeUrl],
    queryFn: () => bridge!.tasks(),
    enabled: bridgeOnline && section === "tasks",
  });

  const calendarQuery = useQuery({
    queryKey: ["local", "calendar", session.localBridgeUrl],
    queryFn: () => bridge!.calendar(),
    enabled: bridgeOnline && (section === "calendar" || section === "overview"),
  });

  const knowledgeQuery = useQuery({
    queryKey: ["local", "knowledge", session.localBridgeUrl],
    queryFn: () => bridge!.knowledge(),
    enabled: bridgeOnline && section === "knowledge",
  });

  const integrationsQuery = useQuery({
    queryKey: ["local", "integrations", session.localBridgeUrl],
    queryFn: () => bridge!.integrations(),
    enabled: bridgeOnline && section === "integrations",
  });

  const practiceQuery = useQuery({
    queryKey: ["local", "practice-list", session.localBridgeUrl],
    queryFn: () => bridge!.practiceList(),
    enabled: bridgeOnline && section === "practice",
  });

  const pendingPractices =
    practiceQuery.data?.pending_count ?? bridgeHealth.data?.pending_practices ?? 0;

  const workers = workersQuery.data?.items ?? [];
  const jobs = jobsQuery.data?.items ?? [];
  const pendingApprovals =
    statusQuery.data?.jobs_by_status.WAITING_APPROVAL ??
    jobs.filter((job) => job.status === "WAITING_APPROVAL").length;

  const firstError = statusQuery.error ?? workersQuery.error ?? jobsQuery.error;
  const expired =
    isDashboardSession(session) &&
    firstError instanceof ApiClientError &&
    firstError.status === 401;
  useEffect(() => {
    if (expired) onExpired();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- onExpired is recreated each render
  }, [expired]);

  const errorMessage = firstError
    ? firstError instanceof ApiClientError
      ? firstError.message
      : "Error consultando la API de PonkiOS."
    : null;

  const bridgeError =
    bridgeHealth.error instanceof ApiClientError
      ? bridgeHealth.error.message
      : bridgeHealth.error
        ? "Error conectando con el puente local."
        : null;

  const refreshing =
    statusQuery.isFetching ||
    workersQuery.isFetching ||
    jobsQuery.isFetching ||
    bridgeHealth.isFetching;

  function handleRefresh() {
    void queryClient.invalidateQueries();
  }

  function renderLocalSection() {
    if (!bridgeOnline) {
      return (
        <LocalBridgeView
          section={section}
          bridgeUrl={session.localBridgeUrl}
          bridgeToken={session.localBridgeToken}
          bridgeError={bridgeEnabled ? bridgeError : null}
          onConnectBridge={onUpdateBridge}
        />
      );
    }
    if (section === "courses") {
      return coursesQuery.data ? (
        <CoursesView data={coursesQuery.data} />
      ) : (
        <p className="text-sm text-muted">Cargando cursos locales...</p>
      );
    }
    if (section === "tasks") {
      return tasksQuery.data ? (
        <TasksView data={tasksQuery.data} />
      ) : (
        <p className="text-sm text-muted">Cargando tareas locales...</p>
      );
    }
    if (section === "calendar") {
      return calendarQuery.data ? (
        <CalendarView data={calendarQuery.data} />
      ) : (
        <p className="text-sm text-muted">Cargando calendario y plan semanal...</p>
      );
    }
    if (section === "knowledge") {
      return knowledgeQuery.data ? (
        <KnowledgeView data={knowledgeQuery.data} />
      ) : (
        <p className="text-sm text-muted">Cargando base de conocimiento...</p>
      );
    }
    if (section === "integrations") {
      return integrationsQuery.data ? (
        <IntegrationsView data={integrationsQuery.data} />
      ) : (
        <p className="text-sm text-muted">Cargando estado de integraciones...</p>
      );
    }
    if (section === "practice" && bridge) {
      return practiceQuery.data ? (
        <PracticeView bridge={bridge} data={practiceQuery.data} />
      ) : (
        <p className="text-sm text-muted">Cargando prácticas locales...</p>
      );
    }
    return null;
  }

  const isLocalSection =
    section === "courses" ||
    section === "tasks" ||
    section === "calendar" ||
    section === "knowledge" ||
    section === "integrations" ||
    section === "practice";

  return (
    <Shell
      active={section}
      onSelect={onSelect}
      apiOnline={!statusQuery.isError && Boolean(statusQuery.data)}
      dbOk={statusQuery.data?.database === "ok"}
      bridgeOnline={bridgeOnline}
      pendingApprovals={pendingApprovals}
      pendingPractices={pendingPractices}
      onRefresh={handleRefresh}
      refreshing={refreshing}
      onSignOut={onSignOut}
    >
      {section === "overview" && (
        <OverviewView
          status={statusQuery.data}
          workers={workers}
          jobs={jobs}
          loading={statusQuery.isLoading}
          error={errorMessage}
          bridgeOnline={bridgeOnline}
          upcoming={calendarQuery.data?.events ?? null}
          onNavigate={onSelect}
          onOpenApproval={(jobId) => {
            setFocusApprovalId(jobId);
            onSelect("approvals");
          }}
        />
      )}
      {section === "approvals" && (
        <ApprovalsView
          key={focusApprovalId ?? "default"}
          client={client}
          jobs={jobs}
          initialSelectedId={focusApprovalId}
        />
      )}
      {section === "agents" && <AgentsView client={client} jobs={jobs} />}
      {section === "quizzes" && <QuizzesView client={client} workers={workers} />}
      {section === "workers" && <WorkersView client={client} workers={workers} />}
      {section === "activity" && <ActivityView jobs={jobs} />}
      {isLocalSection && renderLocalSection()}
      {section === "settings" && (
        <SettingsView
          session={session}
          status={statusQuery.data}
          bridgeOnline={bridgeOnline}
          onUpdateBridge={onUpdateBridge}
          onSignOut={onSignOut}
        />
      )}
    </Shell>
  );
}
