import { ArrowUp, Cpu, SlidersHorizontal, Terminal } from "lucide-react";

const LIVE_TOGGLES = ["Web", "HN", "StackEx", "arXiv", "Reddit"] as const;

interface ThreadPaneProps {
  selectedSourceCount: number;
}

export function ThreadPane({ selectedSourceCount }: ThreadPaneProps) {
  return (
    <section
      aria-labelledby="thread-heading"
      className="flex h-full flex-col rounded-2xl border border-[#2f2e29] bg-[#1f1e1b] overflow-hidden"
    >
      {/* Header */}
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-[#2f2e29] px-4">
        <h2
          id="thread-heading"
          className="text-sm font-semibold tracking-tight text-[#ecebe6]"
        >
          Chat
        </h2>

        <div className="flex items-center gap-1 rounded-lg border border-[#383630] bg-[#141413] p-0.5 text-[11px]">
          <span className="rounded-md bg-[#282723] px-2.5 py-1 font-medium text-[#ecebe6]">
            Research
          </span>
          <span className="px-2.5 py-1 text-[#9c998f]">Optimised</span>
        </div>
      </div>

      {/* Center reading canvas */}
      <div className="scroller flex flex-1 flex-col justify-center overflow-y-auto px-6 py-6">
        <div className="mx-auto w-full max-w-xl space-y-4">
          <div className="rounded-xl border border-[#2f2e29] bg-[#141413] p-4">
            <div className="mb-2 flex items-center justify-between font-mono text-[11px] text-[#9c998f]">
              <span className="flex items-center gap-1.5 text-[#ecebe6]">
                <Terminal className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
                execution trace preview
              </span>
              <span className="flex items-center gap-1">
                <Cpu className="h-3 w-3 text-[#9c998f]" aria-hidden="true" />
                Phase 6 SSE
              </span>
            </div>
            <p className="font-mono text-xs leading-relaxed text-[#9c998f]">
              ✓ plan 0.3s → ✓ web &amp; atlas 1.1s → ✓ RRF + cross-encoder rerank 0.2s
            </p>
          </div>

          <div className="rounded-xl border border-[#2f2e29] bg-[#141413]/60 p-4">
            <p className="text-sm font-medium text-[#ecebe6]">
              Source-grounded answers with verifiable citations
            </p>
            <p className="mt-1.5 text-xs leading-relaxed text-[#9c998f]">
              Every claim binds to exact retrieved snippets (
              <code className="rounded bg-[#282723] px-1 py-0.5 text-[#ecebe6]">
                [S1 · PDF p.4]
              </code>
              ,{" "}
              <code className="rounded bg-[#282723] px-1 py-0.5 text-[#ecebe6]">
                [S2 · HN]
              </code>
              ). Click any citation chip to inspect the verbatim source passage in a
              slide-over drawer.
            </p>
            <div className="mt-3 flex flex-wrap gap-1.5 font-mono text-[11px]">
              <span className="rounded-md border border-[#383630] bg-[#282723] px-2 py-0.5 text-[#d97757]">
                S1 · PDF p.4
              </span>
              <span className="rounded-md border border-[#383630] bg-[#282723] px-2 py-0.5 text-[#58b88a]">
                S2 · arXiv
              </span>
              <span className="rounded-md border border-[#383630] bg-[#282723] px-2 py-0.5 text-[#66a3d2]">
                S3 · HN
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* Bottom floating composer */}
      <div className="shrink-0 px-4 pb-4 pt-1">
        <div className="mx-auto max-w-2xl rounded-2xl border border-[#383630] bg-[#141413] p-3 shadow-lg">
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center gap-1 text-[11px] text-[#9c998f]">
              <SlidersHorizontal className="h-3 w-3" aria-hidden="true" />
              Live:
            </span>
            {LIVE_TOGGLES.map((item) => (
              <span
                key={item}
                className="rounded-full border border-[#2f2e29] bg-[#1f1e1b] px-2 py-0.5 text-[11px] text-[#9c998f]"
              >
                {item}
              </span>
            ))}
          </div>

          <div className="flex items-center gap-2">
            <input
              type="text"
              disabled
              aria-label="Ask a question or create something"
              placeholder="Ask a question or create something… (unlocks in Phase 6)"
              className="min-w-0 flex-1 bg-transparent text-sm text-[#ecebe6] placeholder:text-[#7c796f] focus:outline-none disabled:cursor-not-allowed"
            />
            <span className="shrink-0 font-mono text-[11px] text-[#9c998f]">
              {selectedSourceCount} {selectedSourceCount === 1 ? "source" : "sources"}
            </span>
            <button
              type="button"
              disabled
              aria-label="Send prompt"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#d97757] text-[#141413] opacity-60"
            >
              <ArrowUp className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}
