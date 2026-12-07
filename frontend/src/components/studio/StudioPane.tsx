import {
  AudioLines,
  BookOpenCheck,
  Clock,
  FileText,
  HelpCircle,
  Network,
  PanelRightClose,
  Presentation,
  Table2,
} from "lucide-react";

interface StudioPaneProps {
  onCollapse?: () => void;
}

const STUDIO_TILES = [
  { label: "Mind Map", phase: "P8", icon: Network, color: "text-[#d97757]" },
  { label: "Reports", phase: "P11", icon: FileText, color: "text-[#58b88a]" },
  { label: "Flashcards", phase: "P11", icon: BookOpenCheck, color: "text-[#e2a84c]" },
  { label: "Quiz", phase: "P11", icon: HelpCircle, color: "text-[#66a3d2]" },
  { label: "Data Table", phase: "P11", icon: Table2, color: "text-[#c9b896]" },
  { label: "Timeline", phase: "P13", icon: Clock, color: "text-[#d96b6b]" },
  { label: "Audio Overview", phase: "P13", icon: AudioLines, color: "text-[#4eb5a6]" },
  { label: "Slide Deck", phase: "P13", icon: Presentation, color: "text-[#d8b44c]" },
] as const;

export function StudioPane({ onCollapse }: StudioPaneProps) {
  return (
    <section
      aria-labelledby="studio-heading"
      className="flex h-full flex-col rounded-2xl border border-[#2f2e29] bg-[#1f1e1b] overflow-hidden"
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

      <div className="scroller flex flex-1 flex-col gap-3 overflow-y-auto p-3.5">
        {/* 2-column Studio tool tiles */}
        <div className="grid grid-cols-2 gap-2">
          {STUDIO_TILES.map(({ label, phase, icon: Icon, color }) => (
            <button
              key={label}
              type="button"
              disabled
              title={`${label} activates in ${phase}`}
              className="flex flex-col items-start justify-between rounded-xl border border-[#383630] bg-[#282723] p-2.5 text-left transition-colors hover:border-[#4b4840] disabled:cursor-default disabled:opacity-85"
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

        {/* Saved Studio artifacts empty area */}
        <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[#2f2e29] bg-[#141413]/50 p-5 text-center">
          <p className="text-xs font-medium text-[#d97757]">
            Studio output will be saved here
          </p>
          <p className="mt-1.5 text-[11px] leading-relaxed text-[#9c998f]">
            After adding sources, generate Mind Maps, Study Guides, Flashcards,
            Quizzes, and Data Tables cached per notebook.
          </p>
        </div>
      </div>
    </section>
  );
}
