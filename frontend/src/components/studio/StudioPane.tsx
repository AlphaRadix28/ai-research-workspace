import { useCallback, useEffect, useId, useMemo, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  Clock,
  FileText,
  GitCompareArrows,
  GitFork,
  HelpCircle,
  Loader2,
  PanelRightClose,
  Presentation,
  SlidersHorizontal,
  Table2,
  Volume2,
} from "lucide-react";
import {
  ApiClientError,
  fetchArtifacts,
  generateStudioArtifact,
} from "@/lib/api";
import type {
  AudioArtifactData,
  Citation,
  DisagreementArtifactData,
  FlashcardsArtifactData,
  MindMapArtifactData,
  MindMapNodeData,
  PageRangeSpec,
  QuizArtifactData,
  ReportArtifactData,
  ReportKind,
  SlidesArtifactData,
  SourceItem,
  StudioArtifact,
  TableArtifactData,
  TimelineArtifactData,
} from "@/lib/types";
import { CitationDrawer } from "@/components/thread/CitationDrawer";
import { MindMapCanvas } from "./MindMapCanvas";
import {
  AudioOverviewViewer,
  DisagreementViewer,
  SlidesViewer,
  TimelineViewer,
} from "./StretchOutputs";
import {
  DataTableViewer,
  FlashcardsViewer,
  QuizViewer,
  ReportViewer,
} from "./StudyOutputs";

export type ActiveStudioTool =
  | "mindmap"
  | "report"
  | "table"
  | "timeline"
  | "flashcards"
  | "quiz"
  | "disagreement"
  | "audio"
  | "slides";

export interface ExternalStudioCommand {
  id: number;
  tool: ActiveStudioTool;
  instruction?: string;
}

interface StudioPaneProps {
  token?: string;
  notebookId?: string | null;
  sources?: SourceItem[];
  selectedSourceIds?: string[];
  onAskInThread?: (promptText: string) => void;
  onCollapse?: () => void;
  externalCommand?: ExternalStudioCommand | null;
}

const NON_PAGINATED_TYPES = new Set(["repo", "audio", "youtube"]);

const CORE_TILES: Array<{
  id: ActiveStudioTool;
  label: string;
  icon: typeof GitFork;
  color: string;
}> = [
  { id: "mindmap", label: "Mind Map", icon: GitFork, color: "text-[#d97757]" },
  { id: "report", label: "Reports", icon: FileText, color: "text-[#58b88a]" },
  { id: "table", label: "Data Table", icon: Table2, color: "text-[#c9b896]" },
  { id: "timeline", label: "Timeline", icon: Clock, color: "text-[#d97757]" },
];

const SECONDARY_TOOLS: Array<{
  id: ActiveStudioTool;
  label: string;
  icon: typeof BookOpen;
  color: string;
}> = [
  { id: "flashcards", label: "Flashcards", icon: BookOpen, color: "text-[#d97757]" },
  { id: "quiz", label: "Quiz", icon: HelpCircle, color: "text-[#58b88a]" },
  { id: "disagreement", label: "Compare", icon: GitCompareArrows, color: "text-[#c9b896]" },
  { id: "audio", label: "Audio", icon: Volume2, color: "text-[#d97757]" },
  { id: "slides", label: "Slides", icon: Presentation, color: "text-[#58b88a]" },
];

const REPORT_KINDS: Array<{ id: ReportKind; label: string }> = [
  { id: "briefing", label: "Briefing" },
  { id: "study_guide", label: "Study Guide" },
  { id: "faq", label: "FAQ" },
];

const GENERATE_LABELS: Record<ActiveStudioTool, string> = {
  mindmap: "Generate Map",
  report: "Generate Report",
  table: "Generate Table",
  timeline: "Generate Timeline",
  flashcards: "Generate Cards",
  quiz: "Generate Quiz",
  disagreement: "Compare Claims",
  audio: "Generate Audio",
  slides: "Generate Slides",
};

const ARTIFACT_TAB_PREFIX: Record<ActiveStudioTool, string> = {
  mindmap: "Map",
  report: "Report",
  table: "Table",
  timeline: "Timeline",
  flashcards: "Deck",
  quiz: "Quiz",
  disagreement: "Diff",
  audio: "Audio",
  slides: "Deck",
};

export function StudioPane({
  token = "",
  notebookId = null,
  sources = [],
  selectedSourceIds = [],
  onAskInThread,
  onCollapse,
  externalCommand = null,
}: StudioPaneProps) {
  const instructionId = useId();
  const [activeTool, setActiveTool] = useState<ActiveStudioTool>("mindmap");
  const [reportKind, setReportKind] = useState<ReportKind>("briefing");
  const [artifacts, setArtifacts] = useState<StudioArtifact[]>([]);
  const [selectedByTool, setSelectedByTool] = useState<
    Partial<Record<ActiveStudioTool, string>>
  >({});
  const [loadingArtifacts, setLoadingArtifacts] = useState(false);

  const [instruction, setInstruction] = useState("");
  const [showRanges, setShowRanges] = useState(false);
  const [rangeDrafts, setRangeDrafts] = useState<
    Record<string, { from: string; to: string }>
  >({});

  const [generating, setGenerating] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [activeCitation, setActiveCitation] = useState<Citation | null>(null);

  const readySelectedSources = useMemo(() => {
    const selectedSet = new Set(selectedSourceIds);
    return sources.filter(
      (s) => s.status === "ready" && (selectedSet.size === 0 || selectedSet.has(s.id)),
    );
  }, [sources, selectedSourceIds]);

  const loadArtifacts = useCallback(
    async (nbId: string, signal?: AbortSignal) => {
      if (!token) {
        setArtifacts([]);
        return;
      }
      setLoadingArtifacts(true);
      try {
        const items = await fetchArtifacts(token, nbId, undefined, signal);
        setArtifacts(items);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
      } finally {
        setLoadingArtifacts(false);
      }
    },
    [token],
  );

  useEffect(() => {
    setErrorMsg(null);
    if (!notebookId || !token) {
      setArtifacts([]);
      setSelectedByTool({});
      return;
    }
    const controller = new AbortController();
    void loadArtifacts(notebookId, controller.signal);
    return () => controller.abort();
  }, [notebookId, token, loadArtifacts]);

  const runGenerateForTool = useCallback(
    async (tool: ActiveStudioTool, customInstruction?: string) => {
      if (!notebookId || !token || generating) return;
      if (readySelectedSources.length === 0) {
        setErrorMsg("Select at least one ready source in Sources first.");
        return;
      }

      const pageRanges: PageRangeSpec[] = [];
      for (const src of readySelectedSources) {
        if (NON_PAGINATED_TYPES.has(src.type)) continue;
        const draft = rangeDrafts[src.id];
        if (!draft) continue;
        const fromVal = Number.parseInt(draft.from.trim(), 10);
        const toVal = Number.parseInt(draft.to.trim(), 10);
        if (
          Number.isFinite(fromVal) &&
          Number.isFinite(toVal) &&
          fromVal >= 1 &&
          toVal >= fromVal
        ) {
          pageRanges.push({ source_id: src.id, from: fromVal, to: toVal });
        }
      }

      const effInstruction =
        customInstruction !== undefined ? customInstruction.trim() : instruction.trim();

      setGenerating(true);
      setErrorMsg(null);
      try {
        const created = await generateStudioArtifact(token, notebookId, tool, {
          source_ids: readySelectedSources.map((s) => s.id),
          page_ranges: pageRanges,
          instruction: effInstruction || undefined,
          report_kind: tool === "report" ? reportKind : undefined,
        });
        setArtifacts((prev) => [
          created,
          ...prev.filter((item) => item.id !== created.id),
        ]);
        setSelectedByTool((prev) => ({ ...prev, [tool]: created.id }));
      } catch (err) {
        if (err instanceof ApiClientError) {
          const retryHint = err.retryAfter ? ` Retry in ~${err.retryAfter}s.` : "";
          setErrorMsg(`${err.message}${retryHint}`);
        } else {
          setErrorMsg(
            err instanceof Error
              ? err.message
              : `Failed to generate ${tool} output.`,
          );
        }
      } finally {
        setGenerating(false);
      }
    },
    [
      notebookId,
      token,
      generating,
      readySelectedSources,
      rangeDrafts,
      instruction,
      reportKind,
    ],
  );

  useEffect(() => {
    if (!externalCommand) return;
    setActiveTool(externalCommand.tool);
    if (externalCommand.instruction !== undefined) {
      setInstruction(externalCommand.instruction);
    }
    void runGenerateForTool(externalCommand.tool, externalCommand.instruction);
  }, [externalCommand]);

  const toolArtifacts = useMemo(
    () => artifacts.filter((a) => a.type === activeTool),
    [artifacts, activeTool],
  );

  const selectedArtifactId = selectedByTool[activeTool];
  const activeArtifact =
    toolArtifacts.find((a) => a.id === selectedArtifactId) ??
    toolArtifacts[0] ??
    null;

  const handleAskNode = (node: MindMapNodeData) => {
    if (!onAskInThread) return;
    onAskInThread(`Explain "${node.label}" in detail: ${node.summary}`);
  };

  return (
    <section
      aria-labelledby="studio-heading"
      className="flex h-full flex-col overflow-hidden rounded-2xl border border-[#2f2e29] bg-[#1f1e1b]"
    >
      {/* Header */}
      <div
        data-no-print="true"
        className="flex h-12 shrink-0 items-center justify-between border-b border-[#2f2e29] px-4"
      >
        <h2
          id="studio-heading"
          className="text-sm font-semibold tracking-tight text-[#ecebe6]"
        >
          Studio
        </h2>
        {onCollapse ? (
          <button
            type="button"
            onClick={onCollapse}
            aria-label="Collapse Studio panel"
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#9c998f] transition-colors hover:bg-[#282723] hover:text-[#ecebe6]"
          >
            <PanelRightClose className="h-4 w-4" aria-hidden="true" />
          </button>
        ) : null}
      </div>

      <div className="scroller flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3.5">
        {/* Primary Core Studio 2x2 Grid: Mind Map, Reports, Data Table, Timeline */}
        <div data-no-print="true" className="grid shrink-0 grid-cols-2 gap-2">
          {CORE_TILES.map(({ id, label, icon: Icon, color }) => {
            const count = artifacts.filter((a) => a.type === id).length;
            const selected = activeTool === id;
            return (
              <button
                key={id}
                type="button"
                aria-pressed={selected}
                onClick={() => {
                  setActiveTool(id);
                  setErrorMsg(null);
                }}
                className={
                  selected
                    ? "flex flex-col items-start justify-between rounded-xl border border-[#d97757]/70 bg-[#282723] p-2.5 text-left transition-colors"
                    : "flex flex-col items-start justify-between rounded-xl border border-[#383630] bg-[#282723] p-2.5 text-left transition-colors hover:border-[#4b4840]"
                }
              >
                <div className="flex w-full items-center justify-between">
                  <Icon className={`h-4 w-4 ${color}`} aria-hidden="true" />
                  {count > 0 ? (
                    <span className="rounded bg-[#d97757]/15 px-1.5 py-0.5 font-mono text-[10px] text-[#d97757]">
                      {count}
                    </span>
                  ) : null}
                </div>
                <span className="mt-2 text-xs font-medium text-[#ecebe6]">{label}</span>
              </button>
            );
          })}
        </div>

        {/* Compact Secondary Study & Stretch Strip */}
        <div data-no-print="true" className="flex shrink-0 flex-wrap gap-1.5">
          {SECONDARY_TOOLS.map(({ id, label, icon: Icon, color }) => {
            const count = artifacts.filter((a) => a.type === id).length;
            const selected = activeTool === id;
            return (
              <button
                key={id}
                type="button"
                aria-pressed={selected}
                onClick={() => {
                  setActiveTool(id);
                  setErrorMsg(null);
                }}
                className={
                  selected
                    ? "inline-flex flex-1 min-w-[82px] items-center justify-between gap-1 rounded-lg border border-[#d97757]/70 bg-[#282723] px-2 py-1.5 text-[11px] font-medium text-[#ecebe6] transition-colors"
                    : "inline-flex flex-1 min-w-[82px] items-center justify-between gap-1 rounded-lg border border-[#2f2e29] bg-[#141413] px-2 py-1.5 text-[11px] font-medium text-[#c8c5bc] transition-colors hover:border-[#383630] hover:text-[#ecebe6]"
                }
              >
                <span className="flex items-center gap-1">
                  <Icon className={`h-3 w-3 ${color}`} aria-hidden="true" />
                  {label}
                </span>
                {count > 0 ? (
                  <span className="rounded bg-[#d97757]/15 px-1 font-mono text-[9px] text-[#d97757]">
                    {count}
                  </span>
                ) : null}
              </button>
            );
          })}
        </div>

        {/* Generator Controls */}
        <div className="flex min-h-0 flex-1 flex-col gap-2.5">
          <div
            data-no-print="true"
            className="shrink-0 space-y-2 rounded-xl border border-[#2f2e29] bg-[#141413] p-3"
          >
            {activeTool === "report" ? (
              <div
                role="group"
                aria-label="Report format"
                className="flex items-center gap-1 rounded-lg border border-[#2f2e29] bg-[#1b1a17] p-0.5"
              >
                {REPORT_KINDS.map((kind) => (
                  <button
                    key={kind.id}
                    type="button"
                    aria-pressed={reportKind === kind.id}
                    onClick={() => setReportKind(kind.id)}
                    className={
                      reportKind === kind.id
                        ? "flex-1 rounded-md bg-[#282723] px-2 py-1 text-[11px] font-medium text-[#ecebe6]"
                        : "flex-1 rounded-md px-2 py-1 text-[11px] text-[#9c998f] hover:text-[#ecebe6]"
                    }
                  >
                    {kind.label}
                  </button>
                ))}
              </div>
            ) : null}

            <div>
              <label
                htmlFor={instructionId}
                className="mb-1 block font-mono text-[10px] uppercase tracking-wider text-[#9c998f]"
              >
                Focus instruction (optional)
              </label>
              <input
                id={instructionId}
                type="text"
                value={instruction}
                disabled={generating || !notebookId}
                onChange={(e) => setInstruction(e.target.value)}
                placeholder="e.g. Compare training cost & scaling limits"
                className="w-full rounded-lg border border-[#383630] bg-[#1b1a17] px-2.5 py-1.5 text-xs text-[#ecebe6] placeholder:text-[#7c796f] focus:outline-none"
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => setShowRanges((v) => !v)}
                aria-expanded={showRanges}
                className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] px-2 py-1 font-mono text-[10px] text-[#9c998f] hover:border-[#383630] hover:text-[#ecebe6]"
              >
                <SlidersHorizontal className="h-3 w-3" aria-hidden="true" />
                Ranges ({readySelectedSources.length} src)
              </button>

              <button
                type="button"
                disabled={!notebookId || !token || generating}
                onClick={() => void runGenerateForTool(activeTool)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#d97757] px-3 py-1.5 text-xs font-medium text-[#141413] hover:bg-[#e3886a] disabled:cursor-not-allowed disabled:opacity-45"
              >
                {generating ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : null}
                {generating ? "Generating…" : GENERATE_LABELS[activeTool]}
              </button>
            </div>

            {showRanges && readySelectedSources.length > 0 ? (
              <div className="space-y-1.5 border-t border-[#2f2e29] pt-2">
                {readySelectedSources.map((src) => {
                  const isNonPaginated = NON_PAGINATED_TYPES.has(src.type);
                  const draft = rangeDrafts[src.id] ?? { from: "", to: "" };
                  return (
                    <div
                      key={src.id}
                      className="flex items-center justify-between gap-2 text-[11px]"
                    >
                      <span className="min-w-0 flex-1 truncate text-[#c8c5bc]">
                        {src.title}
                      </span>
                      {isNonPaginated ? (
                        <span className="shrink-0 font-mono text-[10px] text-[#7c796f]">
                          Full ({src.type})
                        </span>
                      ) : (
                        <div className="flex shrink-0 items-center gap-1">
                          <input
                            type="number"
                            min={1}
                            aria-label={`${src.title} from unit`}
                            placeholder="From"
                            value={draft.from}
                            onChange={(e) =>
                              setRangeDrafts((prev) => ({
                                ...prev,
                                [src.id]: { ...draft, from: e.target.value },
                              }))
                            }
                            className="w-14 rounded border border-[#383630] bg-[#1b1a17] px-1.5 py-0.5 font-mono text-[10px] text-[#ecebe6]"
                          />
                          <span className="text-[#7c796f]">-</span>
                          <input
                            type="number"
                            min={1}
                            aria-label={`${src.title} to unit`}
                            placeholder="To"
                            value={draft.to}
                            onChange={(e) =>
                              setRangeDrafts((prev) => ({
                                ...prev,
                                [src.id]: { ...draft, to: e.target.value },
                              }))
                            }
                            className="w-14 rounded border border-[#383630] bg-[#1b1a17] px-1.5 py-0.5 font-mono text-[10px] text-[#ecebe6]"
                          />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            ) : null}
          </div>

          {errorMsg ? (
            <div
              role="alert"
              data-no-print="true"
              className="flex shrink-0 items-start gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs text-amber-200"
            >
              <AlertTriangle
                className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400"
                aria-hidden="true"
              />
              <span>{errorMsg}</span>
            </div>
          ) : null}

          {toolArtifacts.length > 1 ? (
            <div data-no-print="true" className="flex shrink-0 flex-wrap gap-1">
              {toolArtifacts.slice(0, 5).map((art, idx) => (
                <button
                  key={art.id}
                  type="button"
                  onClick={() =>
                    setSelectedByTool((prev) => ({ ...prev, [activeTool]: art.id }))
                  }
                  className={
                    art.id === activeArtifact?.id
                      ? "rounded-md border border-[#d97757]/60 bg-[#d97757]/15 px-2 py-0.5 font-mono text-[10px] text-[#d97757]"
                      : "rounded-md border border-[#2f2e29] bg-[#141413] px-2 py-0.5 font-mono text-[10px] text-[#9c998f] hover:text-[#ecebe6]"
                  }
                >
                  {ARTIFACT_TAB_PREFIX[activeTool]} {toolArtifacts.length - idx}
                </button>
              ))}
            </div>
          ) : null}

          {loadingArtifacts && !activeArtifact ? (
            <div className="flex flex-1 items-center justify-center gap-2 rounded-xl border border-[#2f2e29] bg-[#141413]/50 p-5 text-xs text-[#9c998f]">
              <Loader2
                className="h-4 w-4 animate-spin text-[#d97757]"
                aria-hidden="true"
              />
              Loading Studio outputs…
            </div>
          ) : activeArtifact ? (
            activeTool === "mindmap" ? (
              <MindMapCanvas
                artifact={activeArtifact as StudioArtifact<MindMapArtifactData>}
                onSelectCitation={setActiveCitation}
                onAskAboutNode={handleAskNode}
              />
            ) : activeTool === "report" ? (
              <ReportViewer
                artifact={activeArtifact as StudioArtifact<ReportArtifactData>}
                onSelectCitation={setActiveCitation}
              />
            ) : activeTool === "flashcards" ? (
              <FlashcardsViewer
                artifact={activeArtifact as StudioArtifact<FlashcardsArtifactData>}
                onSelectCitation={setActiveCitation}
              />
            ) : activeTool === "quiz" ? (
              <QuizViewer
                artifact={activeArtifact as StudioArtifact<QuizArtifactData>}
                onSelectCitation={setActiveCitation}
              />
            ) : activeTool === "disagreement" ? (
              <DisagreementViewer
                artifact={activeArtifact as StudioArtifact<DisagreementArtifactData>}
                onSelectCitation={setActiveCitation}
              />
            ) : activeTool === "timeline" ? (
              <TimelineViewer
                artifact={activeArtifact as StudioArtifact<TimelineArtifactData>}
                onSelectCitation={setActiveCitation}
              />
            ) : activeTool === "audio" ? (
              <AudioOverviewViewer
                artifact={activeArtifact as StudioArtifact<AudioArtifactData>}
              />
            ) : activeTool === "slides" ? (
              <SlidesViewer
                artifact={activeArtifact as StudioArtifact<SlidesArtifactData>}
                onSelectCitation={setActiveCitation}
              />
            ) : (
              <DataTableViewer
                artifact={activeArtifact as StudioArtifact<TableArtifactData>}
                onSelectCitation={setActiveCitation}
              />
            )
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[#2f2e29] bg-[#141413]/50 p-5 text-center">
              <p className="text-xs font-medium text-[#d97757]">
                Studio output will be saved here
              </p>
              <p className="mt-1.5 text-[11px] leading-relaxed text-[#9c998f]">
                Generate cited Mind Maps, Reports, Data Tables, Timelines, Flashcards,
                Quizzes, Claim Comparisons, Audio Overviews, and Slide Decks.
              </p>
            </div>
          )}
        </div>
      </div>

      <CitationDrawer
        citation={activeCitation}
        onClose={() => setActiveCitation(null)}
      />
    </section>
  );
}
