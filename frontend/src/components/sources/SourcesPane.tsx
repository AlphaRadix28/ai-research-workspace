import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  AudioLines,
  BookOpen,
  ExternalLink,
  FilePlus2,
  FileText,
  FolderGit2,
  Globe,
  Loader2,
  PanelLeftClose,
  PlayCircle,
  Plus,
  RotateCw,
  Search,
  Sparkles,
  StickyNote,
  Trash2,
} from "lucide-react";
import type { SourceItem } from "@/lib/types";

interface SourcesPaneProps {
  notebookSelected: boolean;
  sources: SourceItem[];
  loading: boolean;
  error: string | null;
  selectedSourceIds: string[];
  onToggleSource: (sourceId: string) => void;
  onToggleAll: (checked: boolean) => void;
  onOpenAddSources: () => void;
  onOpenCreateNote: () => void;
  onDeleteSource: (sourceId: string) => Promise<void>;
  onRetrySource: (sourceId: string) => Promise<void>;
  onCollapse?: () => void;
}

function sourceIcon(type: string) {
  switch (type) {
    case "url":
      return Globe;
    case "note":
    case "text":
      return StickyNote;
    case "repo":
      return FolderGit2;
    case "audio":
      return AudioLines;
    case "youtube":
      return PlayCircle;
    case "epub":
      return BookOpen;
    default:
      return FileText;
  }
}

function safeExternalUrl(url?: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:"
      ? parsed.toString()
      : null;
  } catch {
    return null;
  }
}

export function SourcesPane({
  notebookSelected,
  sources,
  loading,
  error,
  selectedSourceIds,
  onToggleSource,
  onToggleAll,
  onOpenAddSources,
  onOpenCreateNote,
  onDeleteSource,
  onRetrySource,
  onCollapse,
}: SourcesPaneProps) {
  const selectAllRef = useRef<HTMLInputElement>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const selectedSet = new Set(selectedSourceIds);
  const allSelected = sources.length > 0 && selectedSet.size === sources.length;
  const someSelected = selectedSet.size > 0 && selectedSet.size < sources.length;

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = someSelected;
    }
  }, [someSelected]);

  const handleAction = async (id: string, fn: (sid: string) => Promise<void>) => {
    if (busyId) return;
    setBusyId(id);
    try {
      await fn(id);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section
      aria-labelledby="sources-heading"
      className="flex h-full flex-col overflow-hidden rounded-2xl border border-[#2f2e29] bg-[#1f1e1b]"
    >
      {/* Header */}
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-[#2f2e29] px-4">
        <h2
          id="sources-heading"
          className="text-sm font-semibold tracking-tight text-[#ecebe6]"
        >
          Sources
        </h2>
        {onCollapse ? (
          <button
            type="button"
            onClick={onCollapse}
            aria-label="Collapse Sources panel"
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#9c998f] transition-colors hover:bg-[#282723] hover:text-[#ecebe6]"
          >
            <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
          </button>
        ) : null}
      </div>

      <div className="scroller flex flex-1 flex-col gap-3 overflow-y-auto p-3.5">
        {/* Add sources + Create note pills */}
        <div className="grid grid-cols-2 gap-2">
          <button
            type="button"
            disabled={!notebookSelected}
            onClick={onOpenAddSources}
            className="inline-flex items-center justify-center gap-1.5 rounded-full border border-[#383630] bg-[#282723] px-3 py-2 text-xs font-medium text-[#ecebe6] transition-colors hover:border-[#d97757]/60 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
            Add sources
          </button>
          <button
            type="button"
            disabled={!notebookSelected}
            onClick={onOpenCreateNote}
            className="inline-flex items-center justify-center gap-1.5 rounded-full border border-[#383630] bg-[#282723] px-3 py-2 text-xs font-medium text-[#ecebe6] transition-colors hover:border-[#d97757]/60 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <FilePlus2 className="h-3.5 w-3.5 text-[#9c998f]" aria-hidden="true" />
            Create note
          </button>
        </div>

        {/* Web discovery search box preview (Phase 7) */}
        <div className="rounded-xl border border-[#383630] bg-[#141413] p-2.5">
          <div className="flex items-center gap-2 text-xs text-[#9c998f]">
            <Search className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <input
              type="text"
              disabled
              aria-label="Search the web for new sources"
              placeholder="Search the web for new sources (P7)"
              className="w-full bg-transparent text-xs text-[#ecebe6] placeholder:text-[#7c796f] focus:outline-none disabled:cursor-not-allowed"
            />
          </div>
          <div className="mt-2.5 flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <span className="inline-flex items-center gap-1 rounded-full border border-[#383630] bg-[#282723] px-2 py-0.5 text-[11px] text-[#ecebe6]">
                <Globe className="h-3 w-3 text-[#66a3d2]" aria-hidden="true" />
                Web
              </span>
              <span className="inline-flex items-center gap-1 rounded-full border border-[#383630] bg-[#282723] px-2 py-0.5 text-[11px] text-[#9c998f]">
                <Sparkles className="h-3 w-3 text-[#d97757]" aria-hidden="true" />
                Research
              </span>
            </div>
            <button
              type="button"
              disabled
              aria-label="Run source discovery"
              className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-[#282723] text-[#9c998f] opacity-60"
            >
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>

        {/* Select all header */}
        <label className="flex cursor-pointer items-center justify-between border-b border-[#2f2e29] px-1 py-1.5 text-xs text-[#9c998f]">
          <span>Select all sources ({sources.length})</span>
          <input
            ref={selectAllRef}
            type="checkbox"
            disabled={sources.length === 0}
            checked={allSelected}
            onChange={(e) => onToggleAll(e.target.checked)}
            aria-label="Select all sources"
            className="h-3.5 w-3.5 rounded border-[#383630] bg-[#141413]"
          />
        </label>

        {error ? (
          <div className="rounded-xl border border-rose-500/30 bg-[#141413] p-3 text-xs text-rose-300">
            {error}
          </div>
        ) : null}

        {loading ? (
          <div className="flex items-center gap-2 p-3 text-xs text-[#9c998f]">
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            Loading sources…
          </div>
        ) : !notebookSelected ? (
          <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[#2f2e29] bg-[#141413]/50 p-5 text-center">
            <p className="text-xs font-medium text-[#ecebe6]">Select or create a notebook</p>
            <p className="mt-1.5 text-[11px] text-[#9c998f]">
              Choose a notebook from the left sidebar to manage its sources.
            </p>
          </div>
        ) : sources.length === 0 ? (
          <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[#2f2e29] bg-[#141413]/50 p-5 text-center">
            <p className="text-xs font-medium text-[#ecebe6]">Saved sources appear here</p>
            <p className="mt-1.5 text-[11px] leading-relaxed text-[#9c998f]">
              Click <span className="text-[#ecebe6]">Add sources</span> to upload up to
              1 GB/session via R2 or attach URLs and notes.
            </p>
          </div>
        ) : (
          <ul className="space-y-2">
            {sources.map((src) => {
              const Icon = sourceIcon(src.type);
              const safeUrl = safeExternalUrl(src.url);
              const inFlight =
                src.status === "queued" ||
                src.status === "processing" ||
                src.status === "indexing";
              const checked = selectedSet.has(src.id);
              const busy = busyId === src.id;

              return (
                <li
                  key={src.id}
                  className="rounded-xl border border-[#2f2e29] bg-[#141413]/80 p-2.5 text-xs transition-colors hover:border-[#3c3a34]"
                >
                  <div className="flex items-start gap-2">
                    <Icon
                      className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#d97757]"
                      aria-hidden="true"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate font-medium text-[#ecebe6]">
                          {src.title}
                        </span>
                        {safeUrl ? (
                          <a
                            href={safeUrl}
                            target="_blank"
                            rel="noreferrer"
                            aria-label={`Open ${src.title}`}
                            className="shrink-0 text-[#9c998f] hover:text-[#d97757]"
                          >
                            <ExternalLink className="h-3 w-3" aria-hidden="true" />
                          </a>
                        ) : null}
                      </div>

                      <div className="mt-1 flex flex-wrap items-center gap-1.5 font-mono text-[10px]">
                        <span className="rounded bg-[#282723] px-1.5 py-0.5 text-[#9c998f]">
                          {src.type}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 ${
                            src.status === "ready"
                              ? "bg-emerald-500/15 text-emerald-300"
                              : src.status === "error"
                                ? "bg-rose-500/15 text-rose-300"
                                : "bg-amber-500/15 text-amber-200"
                          }`}
                        >
                          {inFlight ? (
                            <Loader2
                              className="h-2.5 w-2.5 animate-spin"
                              aria-hidden="true"
                            />
                          ) : null}
                          {src.status === "processing" && src.total_pages > 0
                            ? `processing ${src.processed_pages}/${src.total_pages}`
                            : src.status}
                        </span>
                      </div>

                      {src.summary ? (
                        <p className="mt-1.5 line-clamp-2 text-[11px] leading-relaxed text-[#9c998f]">
                          {src.summary}
                        </p>
                      ) : null}

                      {src.error ? (
                        <p className="mt-1.5 flex items-start gap-1 text-[11px] text-rose-300">
                          <AlertTriangle
                            className="mt-0.5 h-3 w-3 shrink-0"
                            aria-hidden="true"
                          />
                          <span>{src.error}</span>
                        </p>
                      ) : null}

                      {src.index_warning ? (
                        <p className="mt-1 text-[11px] text-amber-300">
                          {src.index_warning}
                        </p>
                      ) : null}
                    </div>

                    <div className="flex shrink-0 items-center gap-1">
                      {src.status === "error" ? (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleAction(src.id, onRetrySource)}
                          aria-label={`Retry ${src.title}`}
                          className="inline-flex h-6 w-6 items-center justify-center rounded text-[#d97757] hover:bg-[#282723]"
                        >
                          <RotateCw
                            className={`h-3 w-3 ${busy ? "animate-spin" : ""}`}
                            aria-hidden="true"
                          />
                        </button>
                      ) : null}
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleAction(src.id, onDeleteSource)}
                        aria-label={`Delete ${src.title}`}
                        className="inline-flex h-6 w-6 items-center justify-center rounded text-[#706d64] hover:bg-[#282723] hover:text-rose-300"
                      >
                        <Trash2 className="h-3 w-3" aria-hidden="true" />
                      </button>
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => onToggleSource(src.id)}
                        aria-label={`Include ${src.title} in chat`}
                        className="ml-0.5 h-3.5 w-3.5 rounded border-[#383630] bg-[#141413]"
                      />
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}
