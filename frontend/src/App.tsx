import { useCallback, useEffect, useState, type KeyboardEvent } from "react";
import { BookOpen, Layers, MessageSquareText, RefreshCw, Terminal } from "lucide-react";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";

type PaneId = "sources" | "thread" | "studio";

type HealthState =
  | { status: "checking" }
  | { status: "online"; phase: number }
  | { status: "offline"; message: string };

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.toString().replace(/\/+$/, "") ||
  "http://localhost:8000";

const PANE_META: Array<{ id: PaneId; label: string }> = [
  { id: "sources", label: "Sources" },
  { id: "thread", label: "Thread" },
  { id: "studio", label: "Studio" },
];

function SourcesPane() {
  return (
    <section
      aria-labelledby="sources-heading"
      className="scroller flex h-full flex-col overflow-y-auto bg-[#111419] p-4"
    >
      <div className="mb-4 flex items-center justify-between border-b border-[#232934] pb-3">
        <h2
          id="sources-heading"
          className="flex items-center gap-2 text-xs font-semibold tracking-wider text-[#8b95a5] uppercase"
        >
          <BookOpen className="h-4 w-4 text-[#4f8ff7]" aria-hidden="true" />
          Sources
        </h2>
        <span className="rounded bg-[#171b22] px-2 py-0.5 font-mono text-[11px] text-[#8b95a5]">
          0 active
        </span>
      </div>
      <div className="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-[#232934] bg-[#0b0d10]/60 p-6 text-center">
        <p className="text-sm font-medium text-[#eef2f6]">No sources ingested yet</p>
        <p className="mt-1.5 max-w-xs text-xs text-[#8b95a5]">
          Multipart R2 uploads (up to 1 GB/session), URLs, repos, and media parsers
          connect in Phases 3–4.
        </p>
      </div>
    </section>
  );
}

function ThreadPane() {
  return (
    <section
      aria-labelledby="thread-heading"
      className="scroller flex h-full flex-col overflow-y-auto bg-[#0b0d10] p-4"
    >
      <div className="mb-4 flex items-center justify-between border-b border-[#232934] pb-3">
        <h2
          id="thread-heading"
          className="flex items-center gap-2 text-xs font-semibold tracking-wider text-[#8b95a5] uppercase"
        >
          <MessageSquareText className="h-4 w-4 text-[#4f8ff7]" aria-hidden="true" />
          Research Thread
        </h2>
        <span className="font-mono text-[11px] text-[#8b95a5]">
          Research / Optimised
        </span>
      </div>
      <div className="flex flex-1 flex-col items-center justify-center p-6 text-center">
        <div className="mb-3 rounded-md border border-[#232934] bg-[#111419] px-3 py-2 font-mono text-xs text-[#8b95a5]">
          <Terminal className="mr-1.5 inline h-3.5 w-3.5 text-[#4f8ff7]" aria-hidden="true" />
          trace ready · awaiting Phase 6 stream
        </div>
        <p className="max-w-md text-sm text-[#8b95a5]">
          Execution traces, source toggle pills, and cited Markdown responses will stream
          into this center workspace.
        </p>
      </div>
    </section>
  );
}

function StudioPane() {
  return (
    <section
      aria-labelledby="studio-heading"
      className="scroller flex h-full flex-col overflow-y-auto bg-[#111419] p-4"
    >
      <div className="mb-4 flex items-center justify-between border-b border-[#232934] pb-3">
        <h2
          id="studio-heading"
          className="flex items-center gap-2 text-xs font-semibold tracking-wider text-[#8b95a5] uppercase"
        >
          <Layers className="h-4 w-4 text-[#4f8ff7]" aria-hidden="true" />
          Studio
        </h2>
        <span className="rounded bg-[#171b22] px-2 py-0.5 font-mono text-[11px] text-[#8b95a5]">
          Idle
        </span>
      </div>
      <div className="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-[#232934] bg-[#0b0d10]/60 p-6 text-center">
        <p className="text-sm font-medium text-[#eef2f6]">Studio outputs</p>
        <p className="mt-1.5 max-w-xs text-xs text-[#8b95a5]">
          Interactive Mind Map, Reports, Flashcards, Quizzes, and Data Tables unlock in
          Phases 8 and 11.
        </p>
      </div>
    </section>
  );
}

export function App() {
  const [health, setHealth] = useState<HealthState>({ status: "checking" });
  const [isNarrow, setIsNarrow] = useState<boolean>(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(max-width: 899px)").matches
      : false,
  );
  const [activeTab, setActiveTab] = useState<PaneId>("thread");

  const checkHealth = useCallback(async (signal?: AbortSignal) => {
    setHealth({ status: "checking" });
    try {
      const response = await fetch(`${API_BASE_URL}/health`, { signal });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const data = (await response.json()) as { status?: string; phase?: number };
      if (data.status === "ok") {
        setHealth({ status: "online", phase: data.phase ?? 1 });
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

  useEffect(() => {
    const controller = new AbortController();
    void checkHealth(controller.signal);
    return () => controller.abort();
  }, [checkHealth]);

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 899px)");
    const onChange = (event: MediaQueryListEvent) => {
      setIsNarrow(event.matches);
    };
    setIsNarrow(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const handleTabKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    event.preventDefault();
    const delta = event.key === "ArrowRight" ? 1 : -1;
    const nextIndex = (index + delta + PANE_META.length) % PANE_META.length;
    const nextPane = PANE_META[nextIndex];
    setActiveTab(nextPane.id);
    document.getElementById(`tab-${nextPane.id}`)?.focus();
  };

  return (
    <div className="flex h-full flex-col bg-[#0b0d10] text-[#eef2f6]">
      <header className="flex h-12 shrink-0 items-center justify-between border-b border-[#232934] bg-[#111419] px-4">
        <div className="flex items-center gap-2.5">
          <span
            className="inline-block h-2.5 w-2.5 rounded-full bg-[#4f8ff7]"
            aria-hidden="true"
          />
          <h1 className="text-sm font-semibold tracking-tight text-[#eef2f6]">
            Research Workspace
          </h1>
        </div>

        <div className="flex items-center gap-2">
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2 rounded-md border border-[#232934] bg-[#171b22] px-2.5 py-1 font-mono text-xs"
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
              <span className="text-[#8b95a5]">Checking API…</span>
            ) : (
              <span className="text-rose-300">API offline</span>
            )}
          </div>
          <button
            type="button"
            onClick={() => void checkHealth()}
            aria-label="Refresh API health status"
            className="inline-flex min-h-7 min-w-7 items-center justify-center rounded-md border border-[#232934] bg-[#171b22] p-1.5 text-[#8b95a5] transition-colors hover:border-[#4f8ff7]/60 hover:text-[#eef2f6]"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </header>

      <main className="min-h-0 flex-1">
        {isNarrow ? (
          <div className="flex h-full flex-col">
            <div
              role="tablist"
              aria-label="Workspace panes"
              className="flex shrink-0 border-b border-[#232934] bg-[#111419]"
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
                  className="workspace-tab min-h-10 flex-1 px-3 py-2 text-xs font-medium text-[#8b95a5] transition-colors hover:text-[#eef2f6]"
                >
                  {pane.label}
                </button>
              ))}
            </div>
            <div
              role="tabpanel"
              aria-labelledby={`tab-${activeTab}`}
              tabIndex={0}
              className="min-h-0 flex-1"
            >
              {activeTab === "sources" ? (
                <SourcesPane />
              ) : activeTab === "thread" ? (
                <ThreadPane />
              ) : (
                <StudioPane />
              )}
            </div>
          </div>
        ) : (
          <ResizablePanelGroup direction="horizontal" autoSaveId="workspace-panes-v1">
            <ResizablePanel defaultSize={24} minSize={16} maxSize={38}>
              <SourcesPane />
            </ResizablePanel>
            <ResizableHandle withHandle />
            <ResizablePanel defaultSize={46} minSize={30}>
              <ThreadPane />
            </ResizablePanel>
            <ResizableHandle withHandle />
            <ResizablePanel defaultSize={30} minSize={18} maxSize={45}>
              <StudioPane />
            </ResizablePanel>
          </ResizablePanelGroup>
        )}
      </main>
    </div>
  );
}

export default App;
