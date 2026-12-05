import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiClientError, createApiClient } from "./api/client";
import {
  type AdminSession,
  clearSession,
  loadSession,
  saveSession,
} from "./auth/session";
import { LoginScreen } from "./components/LoginScreen";
import { type NavSection, Shell } from "./components/Shell";
import { ActivityView } from "./views/ActivityView";
import { AgentsView } from "./views/AgentsView";
import { ApprovalsView } from "./views/ApprovalsView";
import { LocalBridgeView } from "./views/LocalBridgeView";
import { OverviewView } from "./views/OverviewView";
import { SettingsView } from "./views/SettingsView";
import { WorkersView } from "./views/WorkersView";

export function App() {
  const [session, setSession] = useState<AdminSession | null>(() => loadSession());
  const [section, setSection] = useState<NavSection>("overview");

  function handleAuthenticated(next: AdminSession) {
    saveSession(next);
    setSession(next);
  }

  function handleSignOut() {
    clearSession();
    setSession(null);
    setSection("overview");
  }

  if (!session) {
    return <LoginScreen onAuthenticated={handleAuthenticated} />;
  }

  return (
    <AuthenticatedDashboard
      session={session}
      section={section}
      onSelect={setSection}
      onUpdateBridgeUrl={(url) => {
        const updated = { ...session, localBridgeUrl: url };
        saveSession(updated);
        setSession(updated);
      }}
      onSignOut={handleSignOut}
    />
  );
}

interface AuthenticatedProps {
  session: AdminSession;
  section: NavSection;
  onSelect: (section: NavSection) => void;
  onUpdateBridgeUrl: (url: string) => void;
  onSignOut: () => void;
}

function AuthenticatedDashboard({
  session,
  section,
  onSelect,
  onUpdateBridgeUrl,
  onSignOut,
}: AuthenticatedProps) {
  const queryClient = useQueryClient();
  const client = useMemo(
    () => createApiClient(session.apiUrl, session.token),
    [session.apiUrl, session.token],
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

  const workers = workersQuery.data?.items ?? [];
  const jobs = jobsQuery.data?.items ?? [];
  const pendingApprovals =
    statusQuery.data?.jobs_by_status.WAITING_APPROVAL ??
    jobs.filter((job) => job.status === "WAITING_APPROVAL").length;

  const firstError = statusQuery.error ?? workersQuery.error ?? jobsQuery.error;
  const errorMessage = firstError
    ? firstError instanceof ApiClientError
      ? firstError.message
      : "Error consultando la API de PonkiOS."
    : null;

  const refreshing =
    statusQuery.isFetching || workersQuery.isFetching || jobsQuery.isFetching;

  function handleRefresh() {
    void queryClient.invalidateQueries();
  }

  const localSections: NavSection[] = [
    "courses",
    "tasks",
    "calendar",
    "knowledge",
    "integrations",
  ];

  return (
    <Shell
      active={section}
      onSelect={onSelect}
      apiOnline={!statusQuery.isError && Boolean(statusQuery.data)}
      dbOk={statusQuery.data?.database === "ok"}
      pendingApprovals={pendingApprovals}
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
          onNavigate={onSelect}
        />
      )}
      {section === "approvals" && <ApprovalsView client={client} jobs={jobs} />}
      {section === "agents" && <AgentsView client={client} jobs={jobs} />}
      {section === "workers" && <WorkersView client={client} workers={workers} />}
      {section === "activity" && <ActivityView jobs={jobs} />}
      {localSections.includes(section) && (
        <LocalBridgeView section={section} bridgeUrl={session.localBridgeUrl} />
      )}
      {section === "settings" && (
        <SettingsView
          session={session}
          status={statusQuery.data}
          onUpdateBridgeUrl={onUpdateBridgeUrl}
          onSignOut={onSignOut}
        />
      )}
    </Shell>
  );
}
