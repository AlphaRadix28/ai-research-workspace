import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import {
  AlertTriangle,
  ArrowUp,
  BookCopy,
  BookmarkPlus,
  Check,
  ChevronDown,
  ChevronRight,
  Cpu,
  ExternalLink,
  FileCode2,
  ListChecks,
  Loader2,
  Plus,
  Printer,
  Scale,
  SlidersHorizontal,
  Square,
  Terminal,
  X,
} from "lucide-react";
import {
  ApiClientError,
  createDirectSource,
  fetchMessages,
  planResearch,
  streamResearch,
} from "@/lib/api";
import { exportCitationsBibtex, exportMarkdown } from "@/lib/exports";
import type {
  ChatMessage,
  Citation,
  ConsensusPayload,
  PlanPayload,
  ResearchMode,
  SourceItem,
  ToggleSource,
  TraceStep,
} from "@/lib/types";
import type { ActiveStudioTool } from "@/components/studio/StudioPane";
import { CitationDrawer, formatLocatorLabel } from "./CitationDrawer";
import { MarkdownRenderer } from "./MarkdownRenderer";

const LIVE_TOGGLE_OPTIONS: Array<{ id: ToggleSource; label: string }> = [
  { id: "web", label: "Web" },
  { id: "hn", label: "HN" },
  { id: "se", label: "StackEx" },
  { id: "arxiv", label: "arXiv" },
  { id: "reddit", label: "Reddit" },
];

const SLASH_COMMANDS: Array<{
  command: string;
  tool: ActiveStudioTool;
  description: string;
}> = [
  { command: "/mindmap", tool: "mindmap", description: "Interactive Mind Map" },
  { command: "/report", tool: "report", description: "Synthesized Report" },
  { command: "/compare", tool: "disagreement", description: "Cross-Source Disagreements" },
  { command: "/quiz", tool: "quiz", description: "4-Option Quiz" },
  { command: "/timeline", tool: "timeline", description: "Chronological Timeline" },
  { command: "/audio", tool: "audio", description: "2-Host Audio Overview" },
  { command: "/slides", tool: "slides", description: "Slide Deck (.pptx)" },
];

interface ThreadPaneProps {
  token: string;
  notebookId: string | null;
  selectedSourceIds: string[];
  prefillPrompt?: { id: number; text: string } | null;
  onSourceSaved?: (source: SourceItem) => void;
  onRunStudioSlash?: (tool: ActiveStudioTool, instruction?: string) => void;
}

function ConsensusCard({ consensus }: { consensus: ConsensusPayload | null | undefined }) {
  if (!consensus) return null;
  return (
    <div className="mt-3 rounded-xl border border-[#2f2e29] bg-[#1b1a17] p-3">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 font-mono text-[11px] font-medium text-[#ecebe6]">
          <Scale className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
          Consensus Synthesis
        </span>
        <span className="rounded bg-[#141413] px-1.5 py-0.5 font-mono text-[10px] text-[#9c998f]">
          {consensus.item_count} {consensus.item_count === 1 ? "item" : "items"}
        </span>
      </div>
      <p className="text-xs leading-relaxed text-[#ecebe6]">{consensus.verdict}</p>
      {consensus.pros.length > 0 || consensus.cons.length > 0 ? (
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          {consensus.pros.length > 0 ? (
            <div>
              <p className="font-mono text-[10px] uppercase tracking-wider text-[#58b88a]">
                Pros / Agreement
              </p>
              <ul className="mt-1 space-y-0.5 text-[11px] text-[#c8c5bc]">
                {consensus.pros.map((p, idx) => (
                  <li key={idx}>• {p}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {consensus.cons.length > 0 ? (
            <div>
              <p className="font-mono text-[10px] uppercase tracking-wider text-amber-300">
                Cons / Caveats
              </p>
              <ul className="mt-1 space-y-0.5 text-[11px] text-[#c8c5bc]">
                {consensus.cons.map((con, idx) => (
                  <li key={idx}>• {con}</li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}
      {consensus.links.length > 0 ? (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {consensus.links.slice(0, 4).map((href) => (
            <a
              key={href}
              href={href}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded border border-[#2f2e29] bg-[#141413] px-2 py-0.5 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
            >
              <span className="max-w-[180px] truncate">{href}</span>
              <ExternalLink className="h-2.5 w-2.5 shrink-0" aria-hidden="true" />
            </a>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function TracePanel({
  trace,
  defaultExpanded = false,
}: {
  trace: TraceStep[];
  defaultExpanded?: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  if (trace.length === 0) return null;

  const hasError = trace.some((t) => t.status === "error");
  const hasWarn = trace.some((t) => t.status === "warn");
  const summaryText = trace
    .filter((t) => t.status !== "start" || t === trace[trace.length - 1])
    .slice(-3)
    .map((t) => `${t.step}${t.ms != null ? ` ${t.ms}ms` : ""}`)
    .join(" → ");

  return (
    <div className="mb-2.5 rounded-xl border border-[#2f2e29] bg-[#141413]">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left font-mono text-[11px] text-[#9c998f] hover:text-[#ecebe6]"
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <Terminal
            className={
              hasError
                ? "h-3.5 w-3.5 shrink-0 text-rose-400"
                : hasWarn
                  ? "h-3.5 w-3.5 shrink-0 text-amber-400"
                  : "h-3.5 w-3.5 shrink-0 text-[#d97757]"
            }
            aria-hidden="true"
          />
          <span className="truncate">{summaryText || "Agent trace"}</span>
        </span>
        {expanded ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        )}
      </button>

      {expanded ? (
        <ul className="space-y-1 border-t border-[#2f2e29] px-3 py-2 font-mono text-[11px]">
          {trace.map((step, idx) => (
            <li key={`${step.step}-${idx}`} className="flex items-start justify-between gap-3">
              <span className="flex items-center gap-1.5 text-[#c8c5bc]">
                <span
                  className={
                    step.status === "ok"
                      ? "text-emerald-400"
                      : step.status === "warn"
                        ? "text-amber-400"
                        : step.status === "error"
                          ? "text-rose-400"
                          : "text-[#d97757]"
                  }
                >
                  {step.status === "ok"
                    ? "✓"
                    : step.status === "warn"
                      ? "!"
                      : step.status === "error"
                        ? "✕"
                        : "⋯"}
                </span>
                <span>{step.step}</span>
                {step.detail ? <span className="text-[#9c998f]">· {step.detail}</span> : null}
              </span>
              {step.ms != null ? (
                <span className="shrink-0 text-[#7c796f]">{step.ms}ms</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function PlanSummaryBar({ plan }: { plan?: PlanPayload | null }) {
  if (!plan) return null;
  const hasQueries = plan.queries.length > 0;
  return (
    <div className="mb-2.5 flex flex-wrap items-center gap-1.5 rounded-lg border border-[#2f2e29] bg-[#141413] px-2.5 py-1.5 font-mono text-[11px] text-[#9c998f]">
      <span className="inline-flex items-center gap-1 text-[#ecebe6]">
        <ListChecks className="h-3 w-3 text-[#d97757]" aria-hidden="true" />
        plan:
      </span>
      {!hasQueries ? (
        <span className="text-[#c8c5bc]">indexed sources only</span>
      ) : (
        <>
          {plan.queries.map((q, idx) => (
            <span
              key={`${q}-${idx}`}
              className="rounded bg-[#282723] px-1.5 py-0.5 text-[#c8c5bc]"
            >
              “{q}”
            </span>
          ))}
          {plan.sources.length > 0 ? (
            <span className="text-[#d97757]">via {plan.sources.join(", ")}</span>
          ) : null}
        </>
      )}
    </div>
  );
}

export function ThreadPane({
  token,
  notebookId,
  selectedSourceIds,
  prefillPrompt,
  onSourceSaved,
  onRunStudioSlash,
}: ThreadPaneProps) {
  const [mode, setMode] = useState<ResearchMode>("research");
  const [toggles, setToggles] = useState<ToggleSource[]>([]);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const [question, setQuestion] = useState("");
  const [planning, setPlanning] = useState(false);
  const [draftPlan, setDraftPlan] = useState<{
    question: string;
    plan: PlanPayload;
  } | null>(null);

  const [streaming, setStreaming] = useState(false);
  const [streamQuestion, setStreamQuestion] = useState("");
  const [streamContent, setStreamContent] = useState("");
  const [streamCitations, setStreamCitations] = useState<Citation[]>([]);
  const [streamTrace, setStreamTrace] = useState<TraceStep[]>([]);
  const [streamPlan, setStreamPlan] = useState<PlanPayload | null>(null);
  const [streamConsensus, setStreamConsensus] = useState<ConsensusPayload | null>(null);
  const [streamModel, setStreamModel] = useState<string | null>(null);
  const [streamError, setStreamError] = useState<{
    message: string;
    retryAfter?: number;
  } | null>(null);

  const [savingNoteId, setSavingNoteId] = useState<string | null>(null);
  const [savedNoteIds, setSavedNoteIds] = useState<Record<string, boolean>>({});
  const [activeCitation, setActiveCitation] = useState<Citation | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const scrollEndRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  const handleSaveAsNote = async (msg: ChatMessage) => {
    if (!notebookId || !token || savingNoteId || savedNoteIds[msg.id]) return;
    setSavingNoteId(msg.id);
    try {
      const firstLine = msg.content
        .split("\n")
        .map((line) => line.replace(/^#+\s*/, "").trim())
        .find((line) => line.length > 0);
      const title = firstLine ? firstLine.slice(0, 64) : "Saved note";
      const created = await createDirectSource(token, notebookId, {
        type: "note",
        title,
        content: msg.content,
      });
      setSavedNoteIds((prev) => ({ ...prev, [msg.id]: true }));
      onSourceSaved?.(created);
    } catch {
      // Errors surface silently without disrupting message reading
    } finally {
      setSavingNoteId(null);
    }
  };

  useEffect(() => {
    if (!prefillPrompt?.text) return;
    setQuestion(prefillPrompt.text);
    composerRef.current?.focus();
  }, [prefillPrompt]);

  const loadHistory = useCallback(
    async (nbId: string, signal?: AbortSignal) => {
      if (!token) {
        setMessages([]);
        return;
      }
      setLoadingHistory(true);
      setHistoryError(null);
      try {
        const items = await fetchMessages(token, nbId, signal);
        setMessages(items);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setHistoryError(
          err instanceof Error ? err.message : "Could not load conversation history.",
        );
      } finally {
        setLoadingHistory(false);
      }
    },
    [token],
  );

  useEffect(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
    setPlanning(false);
    setDraftPlan(null);
    setStreamContent("");
    setStreamCitations([]);
    setStreamTrace([]);
    setStreamPlan(null);
    setStreamConsensus(null);
    setStreamModel(null);
    setStreamError(null);

    if (!notebookId || !token) {
      setMessages([]);
      setHistoryError(null);
      return;
    }

    const controller = new AbortController();
    void loadHistory(notebookId, controller.signal);
    return () => controller.abort();
  }, [notebookId, token, loadHistory]);

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, streamContent, streamTrace.length]);

  const toggleLiveSource = (id: ToggleSource) => {
    setToggles((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  };

  const handleStop = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
  };

  const handleGeneratePlan = async () => {
    const trimmed = question.trim();
    if (!trimmed || !notebookId || !token || streaming || planning) return;
    setPlanning(true);
    setStreamError(null);
    try {
      const plan = await planResearch(token, notebookId, {
        question: trimmed,
        toggles,
      });
      setDraftPlan({ question: trimmed, plan });
    } catch (err) {
      setStreamError({
        message: err instanceof Error ? err.message : "Could not build query plan.",
      });
    } finally {
      setPlanning(false);
    }
  };

  const handleSend = async (explicitPlan?: { question: string; plan: PlanPayload }) => {
    const trimmed = (explicitPlan ? explicitPlan.question : question).trim();
    if (!trimmed || !notebookId || !token || streaming) return;

    if (!explicitPlan && trimmed.startsWith("/") && onRunStudioSlash) {
      const [cmdRaw, ...rest] = trimmed.split(/\s+/);
      const match = SLASH_COMMANDS.find((s) => s.command === cmdRaw.toLowerCase());
      if (match) {
        setQuestion("");
        setDraftPlan(null);
        onRunStudioSlash(match.tool, rest.join(" ") || undefined);
        return;
      }
    }

    const controller = new AbortController();
    abortRef.current = controller;

    if (!explicitPlan) {
      setQuestion("");
    } else {
      setQuestion("");
      setDraftPlan(null);
    }
    setStreaming(true);
    setStreamQuestion(trimmed);
    setStreamContent("");
    setStreamCitations([]);
    setStreamTrace([]);
    setStreamPlan(explicitPlan?.plan ?? null);
    setStreamConsensus(null);
    setStreamModel(null);
    setStreamError(null);

    let failedStream = false;

    try {
      await streamResearch(
        token,
        notebookId,
        {
          question: trimmed,
          mode,
          source_ids: selectedSourceIds,
          toggles: mode === "research" ? toggles : [],
          plan: mode === "research" && explicitPlan ? explicitPlan.plan : undefined,
        },
        (ev) => {
          if (ev.event === "trace") {
            setStreamTrace((prev) => [...prev, ev.data]);
          } else if (ev.event === "plan") {
            setStreamPlan(ev.data);
          } else if (ev.event === "sources") {
            setStreamCitations(ev.data);
          } else if (ev.event === "consensus") {
            setStreamConsensus(ev.data);
          } else if (ev.event === "token") {
            setStreamContent((prev) => prev + ev.data.text);
          } else if (ev.event === "done") {
            setStreamModel(ev.data.model);
          } else if (ev.event === "error") {
            failedStream = true;
            setStreamError({
              message: ev.data.message,
              retryAfter: ev.data.retry_after,
            });
          }
        },
        controller.signal,
      );

      if (!failedStream && !controller.signal.aborted) {
        await loadHistory(notebookId);
        setStreamQuestion("");
        setStreamContent("");
        setStreamCitations([]);
        setStreamTrace([]);
        setStreamPlan(null);
        setStreamConsensus(null);
        setStreamModel(null);
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        // User stopped stream; keep any partial content visible until next prompt
        return;
      }
      if (err instanceof ApiClientError) {
        setStreamError({
          message: err.message,
          retryAfter: err.retryAfter,
        });
      } else {
        setStreamError({
          message: err instanceof Error ? err.message : "Streaming error occurred.",
        });
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
      setStreaming(false);
    }
  };

  const handleComposerKeyDown = (event: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void handleSend();
    }
  };

  const canSend = Boolean(notebookId && token && question.trim().length > 0 && !streaming);

  return (
    <section
      aria-labelledby="thread-heading"
      className="flex h-full flex-col overflow-hidden rounded-2xl border border-[#2f2e29] bg-[#1f1e1b]"
    >
      {/* Header */}
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-[#2f2e29] px-4">
        <div className="flex items-center gap-2">
          <h2
            id="thread-heading"
            className="text-sm font-semibold tracking-tight text-[#ecebe6]"
          >
            Chat
          </h2>
          {streaming ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-[#d97757]/15 px-2 py-0.5 font-mono text-[10px] text-[#d97757]">
              <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
              streaming
            </span>
          ) : null}
        </div>

        <div
          role="group"
          aria-label="Answer mode"
          className="flex items-center gap-1 rounded-lg border border-[#383630] bg-[#141413] p-0.5 text-[11px]"
        >
          <button
            type="button"
            aria-pressed={mode === "research"}
            onClick={() => setMode("research")}
            disabled={streaming}
            className={
              mode === "research"
                ? "rounded-md bg-[#282723] px-2.5 py-1 font-medium text-[#ecebe6]"
                : "rounded-md px-2.5 py-1 text-[#9c998f] hover:text-[#ecebe6]"
            }
          >
            Research
          </button>
          <button
            type="button"
            aria-pressed={mode === "optimised"}
            onClick={() => setMode("optimised")}
            disabled={streaming}
            className={
              mode === "optimised"
                ? "rounded-md bg-[#282723] px-2.5 py-1 font-medium text-[#ecebe6]"
                : "rounded-md px-2.5 py-1 text-[#9c998f] hover:text-[#ecebe6]"
            }
          >
            Optimised
          </button>
        </div>
      </div>

      {/* Scrollable reading canvas */}
      <div className="scroller flex-1 overflow-y-auto px-5 py-5">
        {!notebookId ? (
          <div className="mx-auto flex h-full max-w-lg flex-col items-center justify-center text-center">
            <p className="text-sm font-medium text-[#ecebe6]">Select or create a notebook</p>
            <p className="mt-1 text-xs text-[#9c998f]">
              Add documents in the Sources card, select what to ground against, and ask questions here.
            </p>
          </div>
        ) : loadingHistory && messages.length === 0 ? (
          <div className="flex h-full items-center justify-center gap-2 text-xs text-[#9c998f]">
            <Loader2 className="h-4 w-4 animate-spin text-[#d97757]" aria-hidden="true" />
            Loading conversation…
          </div>
        ) : historyError ? (
          <div className="mx-auto max-w-xl rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">
            {historyError}
          </div>
        ) : messages.length === 0 && !streaming && !streamQuestion ? (
          <div className="mx-auto flex h-full max-w-xl flex-col justify-center space-y-4">
            <div className="rounded-xl border border-[#2f2e29] bg-[#141413] p-4">
              <div className="mb-2 flex items-center justify-between font-mono text-[11px] text-[#9c998f]">
                <span className="flex items-center gap-1.5 text-[#ecebe6]">
                  <Terminal className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
                  hybrid retrieval + cited streaming
                </span>
                <span className="flex items-center gap-1">
                  <Cpu className="h-3 w-3" aria-hidden="true" />
                  {mode === "research" ? "RRF + Rerank" : "RRF Fast"}
                </span>
              </div>
              <p className="text-xs leading-relaxed text-[#9c998f]">
                Ask a question grounded in your{" "}
                <span className="font-mono text-[#ecebe6]">
                  {selectedSourceIds.length}
                </span>{" "}
                checked {selectedSourceIds.length === 1 ? "source" : "sources"}. Click any inline
                citation chip to inspect the exact retrieved passage in the drawer.
              </p>
            </div>
          </div>
        ) : (
          <div className="mx-auto max-w-3xl space-y-5">
            {messages.map((msg) =>
              msg.role === "user" ? (
                <div key={msg.id} className="flex justify-end">
                  <div className="max-w-[85%] rounded-2xl border border-[#383630] bg-[#282723] px-4 py-2.5 text-sm text-[#ecebe6] whitespace-pre-wrap break-words">
                    {msg.content}
                  </div>
                </div>
              ) : (
                <article
                  key={msg.id}
                  className="rounded-2xl border border-[#2f2e29] bg-[#141413]/75 p-4"
                >
                  <TracePanel trace={msg.trace} />
                  <PlanSummaryBar plan={msg.plan} />

                  <MarkdownRenderer
                    content={msg.content}
                    citations={msg.citations}
                    onSelectCitation={setActiveCitation}
                  />

                  <ConsensusCard consensus={msg.consensus} />

                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[#2f2e29] pt-2.5">
                    <div className="flex flex-wrap gap-1.5">
                      {msg.citations.map((cit) => (
                        <button
                          key={cit.sid}
                          type="button"
                          onClick={() => setActiveCitation(cit)}
                          className="inline-flex items-center gap-1 rounded-md border border-[#383630] bg-[#1f1e1b] px-2 py-0.5 font-mono text-[11px] text-[#c8c5bc] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6]"
                        >
                          <span className="text-[#d97757]">{cit.sid}</span>
                          <span>· {formatLocatorLabel(cit.locator)}</span>
                        </button>
                      ))}
                    </div>

                    {msg.model ? (
                      <span className="inline-flex items-center gap-1 rounded-md bg-[#1f1e1b] px-2 py-0.5 font-mono text-[10px] text-[#9c998f]">
                        <Cpu className="h-3 w-3" aria-hidden="true" />
                        {msg.model}
                      </span>
                    ) : null}
                  </div>

                  <div
                    data-no-print="true"
                    className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-[#2f2e29]/60 pt-2"
                  >
                    <button
                      type="button"
                      disabled={savingNoteId === msg.id || savedNoteIds[msg.id]}
                      onClick={() => void handleSaveAsNote(msg)}
                      className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] bg-[#1f1e1b] px-2 py-0.5 font-mono text-[10px] text-[#c8c5bc] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6] disabled:opacity-65"
                    >
                      {savedNoteIds[msg.id] ? (
                        <Check className="h-3 w-3 text-[#58b88a]" aria-hidden="true" />
                      ) : savingNoteId === msg.id ? (
                        <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                      ) : (
                        <BookmarkPlus className="h-3 w-3 text-[#d97757]" aria-hidden="true" />
                      )}
                      {savedNoteIds[msg.id] ? "Saved as note" : "Save answer as note"}
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        exportMarkdown(`answer-${msg.id.slice(0, 8)}.md`, msg.content)
                      }
                      className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] bg-[#1f1e1b] px-2 py-0.5 font-mono text-[10px] text-[#c8c5bc] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6]"
                    >
                      <FileCode2 className="h-3 w-3" aria-hidden="true" />
                      .md
                    </button>
                    {msg.citations.length > 0 ? (
                      <button
                        type="button"
                        onClick={() =>
                          exportCitationsBibtex(
                            `refs-${msg.id.slice(0, 8)}.bib`,
                            msg.citations,
                          )
                        }
                        className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] bg-[#1f1e1b] px-2 py-0.5 font-mono text-[10px] text-[#c8c5bc] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6]"
                      >
                        <BookCopy className="h-3 w-3" aria-hidden="true" />
                        BibTeX
                      </button>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => window.print()}
                      className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] bg-[#1f1e1b] px-2 py-0.5 font-mono text-[10px] text-[#c8c5bc] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6]"
                    >
                      <Printer className="h-3 w-3" aria-hidden="true" />
                      PDF
                    </button>
                  </div>
                </article>
              ),
            )}

            {streaming || streamQuestion ? (
              <div className="space-y-4">
                <div className="flex justify-end">
                  <div className="max-w-[85%] rounded-2xl border border-[#383630] bg-[#282723] px-4 py-2.5 text-sm text-[#ecebe6] whitespace-pre-wrap break-words">
                    {streamQuestion}
                  </div>
                </div>

                <article className="rounded-2xl border border-[#383630] bg-[#141413]/90 p-4">
                  <TracePanel trace={streamTrace} defaultExpanded={true} />
                  <PlanSummaryBar plan={streamPlan} />

                  {streamContent ? (
                    <MarkdownRenderer
                      content={streamContent}
                      citations={streamCitations}
                      onSelectCitation={setActiveCitation}
                    />
                  ) : streaming ? (
                    <p className="flex items-center gap-2 font-mono text-xs text-[#9c998f]">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-[#d97757]" aria-hidden="true" />
                      Retrieving sources and generating answer…
                    </p>
                  ) : null}

                  <ConsensusCard consensus={streamConsensus} />

                  {streamError ? (
                    <div
                      role="alert"
                      className="mt-3 flex items-start gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200"
                    >
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
                      <div>
                        <p>{streamError.message}</p>
                        {streamError.retryAfter ? (
                          <p className="mt-1 font-mono text-[11px] text-amber-300">
                            Retry in ~{streamError.retryAfter}s
                          </p>
                        ) : null}
                      </div>
                    </div>
                  ) : null}

                  {streamCitations.length > 0 || streamModel ? (
                    <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[#2f2e29] pt-2.5">
                      <div className="flex flex-wrap gap-1.5">
                        {streamCitations.map((cit) => (
                          <button
                            key={cit.sid}
                            type="button"
                            onClick={() => setActiveCitation(cit)}
                            className="inline-flex items-center gap-1 rounded-md border border-[#383630] bg-[#1f1e1b] px-2 py-0.5 font-mono text-[11px] text-[#c8c5bc] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6]"
                          >
                            <span className="text-[#d97757]">{cit.sid}</span>
                            <span>· {formatLocatorLabel(cit.locator)}</span>
                          </button>
                        ))}
                      </div>
                      {streamModel ? (
                        <span className="inline-flex items-center gap-1 rounded-md bg-[#1f1e1b] px-2 py-0.5 font-mono text-[10px] text-[#9c998f]">
                          <Cpu className="h-3 w-3" aria-hidden="true" />
                          {streamModel}
                        </span>
                      ) : null}
                    </div>
                  ) : null}
                </article>
              </div>
            ) : null}
            <div ref={scrollEndRef} />
          </div>
        )}
      </div>

      {/* Bottom floating composer */}
      <div className="shrink-0 px-4 pb-4 pt-1">
        {draftPlan && mode === "research" ? (
          <div className="mx-auto mb-2 max-w-3xl rounded-2xl border border-[#d97757]/50 bg-[#1b1a17] p-3 shadow-lg">
            <div className="mb-2 flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 font-mono text-[11px] font-medium text-[#ecebe6]">
                <ListChecks className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
                Editable Query Plan
              </span>
              <button
                type="button"
                onClick={() => setDraftPlan(null)}
                aria-label="Discard plan"
                className="inline-flex h-6 w-6 items-center justify-center rounded text-[#9c998f] hover:text-[#ecebe6]"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            <div className="space-y-1.5">
              {draftPlan.plan.queries.length === 0 ? (
                <p className="font-mono text-[11px] text-[#9c998f]">
                  Indexed notebook sources only (no live queries).
                </p>
              ) : (
                draftPlan.plan.queries.map((qVal, idx) => (
                  <div key={idx} className="flex items-center gap-1.5">
                    <input
                      type="text"
                      value={qVal}
                      aria-label={`Search query ${idx + 1}`}
                      onChange={(e) => {
                        const nextQueries = [...draftPlan.plan.queries];
                        nextQueries[idx] = e.target.value;
                        setDraftPlan({
                          ...draftPlan,
                          plan: { ...draftPlan.plan, queries: nextQueries },
                        });
                      }}
                      className="min-w-0 flex-1 rounded-lg border border-[#383630] bg-[#141413] px-2.5 py-1 font-mono text-xs text-[#ecebe6] focus:outline-none"
                    />
                    <button
                      type="button"
                      aria-label={`Remove query ${idx + 1}`}
                      onClick={() => {
                        const nextQueries = draftPlan.plan.queries.filter((_, i) => i !== idx);
                        setDraftPlan({
                          ...draftPlan,
                          plan: { ...draftPlan.plan, queries: nextQueries },
                        });
                      }}
                      className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[#2f2e29] text-[#9c998f] hover:text-[#ecebe6]"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </div>
                ))
              )}
            </div>

            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                {draftPlan.plan.queries.length < 3 ? (
                  <button
                    type="button"
                    onClick={() =>
                      setDraftPlan({
                        ...draftPlan,
                        plan: {
                          ...draftPlan.plan,
                          queries: [...draftPlan.plan.queries, draftPlan.question],
                        },
                      })
                    }
                    className="inline-flex items-center gap-1 rounded-md border border-[#383630] bg-[#141413] px-2 py-0.5 font-mono text-[11px] text-[#9c998f] hover:text-[#ecebe6]"
                  >
                    <Plus className="h-3 w-3" aria-hidden="true" />
                    Add query
                  </button>
                ) : null}

                {toggles.map((src) => {
                  const included = draftPlan.plan.sources.includes(src);
                  return (
                    <button
                      key={src}
                      type="button"
                      aria-pressed={included}
                      onClick={() => {
                        const nextSources = included
                          ? draftPlan.plan.sources.filter((s) => s !== src)
                          : [...draftPlan.plan.sources, src];
                        setDraftPlan({
                          ...draftPlan,
                          plan: { ...draftPlan.plan, sources: nextSources },
                        });
                      }}
                      className={
                        included
                          ? "rounded-full border border-[#d97757]/60 bg-[#d97757]/15 px-2 py-0.5 font-mono text-[10px] text-[#d97757]"
                          : "rounded-full border border-[#2f2e29] px-2 py-0.5 font-mono text-[10px] text-[#9c998f]"
                      }
                    >
                      {src}
                    </button>
                  );
                })}
              </div>

              <button
                type="button"
                onClick={() => void handleSend(draftPlan)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#d97757] px-3 py-1 text-xs font-medium text-[#141413] hover:bg-[#e3886a]"
              >
                Run Plan
                <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          </div>
        ) : null}

        <div className="mx-auto max-w-3xl rounded-2xl border border-[#383630] bg-[#141413] p-3 shadow-lg">
          {question.trim().startsWith("/") && onRunStudioSlash ? (
            <div className="mb-2 flex flex-wrap gap-1.5 border-b border-[#2f2e29] pb-2">
              {SLASH_COMMANDS.filter((item) =>
                item.command.startsWith(question.trim().split(/\s+/)[0].toLowerCase()),
              ).map((item) => (
                <button
                  key={item.command}
                  type="button"
                  onClick={() => {
                    setQuestion("");
                    onRunStudioSlash(item.tool);
                  }}
                  className="inline-flex items-center gap-1 rounded-md border border-[#d97757]/50 bg-[#d97757]/10 px-2 py-0.5 font-mono text-[10px] text-[#d97757] hover:bg-[#d97757]/20"
                >
                  <span>{item.command}</span>
                  <span className="text-[#c8c5bc]">· {item.description}</span>
                </button>
              ))}
            </div>
          ) : null}
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center gap-1 text-[11px] text-[#9c998f]">
              <SlidersHorizontal className="h-3 w-3" aria-hidden="true" />
              Live:
            </span>
            {LIVE_TOGGLE_OPTIONS.map((item) => {
              const active = toggles.includes(item.id);
              const disabled = mode === "optimised" || streaming;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-pressed={active}
                  disabled={disabled}
                  onClick={() => toggleLiveSource(item.id)}
                  className={
                    active && mode === "research"
                      ? "rounded-full border border-[#d97757]/70 bg-[#d97757]/15 px-2.5 py-0.5 text-[11px] font-medium text-[#d97757]"
                      : "rounded-full border border-[#2f2e29] bg-[#1f1e1b] px-2.5 py-0.5 text-[11px] text-[#9c998f] hover:text-[#ecebe6] disabled:opacity-45"
                  }
                >
                  {item.label}
                </button>
              );
            })}
          </div>

          <div className="flex items-end gap-2">
            <textarea
              ref={composerRef}
              rows={1}
              value={question}
              disabled={!notebookId || !token || streaming}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={handleComposerKeyDown}
              aria-label="Ask a question"
              placeholder={
                !token
                  ? "Configure APP_TOKEN in Settings to start researching…"
                  : !notebookId
                    ? "Create or select a notebook first…"
                    : "Ask a question grounded in selected sources… (Enter to send)"
              }
              className="max-h-36 min-h-8 min-w-0 flex-1 resize-none bg-transparent py-1 text-sm text-[#ecebe6] placeholder:text-[#7c796f] focus:outline-none disabled:cursor-not-allowed"
            />
            <span className="shrink-0 pb-1.5 font-mono text-[11px] text-[#9c998f]">
              {selectedSourceIds.length} {selectedSourceIds.length === 1 ? "source" : "sources"}
            </span>
            {mode === "research" && !streaming ? (
              <button
                type="button"
                disabled={!canSend || planning}
                onClick={() => void handleGeneratePlan()}
                aria-label="Preview and edit search plan"
                className="inline-flex h-8 shrink-0 items-center gap-1 rounded-full border border-[#383630] bg-[#1f1e1b] px-2.5 text-xs text-[#c8c5bc] transition-colors hover:border-[#d97757]/60 hover:text-[#ecebe6] disabled:cursor-not-allowed disabled:opacity-40"
              >
                {planning ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-[#d97757]" aria-hidden="true" />
                ) : (
                  <ListChecks className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
                )}
                Plan
              </button>
            ) : null}
            {streaming ? (
              <button
                type="button"
                onClick={handleStop}
                aria-label="Stop response"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[#383630] bg-[#282723] text-[#ecebe6] hover:border-[#d97757]"
              >
                <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
              </button>
            ) : (
              <button
                type="button"
                disabled={!canSend}
                onClick={() => void handleSend()}
                aria-label="Send prompt"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#d97757] text-[#141413] transition-opacity hover:bg-[#e3886a] disabled:cursor-not-allowed disabled:opacity-40"
              >
                <ArrowUp className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </div>

      <CitationDrawer
        citation={activeCitation}
        onClose={() => setActiveCitation(null)}
      />
    </section>
  );
}
