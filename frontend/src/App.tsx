import { useCallback, useEffect, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import {
  Command,
  Menu,
  PanelLeftOpen,
  PanelRightOpen,
  RefreshCw,
  Settings,
} from "lucide-react";
import {
  AppSidebar,
  type NotebooksLoadState,
} from "@/components/layout/AppSidebar";
import {
  CommandPaletteDialog,
  type PaletteAction,
} from "@/components/layout/CommandPaletteDialog";
import {
  SettingsDialog,
  type HealthInfo,
  type WorkspaceProfile,
} from "@/components/layout/SettingsDialog";
import {
  AddSourceDialog,
  type AddSourceTab,
} from "@/components/sources/AddSourceDialog";
import { SourcesPane } from "@/components/sources/SourcesPane";
import {
  StudioPane,
  type ActiveStudioTool,
  type ExternalStudioCommand,
} from "@/components/studio/StudioPane";
import { ThreadPane } from "@/components/thread/ThreadPane";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import {
  API_BASE_URL,
  ApiClientError,
  createNotebook,
  deleteNotebook,
  deleteSource,
  fetchHealth,
  fetchNotebooks,
  fetchSources,
  isDemoMode,
  retrySource,
} from "@/lib/api";
import type { DirectSourceType, Notebook, SourceItem } from "@/lib/types";

type PaneId = "sources" | "thread" | "studio";

const PROFILE_STORAGE_KEY = "rw_workspace_profile_v1";

const PANE_META: Array<{ id: PaneId; label: string }> = [
  { id: "sources", label: "Sources" },
  { id: "thread", label: "Chat" },
  { id: "studio", label: "Studio" },
];

function loadSavedProfile(): WorkspaceProfile {
  if (typeof window === "undefined") {
    return { displayName: "Personal", subtitle: "Single-user", appToken: "" };
  }
  try {
    const raw = window.localStorage.getItem(PROFILE_STORAGE_KEY);
    if (!raw) {
      return { displayName: "Personal", subtitle: "Single-user", appToken: "" };
    }
    const parsed = JSON.parse(raw) as Partial<WorkspaceProfile>;
    return {
      displayName: parsed.displayName || "Personal",
      subtitle: parsed.subtitle || "Single-user",
      appToken: parsed.appToken || "",
    };
  } catch {
    return { displayName: "Personal", subtitle: "Single-user", appToken: "" };
  }
}

export function App() {
  const [demoMode, setDemoMode] = useState<boolean>(isDemoMode);
  const [health, setHealth] = useState<HealthInfo>({ status: "checking" });
  const [profile, setProfile] = useState<WorkspaceProfile>(loadSavedProfile);
  const authToken = demoMode ? "demo-offline-token" : profile.appToken;
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [sourcesCollapsed, setSourcesCollapsed] = useState(false);
  const [studioCollapsed, setStudioCollapsed] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsSection, setSettingsSection] = useState<
    "general" | "models" | "shortcuts"
  >("general");

  const [notebooks, setNotebooks] = useState<Notebook[]>([]);
  const [notebooksState, setNotebooksState] = useState<NotebooksLoadState>({
    status: "unauthorized",
    message: "Set APP_TOKEN in Settings to load notebooks.",
  });
  const [activeNotebookId, setActiveNotebookId] = useState<string | null>(null);

  const [sources, setSources] = useState<SourceItem[]>([]);
  const [sourcesLoading, setSourcesLoading] = useState(false);
  const [sourcesError, setSourcesError] = useState<string | null>(null);
  const [selectedSourceIds, setSelectedSourceIds] = useState<string[]>([]);

  const [addSourceOpen, setAddSourceOpen] = useState(false);
  const [addSourceTab, setAddSourceTab] = useState<AddSourceTab>("files");
  const [addSourceDirectType, setAddSourceDirectType] =
    useState<DirectSourceType>("text");
  const [prefillPrompt, setPrefillPrompt] = useState<{
    id: number;
    text: string;
  } | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [studioCommand, setStudioCommand] = useState<ExternalStudioCommand | null>(null);

  const [isNarrow, setIsNarrow] = useState<boolean>(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(max-width: 899px)").matches
      : false,
  );
  const [activeTab, setActiveTab] = useState<PaneId>("thread");

  const activeNotebook =
    notebooks.find((n) => n.id === activeNotebookId) ?? notebooks[0] ?? null;

  const checkHealth = useCallback(async (signal?: AbortSignal) => {
    setHealth({ status: "checking" });
    try {
      const data = await fetchHealth(signal);
      if (data.status === "ok") {
        setHealth({ ...data, status: "online" });
        return;
      }
      setHealth({ status: "offline", message: "Unexpected /health payload" });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setHealth({
        status: "offline",
        message: err instanceof Error ? err.message : "Connection failed",
      });
    }
  }, []);

  const loadNotebooks = useCallback(
    async (signal?: AbortSignal) => {
      if (!authToken) {
        setNotebooks([]);
        setActiveNotebookId(null);
        setNotebooksState({
          status: "unauthorized",
          message: "Set APP_TOKEN in Settings to load notebooks.",
        });
        return;
      }

      setNotebooksState({ status: "loading" });
      try {
        const items = await fetchNotebooks(authToken, signal);
        setNotebooks(items);
        setActiveNotebookId((prev) =>
          prev && items.some((item) => item.id === prev)
            ? prev
            : (items[0]?.id ?? null),
        );
        setNotebooksState({ status: "ready" });
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        if (err instanceof ApiClientError && err.status === 401) {
          setNotebooks([]);
          setActiveNotebookId(null);
          setNotebooksState({
            status: "unauthorized",
            message: err.message || "Invalid APP_TOKEN.",
          });
          return;
        }
        setNotebooksState({
          status: "error",
          message: err instanceof Error ? err.message : "Could not load notebooks",
        });
      }
    },
    [authToken],
  );

  const loadSources = useCallback(
    async (notebookId: string, silent = false, signal?: AbortSignal) => {
      if (!authToken) return;
      if (!silent) {
        setSourcesLoading(true);
        setSourcesError(null);
      }
      try {
        const items = await fetchSources(authToken, notebookId, signal);
        setSources(items);
        setSelectedSourceIds((prev) => {
          if (!silent && prev.length === 0) {
            return items.filter((s) => s.type !== "note").map((s) => s.id);
          }
          const valid = new Set(items.map((s) => s.id));
          return prev.filter((id) => valid.has(id));
        });
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        if (!silent) {
          setSourcesError(
            err instanceof Error ? err.message : "Could not load sources",
          );
        }
      } finally {
        if (!silent) {
          setSourcesLoading(false);
        }
      }
    },
    [authToken],
  );

  useEffect(() => {
    const controller = new AbortController();
    void checkHealth(controller.signal);
    return () => controller.abort();
  }, [checkHealth]);

  useEffect(() => {
    const controller = new AbortController();
    void loadNotebooks(controller.signal);
    return () => controller.abort();
  }, [loadNotebooks]);

  useEffect(() => {
    if (!activeNotebook?.id || !authToken) {
      setSources([]);
      setSelectedSourceIds([]);
      setSourcesError(null);
      return;
    }
    const controller = new AbortController();
    setSelectedSourceIds([]);
    void loadSources(activeNotebook.id, false, controller.signal);
    return () => controller.abort();
  }, [activeNotebook?.id, authToken, loadSources]);

  // 3-second polling while any source is queued, processing, or indexing
  const hasInFlightSources = sources.some(
    (s) =>
      s.status === "queued" ||
      s.status === "processing" ||
      s.status === "indexing",
  );

  useEffect(() => {
    if (!activeNotebook?.id || !authToken || !hasInFlightSources || demoMode) {
      return;
    }
    const timer = window.setInterval(() => {
      void loadSources(activeNotebook.id, true);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [activeNotebook?.id, authToken, hasInFlightSources, demoMode, loadSources]);

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 899px)");
    const onChange = (event: MediaQueryListEvent) => {
      setIsNarrow(event.matches);
      if (!event.matches) setMobileSidebarOpen(false);
    };
    setIsNarrow(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return;
      if (e.key.toLowerCase() === "b") {
        e.preventDefault();
        if (isNarrow) {
          setMobileSidebarOpen((prev) => !prev);
        } else {
          setSidebarCollapsed((prev) => !prev);
        }
      } else if (e.key === ",") {
        e.preventDefault();
        setSettingsSection("general");
        setSettingsOpen(true);
      } else if (e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isNarrow]);

  const handleSaveProfile = (next: WorkspaceProfile) => {
    setProfile(next);
    try {
      window.localStorage.setItem(PROFILE_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // ignore storage quota errors
    }
  };

  const toggleDemoMode = () => {
    const next = !demoMode;
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      if (next) {
        url.searchParams.set("demo", "1");
      } else {
        url.searchParams.delete("demo");
      }
      window.history.replaceState({}, "", url.toString());
    }
    setDemoMode(next);
  };

  const handleCreateNotebook = async (title: string) => {
    if (!authToken) {
      setSettingsSection("general");
      setSettingsOpen(true);
      throw new Error("Set APP_TOKEN in Settings first.");
    }
    const created = await createNotebook(authToken, title);
    setNotebooks((prev) => [created, ...prev]);
    setActiveNotebookId(created.id);
    setNotebooksState({ status: "ready" });
  };

  const handleDeleteNotebook = async (notebookId: string) => {
    if (!authToken) return;
    await deleteNotebook(authToken, notebookId);
    setNotebooks((prev) => {
      const remaining = prev.filter((nb) => nb.id !== notebookId);
      setActiveNotebookId((curr) =>
        curr === notebookId ? (remaining[0]?.id ?? null) : curr,
      );
      return remaining;
    });
  };

  const handleSourcesAdded = (created: SourceItem[]) => {
    setSources((prev) => [...created, ...prev]);
    setSelectedSourceIds((prev) => [
      ...prev,
      ...created.filter((s) => s.type !== "note").map((s) => s.id),
    ]);
  };

  const handleToggleSource = (sourceId: string) => {
    setSelectedSourceIds((prev) =>
      prev.includes(sourceId)
        ? prev.filter((id) => id !== sourceId)
        : [...prev, sourceId],
    );
  };

  const handleToggleAllSources = (checked: boolean) => {
    setSelectedSourceIds(checked ? sources.map((s) => s.id) : []);
  };

  const handleDeleteSource = async (sourceId: string) => {
    if (!authToken) return;
    await deleteSource(authToken, sourceId);
    setSources((prev) => prev.filter((s) => s.id !== sourceId));
    setSelectedSourceIds((prev) => prev.filter((id) => id !== sourceId));
  };

  const handleRetrySource = async (sourceId: string) => {
    if (!authToken) return;
    const updated = await retrySource(authToken, sourceId);
    setSources((prev) => prev.map((s) => (s.id === sourceId ? updated : s)));
  };

  const triggerStudioCommand = (tool: ActiveStudioTool, instructionText?: string) => {
    setStudioCollapsed(false);
    if (isNarrow) {
      setActiveTab("studio");
    }
    setStudioCommand({ id: Date.now(), tool, instruction: instructionText });
  };

  const paletteActions: PaletteAction[] = [
    {
      id: "cmd-mindmap",
      label: "Generate Mind Map (/mindmap)",
      group: "Studio",
      hint: "/mindmap",
      run: () => triggerStudioCommand("mindmap"),
    },
    {
      id: "cmd-report",
      label: "Generate Briefing Report (/report)",
      group: "Studio",
      hint: "/report",
      run: () => triggerStudioCommand("report"),
    },
    {
      id: "cmd-quiz",
      label: "Generate Quiz (/quiz)",
      group: "Studio",
      hint: "/quiz",
      run: () => triggerStudioCommand("quiz"),
    },
    {
      id: "cmd-compare",
      label: "Find Disagreements (/compare)",
      group: "Studio",
      hint: "/compare",
      run: () => triggerStudioCommand("disagreement"),
    },
    {
      id: "cmd-timeline",
      label: "Generate Timeline (/timeline)",
      group: "Studio",
      hint: "/timeline",
      run: () => triggerStudioCommand("timeline"),
    },
    {
      id: "cmd-audio",
      label: "Generate Audio Overview (/audio)",
      group: "Studio",
      hint: "/audio",
      run: () => triggerStudioCommand("audio"),
    },
    {
      id: "cmd-slides",
      label: "Generate Slide Deck (/slides)",
      group: "Studio",
      hint: "/slides",
      run: () => triggerStudioCommand("slides"),
    },
    {
      id: "cmd-add-source",
      label: "Add Sources or Upload Files",
      group: "Workspace",
      run: () => {
        setAddSourceTab("files");
        setAddSourceOpen(true);
      },
    },
    {
      id: "cmd-demo",
      label: demoMode ? "Exit Offline Demo Mode" : "Switch to Offline Demo Mode (?demo=1)",
      group: "Workspace",
      run: toggleDemoMode,
    },
    {
      id: "cmd-settings",
      label: "Open Workspace Settings",
      group: "Workspace",
      hint: "⌘,",
      run: () => openSettings("general"),
    },
    ...notebooks.map((nb) => ({
      id: `nb-${nb.id}`,
      label: `Open notebook: ${nb.title}`,
      group: "Notebooks",
      run: () => {
        setActiveNotebookId(nb.id);
      },
    })),
  ];

  const openSettings = (section: "general" | "models" | "shortcuts" = "general") => {
    setSettingsSection(section);
    setSettingsOpen(true);
  };

  const handleTabKeyDown = (
    event: ReactKeyboardEvent<HTMLButtonElement>,
    index: number,
  ) => {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    event.preventDefault();
    const delta = event.key === "ArrowRight" ? 1 : -1;
    const nextIndex = (index + delta + PANE_META.length) % PANE_META.length;
    const nextPane = PANE_META[nextIndex];
    setActiveTab(nextPane.id);
    document.getElementById(`tab-${nextPane.id}`)?.focus();
  };

  const sourcesPaneNode = (withCollapse: boolean) => (
    <SourcesPane
      notebookSelected={Boolean(activeNotebook)}
      sources={sources}
      loading={sourcesLoading}
      error={sourcesError}
      selectedSourceIds={selectedSourceIds}
      onToggleSource={handleToggleSource}
      onToggleAll={handleToggleAllSources}
      onOpenAddSources={() => {
        setAddSourceTab("files");
        setAddSourceDirectType("text");
        setAddSourceOpen(true);
      }}
      onOpenCreateNote={() => {
        setAddSourceTab("text");
        setAddSourceDirectType("note");
        setAddSourceOpen(true);
      }}
      onDeleteSource={handleDeleteSource}
      onRetrySource={handleRetrySource}
      onCollapse={withCollapse ? () => setSourcesCollapsed(true) : undefined}
    />
  );

  return (
    <div className="flex h-full bg-[#141413] text-[#ecebe6]">
      {!isNarrow || mobileSidebarOpen ? (
        <AppSidebar
          collapsed={!isNarrow && sidebarCollapsed}
          onToggleCollapse={() => setSidebarCollapsed((prev) => !prev)}
          notebooks={notebooks}
          notebooksState={notebooksState}
          activeNotebookId={activeNotebook?.id ?? null}
          onSelectNotebook={setActiveNotebookId}
          onCreateNotebook={handleCreateNotebook}
          onDeleteNotebook={handleDeleteNotebook}
          onReloadNotebooks={() => void loadNotebooks()}
          profile={profile}
          health={health}
          onOpenSettings={openSettings}
          onRefreshHealth={() => void checkHealth()}
          mobileOpen={isNarrow && mobileSidebarOpen}
          onCloseMobile={() => setMobileSidebarOpen(false)}
          demoMode={demoMode}
          onToggleDemoMode={toggleDemoMode}
        />
      ) : null}

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Notebook Bar */}
        <header className="flex h-12 shrink-0 items-center justify-between border-b border-[#2f2e29] bg-[#141413] px-4">
          <div className="flex min-w-0 items-center gap-2.5">
            {isNarrow ? (
              <button
                type="button"
                onClick={() => setMobileSidebarOpen(true)}
                aria-label="Open workspace sidebar"
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-[#9c998f] hover:bg-[#282723] hover:text-[#ecebe6]"
              >
                <Menu className="h-4 w-4" aria-hidden="true" />
              </button>
            ) : null}
            <h1 className="truncate text-sm font-semibold tracking-tight text-[#ecebe6]">
              {activeNotebook?.title ?? "No Notebook Selected"}
            </h1>
            {demoMode ? (
              <button
                type="button"
                onClick={toggleDemoMode}
                title="Click to exit Offline Demo Mode"
                className="shrink-0 rounded-full border border-[#d97757]/60 bg-[#d97757]/15 px-2 py-0.5 font-mono text-[10px] text-[#d97757] hover:bg-[#d97757]/25"
              >
                Offline Demo (?demo=1) · Exit
              </button>
            ) : null}
          </div>

          <div className="flex items-center gap-2">
            {!isNarrow && sourcesCollapsed ? (
              <button
                type="button"
                onClick={() => setSourcesCollapsed(false)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#383630] bg-[#1f1e1b] px-2.5 py-1 text-xs text-[#9c998f] hover:text-[#ecebe6]"
              >
                <PanelLeftOpen className="h-3.5 w-3.5" aria-hidden="true" />
                Sources
              </button>
            ) : null}
            {!isNarrow && studioCollapsed ? (
              <button
                type="button"
                onClick={() => setStudioCollapsed(false)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#383630] bg-[#1f1e1b] px-2.5 py-1 text-xs text-[#9c998f] hover:text-[#ecebe6]"
              >
                <PanelRightOpen className="h-3.5 w-3.5" aria-hidden="true" />
                Studio
              </button>
            ) : null}

            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-2 rounded-full border border-[#383630] bg-[#1f1e1b] px-2.5 py-1 font-mono text-[11px]"
            >
              <span
                className={
                  health.status === "online"
                    ? "h-2 w-2 rounded-full bg-emerald-400"
                    : health.status === "checking"
                      ? "h-2 w-2 rounded-full bg-amber-400"
                      : "h-2 w-2 rounded-full bg-rose-400"
                }
                aria-hidden="true"
              />
              {health.status === "online" ? (
                <span>API online · P{health.phase}</span>
              ) : health.status === "checking" ? (
                <span className="text-[#9c998f]">Checking API…</span>
              ) : (
                <span className="text-rose-300">API offline</span>
              )}
            </div>

            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              aria-label="Open command palette"
              className="hidden items-center gap-1 rounded-lg border border-[#383630] bg-[#1f1e1b] px-2 py-1 font-mono text-[10px] text-[#9c998f] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6] sm:inline-flex"
            >
              <Command className="h-3 w-3" aria-hidden="true" />
              <span>K</span>
            </button>

            <button
              type="button"
              onClick={() => void checkHealth()}
              aria-label="Refresh API health"
              className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[#383630] bg-[#1f1e1b] text-[#9c998f] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6]"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            </button>

            <button
              type="button"
              onClick={() => openSettings("general")}
              aria-label="Workspace settings"
              className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[#383630] bg-[#1f1e1b] text-[#9c998f] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6]"
            >
              <Settings className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </header>

        {/* Main 3-Card Workspace */}
        <main className="min-h-0 flex-1">
          {isNarrow ? (
            <div className="flex h-full flex-col">
              <div
                role="tablist"
                aria-label="Workspace panes"
                className="flex shrink-0 border-b border-[#2f2e29] bg-[#1b1a17]"
              >
                {PANE_META.map((pane, idx) => (
                  <button
                    key={pane.id}
                    id={`tab-${pane.id}`}
                    type="button"
                    role="tab"
                    aria-selected={activeTab === pane.id}
                    tabIndex={activeTab === pane.id ? 0 : -1}
                    onClick={() => setActiveTab(pane.id)}
                    onKeyDown={(e) => handleTabKeyDown(e, idx)}
                    className="workspace-tab min-h-10 flex-1 px-3 py-2 text-xs font-medium text-[#9c998f] transition-colors hover:text-[#ecebe6]"
                  >
                    {pane.label}
                  </button>
                ))}
              </div>
              <div
                role="tabpanel"
                aria-labelledby={`tab-${activeTab}`}
                tabIndex={0}
                className="min-h-0 flex-1 p-2.5"
              >
                {activeTab === "sources" ? (
                  sourcesPaneNode(false)
                ) : activeTab === "thread" ? (
                  <ThreadPane
                    token={authToken}
                    notebookId={activeNotebook?.id ?? null}
                    selectedSourceIds={selectedSourceIds}
                    prefillPrompt={prefillPrompt}
                    onSourceSaved={(src) => handleSourcesAdded([src])}
                    onRunStudioSlash={triggerStudioCommand}
                  />
                ) : (
                  <StudioPane
                    token={authToken}
                    notebookId={activeNotebook?.id ?? null}
                    sources={sources}
                    selectedSourceIds={selectedSourceIds}
                    externalCommand={studioCommand}
                    onAskInThread={(text) => {
                      setPrefillPrompt({ id: Date.now(), text });
                      setActiveTab("thread");
                    }}
                  />
                )}
              </div>
            </div>
          ) : (
            <div className="h-full p-3">
              <ResizablePanelGroup
                direction="horizontal"
                autoSaveId="workspace-cards-v2"
              >
                {!sourcesCollapsed ? (
                  <>
                    <ResizablePanel defaultSize={23} minSize={16} maxSize={36}>
                      {sourcesPaneNode(true)}
                    </ResizablePanel>
                    <ResizableHandle />
                  </>
                ) : null}

                <ResizablePanel defaultSize={49} minSize={30}>
                  <ThreadPane
                    token={authToken}
                    notebookId={activeNotebook?.id ?? null}
                    selectedSourceIds={selectedSourceIds}
                    prefillPrompt={prefillPrompt}
                    onSourceSaved={(src) => handleSourcesAdded([src])}
                    onRunStudioSlash={triggerStudioCommand}
                  />
                </ResizablePanel>

                {!studioCollapsed ? (
                  <>
                    <ResizableHandle />
                    <ResizablePanel defaultSize={28} minSize={18} maxSize={42}>
                      <StudioPane
                        token={authToken}
                        notebookId={activeNotebook?.id ?? null}
                        sources={sources}
                        selectedSourceIds={selectedSourceIds}
                        externalCommand={studioCommand}
                        onAskInThread={(text) => setPrefillPrompt({ id: Date.now(), text })}
                        onCollapse={() => setStudioCollapsed(true)}
                      />
                    </ResizablePanel>
                  </>
                ) : null}
              </ResizablePanelGroup>
            </div>
          )}
        </main>
      </div>

      <SettingsDialog
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        profile={profile}
        onSaveProfile={handleSaveProfile}
        apiBaseUrl={API_BASE_URL}
        health={health}
        onRefreshHealth={() => void checkHealth()}
        initialSection={settingsSection}
      />

      <AddSourceDialog
        open={addSourceOpen}
        initialTab={addSourceTab}
        initialDirectType={addSourceDirectType}
        notebookId={activeNotebook?.id ?? null}
        appToken={authToken}
        onClose={() => setAddSourceOpen(false)}
        onSourcesAdded={handleSourcesAdded}
      />

      <CommandPaletteDialog
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        actions={paletteActions}
      />
    </div>
  );
}

export default App;
