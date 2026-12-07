import {
  ArrowRight,
  FilePlus2,
  Globe,
  PanelLeftClose,
  Plus,
  Search,
  Sparkles,
} from "lucide-react";

interface SourcesPaneProps {
  onCollapse?: () => void;
}

export function SourcesPane({ onCollapse }: SourcesPaneProps) {
  return (
    <section
      aria-labelledby="sources-heading"
      className="flex h-full flex-col rounded-2xl border border-[#2f2e29] bg-[#1f1e1b] overflow-hidden"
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
            disabled
            title="Upload & URL ingestion unlocks in Phases 3–4"
            className="inline-flex items-center justify-center gap-1.5 rounded-full border border-[#383630] bg-[#282723] px-3 py-2 text-xs font-medium text-[#ecebe6] opacity-85"
          >
            <Plus className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
            Add sources
          </button>
          <button
            type="button"
            disabled
            title="Notes unlock in Phase 3 / Phase 11"
            className="inline-flex items-center justify-center gap-1.5 rounded-full border border-[#383630] bg-[#282723] px-3 py-2 text-xs font-medium text-[#ecebe6] opacity-85"
          >
            <FilePlus2 className="h-3.5 w-3.5 text-[#9c998f]" aria-hidden="true" />
            Create note
          </button>
        </div>

        {/* Web discovery search box preview */}
        <div className="rounded-xl border border-[#383630] bg-[#141413] p-2.5">
          <div className="flex items-center gap-2 text-xs text-[#9c998f]">
            <Search className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <input
              type="text"
              disabled
              aria-label="Search the web for new sources"
              placeholder="Search the web for new sources"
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
        <div className="flex items-center justify-between border-b border-[#2f2e29] px-1 py-1.5 text-xs text-[#9c998f]">
          <span>Select all sources</span>
          <input
            type="checkbox"
            disabled
            aria-label="Select all sources"
            className="h-3.5 w-3.5 rounded border-[#383630] bg-[#141413]"
          />
        </div>

        {/* Empty sources state */}
        <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[#2f2e29] bg-[#141413]/50 p-5 text-center">
          <p className="text-xs font-medium text-[#ecebe6]">Saved sources appear here</p>
          <p className="mt-1.5 text-[11px] leading-relaxed text-[#9c998f]">
            Supports up to 1 GB per upload session: PDF (with OCR in P9), DOCX, PPTX,
            EPUB, Git repos, URLs, Audio, and YouTube captions.
          </p>
        </div>
      </div>
    </section>
  );
}
