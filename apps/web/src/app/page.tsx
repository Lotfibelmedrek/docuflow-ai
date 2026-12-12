
"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useRouter } from "next/navigation";

import {
  LayoutDashboard,
  Files,
  Workflow,
  Bot,
  ChartLine,
  Settings,
  Bell,
  Plus,
  Upload,
  ArrowUpRight,
  CheckCircle2,
  AlertCircle,
  MoreHorizontal,
  ChevronDown,
  Sparkles,
  ShieldCheck,
  Menu,
  X,
  LogOut,
  Type,
} from "lucide-react";

import ApiStatus from "@/components/ApiStatus";
import DocumentsPanel from "@/components/documents/DocumentsPanel";
import SettingsPanel from "@/components/settings/SettingsPanel";
import {
  getDocumentStats,
  type DocumentStats,
} from "@/lib/documents";

// ============================================
// TYPES
// ============================================

type Workspace = {
  id: string;
  name: string;
  slug: string;
  role: string;
};

type AuthenticatedUser = {
  id: string;
  email: string;
  full_name: string;
  is_verified: boolean;
  workspaces: Workspace[];
};

type SessionState =
  | "checking"
  | "authenticated"
  | "unauthenticated"
  | "error";

function formatCount(value: number): string {
  return value.toLocaleString("en-US");
}

function formatRelativeTime(value: string | null): string {
  if (!value) {
    return "";
  }

  const diffMs = Date.now() - new Date(value).getTime();

  if (Number.isNaN(diffMs)) {
    return "";
  }

  const seconds = Math.floor(diffMs / 1000);

  if (seconds < 60) {
    return "just now";
  }

  const minutes = Math.floor(seconds / 60);

  if (minutes < 60) {
    return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  }

  const hours = Math.floor(minutes / 60);

  if (hours < 24) {
    return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  }

  const days = Math.floor(hours / 24);

  return `${days} day${days === 1 ? "" : "s"} ago`;
}

// ============================================
// NAVIGATION
// ============================================

const navItems = [
  { label: "Overview", icon: LayoutDashboard },
  { label: "Documents", icon: Files },
  { label: "Processing", icon: Workflow },
  { label: "AI Assistant", icon: Bot },
  { label: "Analytics", icon: ChartLine },
  { label: "Settings", icon: Settings },
];

// ============================================
// REUSABLE COMPONENTS// ============================================
// REUSABLE COMPONENTS
// ============================================

// ============================================
// DASHBOARD PAGE// ============================================
// DASHBOARD PAGE
// ============================================

export default function DashboardPage() {
  const router = useRouter();

  // ------------------------------------------
  // SESSION STATE
  // ------------------------------------------

  const [sessionState, setSessionState] =
    useState<SessionState>("checking");

  const [currentUser, setCurrentUser] =
    useState<AuthenticatedUser | null>(null);

  const [sessionError, setSessionError] = useState("");

  // ------------------------------------------
  // DASHBOARD STATE
  // ------------------------------------------

  const [activeSection, setActiveSection] =
    useState("Overview");

  const [sidebarOpen, setSidebarOpen] =
    useState(false);

  const [activeWorkspaceId, setActiveWorkspaceId] =
    useState<string | null>(null);

  const [documentStats, setDocumentStats] =
    useState<DocumentStats | null>(null);

  const [logoutLoading, setLogoutLoading] =
    useState(false);

  // ==========================================
  // AUTHENTICATION CHECK
  // ==========================================

  const checkSessionRef = useRef<
    ((signal?: AbortSignal) => Promise<void>) | null
  >(null);

  const checkSession = useCallback(async (signal?: AbortSignal) => {
    try {
      const response = await fetch("/api/auth/me", {
        method: "GET",
        credentials: "same-origin",
        cache: "no-store",
        signal,
      });

      if (response.status === 401) {
        setSessionState("unauthenticated");
        router.replace("/login");
        return;
      }

      if (response.status === 403) {
        const data = await response.json().catch(() => null);

        setSessionState("unauthenticated");

        if (data?.detail?.code === "email_not_verified") {
          router.replace("/check-email");
        } else {
          router.replace("/login");
        }

        return;
      }

      if (response.status === 409) {
        // The backend signals a concurrent refresh that is still rotating.
        // Retry once with the session state that was persisted meanwhile.
        await new Promise((resolve) => setTimeout(resolve, 300));

        return checkSessionRef.current?.(signal);
      }

      if (!response.ok) {
        throw new Error(
          `Session verification failed: ${response.status}`
        );
      }

      const userData =
        (await response.json()) as AuthenticatedUser;

      if (!userData.id || !userData.email) {
        throw new Error("Invalid user session response.");
      }

      setCurrentUser(userData);
      setSessionState("authenticated");

    } catch (error) {
      if (error instanceof Error && error.name === "AbortError") {
        return;
      }

      console.error("Session verification error:", error);

      setSessionError(
        "Unable to verify your session. Please check that the backend is running."
      );

      setSessionState("error");
    }
  }, [router]);

  useEffect(() => {
    const controller = new AbortController();

    checkSessionRef.current = checkSession;

    // The session check is asynchronous: state is only updated after
    // the request resolves, not during the effect's synchronous phase.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void checkSession(controller.signal);

    return () => {
      controller.abort();
    };
  }, [checkSession]);

  useEffect(() => {
    const workspaceId =
      activeWorkspaceId ?? currentUser?.workspaces?.[0]?.id;

    if (!workspaceId) {
      return;
    }

    let cancelled = false;

    async function loadStats() {
      const result = await getDocumentStats(workspaceId as string);

      if (!cancelled && result.status === 200 && result.data) {
        setDocumentStats(result.data);
      }
    }

    void loadStats();

    const timer = setInterval(() => {
      void loadStats();
    }, 30000);

    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [activeWorkspaceId, currentUser]);

  // ==========================================
  // LOGOUT
  // ==========================================

  async function handleLogout() {
    if (logoutLoading) return;

    setLogoutLoading(true);

    try {
      const response = await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
      });

      if (!response.ok) {
        throw new Error("Unable to end your session.");
      }

      setCurrentUser(null);

      router.replace("/login");
      router.refresh();

    } catch (error) {
      console.error("Logout error:", error);

      alert(
        "Logout failed. Please try again."
      );

    } finally {
      setLogoutLoading(false);
    }
  }

  // ==========================================
  // NAVIGATION  // ==========================================
  // NAVIGATION
  // ==========================================

  function handleNavigation(section: string) {
    setActiveSection(section);
    setSidebarOpen(false);
  }

  // ==========================================
  // SESSION LOADING SCREEN
  // ==========================================

  if (sessionState === "checking") {
    return (
      <div className="auth-loading">
        <div className="auth-loading-spinner" />

        <h2>DocuFlow AI</h2>

        <p>
          Verifying your workspace...
        </p>
      </div>
    );
  }

  // ==========================================
  // UNAUTHENTICATED
  // ==========================================

  if (sessionState === "unauthenticated") {
    return null;
  }

  // ==========================================
  // SESSION ERROR
  // ==========================================

  if (sessionState === "error") {
    return (
      <div className="auth-loading">
        <AlertCircle
          size={38}
          color="#dc6262"
        />

        <h2>Connection unavailable</h2>

        <p>{sessionError}</p>

        <button
          className="primary-button"
          onClick={() => void checkSession()}
        >
          Try again
        </button>
      </div>
    );
  }

  // ==========================================
  // CURRENT USER INFORMATION
  // ==========================================

  const userName =
    currentUser?.full_name?.trim() || "User";

  const firstName =
    userName.split(" ")[0];

  const userInitials =
    userName
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0].toUpperCase())
      .join("") || "U";

  const activeWorkspace =
    currentUser?.workspaces?.find(
      (workspace) => workspace.id === activeWorkspaceId,
    ) ?? currentUser?.workspaces?.[0] ?? null;

  const workspaceName =
    activeWorkspace?.name || "My Workspace";

  const workspaceRole =
    activeWorkspace?.role || "Member";

  const canManageDocuments =
    workspaceRole === "owner" ||
    workspaceRole === "admin" ||
    workspaceRole === "operator";

  const userEmail =
    currentUser?.email || "";

  // ==========================================
  // MAIN DASHBOARD
  // ==========================================

  return (
    <div className="app-shell">

      {/* MOBILE OVERLAY */}

      {sidebarOpen && (
        <button
          className="mobile-overlay"
          aria-label="Close navigation"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      {/* =====================================
          SIDEBAR
      ===================================== */}

      <aside
        className={`sidebar ${
          sidebarOpen ? "sidebar-open" : ""
        }`}
      >

        {/* BRAND */}

        <div className="brand">
          <div className="brand-mark">
            <Files size={22} />
          </div>

          <div className="brand-text">
            <span className="brand-name">
              docuflow<span>.ai</span>
            </span>

            <span className="brand-subtitle">
              INTELLIGENCE PLATFORM
            </span>
          </div>

          <button
            className="close-sidebar"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close sidebar"
          >
            <X size={19} />
          </button>
        </div>

        {/* WORKSPACE */}

        <div className="workspace-label">
          WORKSPACE
        </div>

        {currentUser?.workspaces &&
        currentUser.workspaces.length > 1 ? (
          <select
            className="workspace-switcher mt-2 h-9 w-full rounded-lg border border-[#e9ecf2] bg-white px-3 text-sm outline-none"
            value={activeWorkspace?.id ?? ""}
            onChange={(event) =>
              setActiveWorkspaceId(event.target.value)
            }
            aria-label="Select workspace"
          >
            {currentUser.workspaces.map((workspace) => (
              <option
                key={workspace.id}
                value={workspace.id}
              >
                {workspace.name}
              </option>
            ))}
          </select>
        ) : null}

        <nav className="sidebar-nav">

          {navItems.map((item) => {
            const Icon = item.icon;

            const isActive =
              activeSection === item.label;

            return (
              <button
                key={item.label}
                className={`nav-item ${
                  isActive ? "active" : ""
                }`}
                onClick={() =>
                  handleNavigation(item.label)
                }
              >
                <Icon
                  size={19}
                  strokeWidth={1.8}
                />

                <span>{item.label}</span>

                {item.label === "Documents" && documentStats ? (
                  <span className="nav-count">
                    {formatCount(documentStats.total)}
                  </span>
                ) : null}
              </button>
            );
          })}

        </nav>

        <div className="sidebar-spacer" />

        {/* UPGRADE CARD */}

        <div className="sidebar-upgrade">
          <div className="upgrade-icon">
            <Sparkles size={18} />
          </div>

          <strong>Unlock more with AI</strong>

          <p>
            Discover intelligent document workflows.
          </p>

          <button
            onClick={() =>
              handleNavigation("AI Assistant")
            }
          >
            Explore features
            <ArrowUpRight size={14} />
          </button>
        </div>

        {/* CURRENT USER */}

        <div className="profile">

          <div className="avatar">
            {userInitials}
          </div>

          <div className="profile-info">
            <strong>{userName}</strong>

            <span>
              {workspaceRole} · {workspaceName}
            </span>
          </div>

          <button
            className="profile-menu"
            aria-label="Log out"
            title="Log out"
            disabled={logoutLoading}
            onClick={() => void handleLogout()}
          >
            <LogOut size={19} />
          </button>

        </div>

      </aside>

      {/* =====================================
          MAIN AREA
      ===================================== */}

      <main className="main-area">

        {/* TOPBAR */}

        <header className="topbar">

          <div className="topbar-left">

            <button
              className="mobile-menu"
              aria-label="Open navigation"
              onClick={() => setSidebarOpen(true)}
            >
              <Menu size={21} />
            </button>

            <span className="breadcrumb-muted">
              Workspace
            </span>

            <span className="breadcrumb-separator">
              /
            </span>

            <strong>
              {activeSection}
            </strong>

          </div>

          <div className="topbar-actions">

            {/* BACKEND STATUS */}

            <ApiStatus />

            {/* LANGUAGE PLACEHOLDER */}

            <div className="language-select">
              <span>EN</span>
              <ChevronDown size={14} />
            </div>

            {/* NOTIFICATIONS */}

            <button
              className="icon-button"
              aria-label="Notifications"
            >
              <Bell size={19} />
              <span className="notification-dot" />
            </button>

            {/* USER */}

            <div
              className="topbar-avatar"
              title={userEmail}
            >
              {userInitials}
            </div>

          </div>
        </header>

        {/* ===================================
            OVERVIEW
        =================================== */}

        {activeSection === "Overview" ? (

          <div className="page-content">

            {/* WELCOME */}

            <div className="welcome-row">

              <div>

                <div className="eyebrow">
                  <span className="eyebrow-dot" />

                  YOUR DOCUMENT WORKSPACE
                </div>

                <h1>
                  Welcome back, {firstName}
                  <span> ✦</span>
                </h1>

                <p className="page-description">
                  Here&apos;s what&apos;s happening with your
                  documents today.
                </p>

              </div>

              <div className="welcome-actions">

                <button
                  className="primary-button"
                  onClick={() =>
                    handleNavigation("Documents")
                  }
                >
                  <Plus size={18} />
                  Upload document
                </button>

              </div>

            </div>

            {/* DEMO DATA NOTICE */}

            <div className="demo-notice">

              <AlertCircle size={16} />

              <span>
                Live workspace statistics, computed from your
                documents.
              </span>

            </div>

            {/* STATISTICS */}

            <section className="stats-grid">

              {/* TOTAL DOCUMENTS */}

              <div className="stat-card">

                <div className="stat-top">
                  <span>Total documents</span>

                  <div className="stat-icon blue">
                    <Files size={19} />
                  </div>
                </div>

                <div className="stat-value">
                  {documentStats
                    ? formatCount(documentStats.total)
                    : "—"}
                </div>

                <div className="stat-footer">
                  <span className="trend-positive">
                    {documentStats
                      ? `${formatCount(documentStats.total_pages)} page${documentStats.total_pages === 1 ? "" : "s"}`
                      : "—"}
                  </span>

                  <span>indexed</span>
                </div>

              </div>

              {/* PROCESSED */}

              <div className="stat-card">

                <div className="stat-top">
                  <span>Processed</span>

                  <div className="stat-icon green">
                    <CheckCircle2 size={19} />
                  </div>
                </div>

                <div className="stat-value">
                  {documentStats
                    ? formatCount(documentStats.by_status.processed)
                    : "—"}
                </div>

                <div className="stat-footer">
                  <span className="trend-positive">
                    {documentStats
                      ? `${documentStats.processed_percentage.toFixed(1)}%`
                      : "—"}
                  </span>

                  <span>of all documents</span>
                </div>

              </div>

              {/* NEEDS REVIEW */}

              <div className="stat-card">

                <div className="stat-top">
                  <span>Needs review</span>

                  <div className="stat-icon orange">
                    <AlertCircle size={19} />
                  </div>
                </div>

                <div className="stat-value">
                  {documentStats
                    ? formatCount(documentStats.by_status.failed)
                    : "—"}
                </div>

                <div className="stat-footer">
                  <span className="trend-neutral">
                    Pending
                  </span>

                  <span>human verification</span>
                </div>

              </div>

              {/* WORDS EXTRACTED */}

              <div className="stat-card">

                <div className="stat-top">
                  <span>Words extracted</span>

                  <div className="stat-icon purple">
                    <Type size={19} />
                  </div>
                </div>

                <div className="stat-value">
                  {documentStats
                    ? formatCount(documentStats.total_words)
                    : "—"}
                </div>

                <div className="stat-footer">
                  <span className="trend-positive">
                    {documentStats
                      ? `${formatCount(documentStats.ocr_count)} OCR`
                      : "—"}
                  </span>

                  <span>
                    vs{" "}
                    {documentStats
                      ? formatCount(documentStats.native_count)
                      : "—"}{" "}
                    native
                  </span>
                </div>

              </div>

            </section>

            {/* MAIN CONTENT GRID */}

            <section className="content-grid">

              {/* DOCUMENT TABLE */}

              <DocumentsPanel
                organizationId={activeWorkspace?.id ?? ""}
                organizationName={workspaceName}
                canUpload={canManageDocuments}
                canDelete={canManageDocuments}
                compact
                onViewAll={() =>
                  handleNavigation("Documents")
                }
              />

              {/* RIGHT COLUMN */}

              <div className="right-column">

                {/* PROCESSING OVERVIEW */}

                <div className="panel processing-panel">

                  <div className="panel-header">

                    <div>
                      <h2>Processing overview</h2>

                      <p>
                        Current document activity.
                      </p>
                    </div>

                    <button
                      className="row-menu"
                      aria-label="Processing options"
                    >
                      <MoreHorizontal size={19} />
                    </button>

                  </div>

                  <div className="processing-number">
                    {documentStats
                      ? `${documentStats.processed_percentage.toFixed(1)}%`
                      : "—"}
                  </div>

                  <div className="progress-track">
                    <div
                      className="progress-fill"
                      style={{
                        width: `${documentStats?.processed_percentage ?? 0}%`,
                      }}
                    />
                  </div>

                  <div className="progress-labels">
                    <span>
                      {documentStats
                        ? `${formatCount(documentStats.by_status.processed)} processed`
                        : "—"}
                    </span>
                    <span>
                      {documentStats
                        ? `${formatCount(documentStats.total)} total`
                        : "—"}
                    </span>
                  </div>

                  <div className="processing-breakdown">

                    <div>
                      <span className="legend-dot green-dot" />
                      <span>Completed</span>
                      <strong>
                        {documentStats
                          ? formatCount(
                              documentStats.by_status.processed,
                            )
                          : "—"}
                      </strong>
                    </div>

                    <div>
                      <span className="legend-dot orange-dot" />
                      <span>In review</span>
                      <strong>
                        {documentStats
                          ? formatCount(documentStats.by_status.failed)
                          : "—"}
                      </strong>
                    </div>

                    <div>
                      <span className="legend-dot gray-dot" />
                      <span>Other / pending</span>
                      <strong>
                        {documentStats
                          ? formatCount(
                              documentStats.by_status.uploaded +
                                documentStats.by_status.processing,
                            )
                          : "—"}
                      </strong>
                    </div>

                  </div>

                </div>

                {/* RECENT ACTIVITY */}

                <div className="panel activity-panel">

                  <div className="panel-header">

                    <div>
                      <h2>Recent activity</h2>

                      <p>
                        Latest workspace events.
                      </p>
                    </div>

                  </div>

                  <div className="activity-list">

                    {(documentStats?.recent_documents ?? []).map(
                      (document) => {
                        const isProcessed =
                          document.status === "processed";
                        const isFailed = document.status === "failed";
                        const ActivityIcon = isProcessed
                          ? CheckCircle2
                          : isFailed
                            ? AlertCircle
                            : Upload;
                        const tone = isProcessed
                          ? "green"
                          : isFailed
                            ? "orange"
                            : "blue";
                        const title = isProcessed
                          ? "Document processed"
                          : isFailed
                            ? "Processing failed"
                            : "New document uploaded";

                        return (
                          <div
                            className="activity-item"
                            key={document.id}
                          >
                            <div
                              className={`activity-icon ${tone}`}
                            >
                              <ActivityIcon size={16} />
                            </div>

                            <div className="activity-copy">
                              <strong>{title}</strong>

                              <span>{document.filename}</span>

                              <small>
                                {formatRelativeTime(
                                  document.processed_at ??
                                    document.created_at,
                                )}
                              </small>
                            </div>
                          </div>
                        );
                      },
                    )}

                    {!documentStats?.recent_documents?.length ? (
                      <p>No document activity yet.</p>
                    ) : null}

                  </div>

                </div>

              </div>

            </section>

            {/* FOOTER */}

            <footer className="dashboard-footer">

              <span>
                © 2026 DocuFlow AI
              </span>

              <span>
                <ShieldCheck size={14} />
                Intelligent document management
              </span>

            </footer>

          </div>

        ) : activeSection === "Documents" ? (
          <div className="page-content">

            <div className="welcome-row">

              <div>

                <div className="eyebrow">
                  <span className="eyebrow-dot" />
                  WORKSPACE DOCUMENTS
                </div>

                <h1>Documents</h1>

                <p className="page-description">
                  Upload, monitor and download your workspace
                  files.
                </p>

              </div>

            </div>

            <section className="content-grid">

              <DocumentsPanel
                organizationId={activeWorkspace?.id ?? ""}
                organizationName={workspaceName}
                canUpload={canManageDocuments}
                canDelete={canManageDocuments}
              />

            </section>

          </div>

        ) : activeSection === "Settings" ? (
          <SettingsPanel />
        ) : (

          /* =================================
             FUTURE MODULE PLACEHOLDER
          ================================= */

          <div className="page-content placeholder-page">

            <div className="placeholder-icon">
              <Sparkles size={28} />
            </div>

            <h1>{activeSection}</h1>

            <p>
              This module is part of the DocuFlow AI roadmap.
              We&apos;ll build it step by step.
            </p>

            <button
              className="primary-button"
              onClick={() =>
                handleNavigation("Overview")
              }
            >
              Back to overview
            </button>

          </div>

        )}

      </main>

    </div>
  );
}
