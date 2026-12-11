import { useCallback, useEffect, useId, useMemo, useState } from "react";
import {
  AlertTriangle,
  Clock,
  FileText,
  GitFork,
  Loader2,
  PanelRightClose,
  SlidersHorizontal,
  Table2,
} from "lucide-react";
import { ApiClientError, fetchArtifacts, generateMindMap } from "@/lib/api";
import type {
  Citation,
  MindMapNodeData,
  PageRangeSpec,
  SourceItem,
  StudioArtifact,
} from "@/lib/types";
import { CitationDrawer } from "@/components/thread/CitationDrawer";
import { MindMapCanvas } from "./MindMapCanvas";

interface StudioPaneProps {
  token?: string;
  notebookId?: string | null;
  sources?: SourceItem[];
  selectedSourceIds?: string[];
  onAskInThread?: (promptText: string) => void;
  onCollapse?: () => void;
}

const NON_PAGINATED_TYPES = new Set(["repo", "audio", "youtube"]);

const UPCOMING_TILES = [
  { label: "Reports", phase: "P11", icon: FileText, color: "text-[#58b88a]" },
  { label: "Data Table", phase: "P11", icon: Table2, color: "text-[#c9b896]" },
  { label: "Timeline", phase: "P13", icon: Clock, color: "text-[#d97757]" },
] as const;

export function StudioPane({
  token = "",
  notebookId = null,
  sources = [],
  selectedSourceIds = [],
  onAskInThread,
  onCollapse,
}: StudioPaneProps) {
  const instructionId = useId();
  const [mindmapOpen, setMindmapOpen] = useState(true);
  const [artifacts, setArtifacts] = useState<StudioArtifact[]>([]);
  const [selectedArtifactId, setSelectedArtifactId] = useState<string | null>(null);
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
    const matching = sources.filter(
      (s) => s.status === "ready" && (selectedSet.size === 0 || selectedSet.has(s.id)),
    );
    return matching;
  }, [sources, selectedSourceIds]);

  const loadMindMaps = useCallback(
    async (nbId: string, signal?: AbortSignal) => {
      if (!token) {
        setArtifacts([]);
        return;
      }
      setLoadingArtifacts(true);
      try {
        const items = await fetchArtifacts(token, nbId, "mindmap", signal);
        setArtifacts(items);
        setSelectedArtifactId((prev) =>
          prev && items.some((a) => a.id === prev) ? prev : (items[0]?.id ?? null),
        );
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
      setSelectedArtifactId(null);
      return;
    }
    const controller = new AbortController();
    void loadMindMaps(notebookId, controller.signal);
    return () => controller.abort();
  }, [notebookId, token, loadMindMaps]);

  const activeArtifact =
    artifacts.find((a) => a.id === selectedArtifactId) ?? artifacts[0] ?? null;

  const handleGenerate = async () => {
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
      if (Number.isFinite(fromVal) && Number.isFinite(toVal) && fromVal >= 1 && toVal >= fromVal) {
        pageRanges.push({ source_id: src.id, from: fromVal, to: toVal });
      }
    }

    setGenerating(true);
    setErrorMsg(null);
    try {
      const created = await generateMindMap(token, notebookId, {
        source_ids: readySelectedSources.map((s) => s.id),
        page_ranges: pageRanges,
        instruction: instruction.trim() || undefined,
      });
      setArtifacts((prev) => [
        created,
        ...prev.filter((item) => item.id !== created.id),
      ]);
      setSelectedArtifactId(created.id);
      setMindmapOpen(true);
    } catch (err) {
      if (err instanceof ApiClientError) {
        const retryHint = err.retryAfter ? ` Retry in ~${err.retryAfter}s.` : "";
        setErrorMsg(`${err.message}${retryHint}`);
      } else {
        setErrorMsg(
          err instanceof Error ? err.message : "Failed to generate Mind Map.",
        );
      }
    } finally {
      setGenerating(false);
    }
  };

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
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-[#2f2e29] px-4">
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
        {/* Studio tool tiles */}
        <div className="grid shrink-0 grid-cols-2 gap-2">
          <button
            type="button"
            aria-pressed={mindmapOpen}
            onClick={() => setMindmapOpen(true)}
            className={
              mindmapOpen
                ? "flex flex-col items-start justify-between rounded-xl border border-[#d97757]/70 bg-[#282723] p-2.5 text-left transition-colors"
                : "flex flex-col items-start justify-between rounded-xl border border-[#383630] bg-[#282723] p-2.5 text-left transition-colors hover:border-[#4b4840]"
            }
          >
            <div className="flex w-full items-center justify-between">
              <GitFork className="h-4 w-4 text-[#d97757]" aria-hidden="true" />
              <span className="rounded bg-[#d97757]/15 px-1.5 py-0.5 font-mono text-[10px] text-[#d97757]">
                P8
              </span>
            </div>
            <span className="mt-2 text-xs font-medium text-[#ecebe6]">Mind Map</span>
          </button>

          {UPCOMING_TILES.map(({ label, phase, icon: Icon, color }) => (
            <button
              key={label}
              type="button"
              disabled
              title={`${label} activates in ${phase}`}
              className="flex flex-col items-start justify-between rounded-xl border border-[#383630] bg-[#282723] p-2.5 text-left transition-colors disabled:cursor-default disabled:opacity-75"
            >
              <div className="flex w-full items-center justify-between">
                <Icon className={`h-4 w-4 ${color}`} aria-hidden="true" />
                <span className="rounded bg-[#1b1a17] px-1.5 py-0.5 font-mono text-[10px] text-[#9c998f]">
                  {phase}
                </span>
              </div>
              <span className="mt-2 text-xs font-medium text-[#ecebe6]">{label}</span>
            </button>
          ))}
        </div>

        {/* Mind Map Generator Controls */}
        {mindmapOpen ? (
          <div className="flex min-h-0 flex-1 flex-col gap-2.5">
            <div className="shrink-0 space-y-2 rounded-xl border border-[#2f2e29] bg-[#141413] p-3">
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
                  Page / Slide / Sec Ranges ({readySelectedSources.length} src)
                </button>

                <button
                  type="button"
                  disabled={!notebookId || !token || generating}
                  onClick={() => void handleGenerate()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#d97757] px-3 py-1.5 text-xs font-medium text-[#141413] hover:bg-[#e3886a] disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {generating ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <GitFork className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {generating ? "Generating…" : "Generate Map"}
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
                className="flex shrink-0 items-start gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs text-amber-200"
              >
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" aria-hidden="true" />
                <span>{errorMsg}</span>
              </div>
            ) : null}

            {artifacts.length > 1 ? (
              <div className="flex shrink-0 flex-wrap gap-1">
                {artifacts.slice(0, 4).map((art, idx) => (
                  <button
                    key={art.id}
                    type="button"
                    onClick={() => setSelectedArtifactId(art.id)}
                    className={
                      art.id === activeArtifact?.id
                        ? "rounded-md border border-[#d97757]/60 bg-[#d97757]/15 px-2 py-0.5 font-mono text-[10px] text-[#d97757]"
                        : "rounded-md border border-[#2f2e29] bg-[#141413] px-2 py-0.5 font-mono text-[10px] text-[#9c998f] hover:text-[#ecebe6]"
                    }
                  >
                    Map {artifacts.length - idx}
                  </button>
                ))}
              </div>
            ) : null}

            {loadingArtifacts && !activeArtifact ? (
              <div className="flex flex-1 items-center justify-center gap-2 rounded-xl border border-[#2f2e29] bg-[#141413]/50 p-5 text-xs text-[#9c998f]">
                <Loader2 className="h-4 w-4 animate-spin text-[#d97757]" aria-hidden="true" />
                Loading saved maps…
              </div>
            ) : activeArtifact ? (
              <MindMapCanvas
                artifact={activeArtifact}
                onSelectCitation={setActiveCitation}
                onAskAboutNode={handleAskNode}
              />
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[#2f2e29] bg-[#141413]/50 p-5 text-center">
                <p className="text-xs font-medium text-[#d97757]">
                  Studio output will be saved here
                </p>
                <p className="mt-1.5 text-[11px] leading-relaxed text-[#9c998f]">
                  Generate an interactive Mind Map from checked sources (or wait for Reports,
                  Data Tables, and Timelines in upcoming phases).
                </p>
              </div>
            )}
          </div>
        ) : null}
      </div>

      <CitationDrawer
        citation={activeCitation}
        onClose={() => setActiveCitation(null)}
      />
    </section>
  );
}
