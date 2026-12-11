import { useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  BookCopy,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  FileCode2,
  Printer,
  RotateCcw,
  Shuffle,
  XCircle,
} from "lucide-react";
import {
  exportCitationsBibtex,
  exportMarkdown,
  exportTableCsv,
} from "@/lib/exports";
import type {
  Citation,
  FlashcardsArtifactData,
  QuizArtifactData,
  ReportArtifactData,
  StudioArtifact,
  TableArtifactData,
} from "@/lib/types";
import { MarkdownRenderer } from "@/components/thread/MarkdownRenderer";
import { formatLocatorLabel } from "@/components/thread/CitationDrawer";

function CitationChip({
  sid,
  citationMap,
  onSelectCitation,
}: {
  sid: string;
  citationMap: Map<string, Citation>;
  onSelectCitation: (citation: Citation) => void;
}) {
  const cit = citationMap.get(sid);
  if (!cit) return null;
  return (
    <button
      type="button"
      onClick={() => onSelectCitation(cit)}
      title={`${cit.title} · ${formatLocatorLabel(cit.locator)}`}
      className="inline-flex items-center gap-1 rounded border border-[#383630] bg-[#1f1e1b] px-1.5 py-0.5 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
    >
      <span className="text-[#d97757]">{cit.sid}</span>
      <span>· {formatLocatorLabel(cit.locator)}</span>
    </button>
  );
}

export function ReportViewer({
  artifact,
  onSelectCitation,
}: {
  artifact: StudioArtifact<ReportArtifactData>;
  onSelectCitation: (citation: Citation) => void;
}) {
  const title = artifact.data.title || "Research Report";
  const markdown = artifact.data.markdown || "";

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#2f2e29] bg-[#141413] px-3 py-2">
        <h3 className="truncate text-xs font-semibold text-[#ecebe6]">{title}</h3>
        <div className="flex flex-wrap items-center gap-1">
          <button
            type="button"
            onClick={() => exportMarkdown(`report-${artifact.id.slice(0, 8)}.md`, `# ${title}\n\n${markdown}`)}
            className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] px-2 py-1 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
          >
            <FileCode2 className="h-3 w-3" aria-hidden="true" />
            .md
          </button>
          {artifact.citations.length > 0 ? (
            <button
              type="button"
              onClick={() => exportCitationsBibtex(`refs-${artifact.id.slice(0, 8)}.bib`, artifact.citations)}
              className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] px-2 py-1 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
            >
              <BookCopy className="h-3 w-3" aria-hidden="true" />
              BibTeX
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => window.print()}
            className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] px-2 py-1 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
          >
            <Printer className="h-3 w-3" aria-hidden="true" />
            Print PDF
          </button>
        </div>
      </div>

      <article className="scroller flex-1 overflow-y-auto rounded-xl border border-[#2f2e29] bg-[#141413] p-4">
        <MarkdownRenderer
          content={markdown}
          citations={artifact.citations}
          onSelectCitation={onSelectCitation}
        />
      </article>
    </div>
  );
}

export function FlashcardsViewer({
  artifact,
  onSelectCitation,
}: {
  artifact: StudioArtifact<FlashcardsArtifactData>;
  onSelectCitation: (citation: Citation) => void;
}) {
  const sourceCards = artifact.data.cards ?? [];
  const [deck, setDeck] = useState(sourceCards);
  const [index, setIndex] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [statusMap, setStatusMap] = useState<Record<number, "again" | "got_it">>({});

  useEffect(() => {
    setDeck(artifact.data.cards ?? []);
    setIndex(0);
    setFlipped(false);
    setStatusMap({});
  }, [artifact.id, artifact.data.cards]);

  const citationMap = useMemo(() => {
    const m = new Map<string, Citation>();
    for (const c of artifact.citations) m.set(c.sid, c);
    return m;
  }, [artifact.citations]);

  const current = deck[index];
  const gotItCount = Object.values(statusMap).filter((v) => v === "got_it").length;
  const againCount = Object.values(statusMap).filter((v) => v === "again").length;

  const handleShuffle = () => {
    const copy = [...deck];
    for (let i = copy.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [copy[i], copy[j]] = [copy[j], copy[i]];
    }
    setDeck(copy);
    setIndex(0);
    setFlipped(false);
    setStatusMap({});
  };

  if (!current) return null;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex items-center justify-between rounded-xl border border-[#2f2e29] bg-[#141413] px-3 py-2 font-mono text-[11px]">
        <span className="text-[#c8c5bc]">
          Card {index + 1}/{deck.length} ·{" "}
          <span className="text-emerald-400">{gotItCount} got it</span> ·{" "}
          <span className="text-amber-300">{againCount} again</span>
        </span>
        <button
          type="button"
          onClick={handleShuffle}
          className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] px-2 py-1 text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
        >
          <Shuffle className="h-3 w-3" aria-hidden="true" />
          Shuffle
        </button>
      </div>

      <button
        type="button"
        onClick={() => setFlipped((f) => !f)}
        aria-label={flipped ? "Show flashcard front" : "Reveal flashcard answer"}
        className="flex min-h-[190px] flex-1 flex-col items-center justify-center rounded-2xl border border-[#383630] bg-[#141413] p-5 text-center transition-colors hover:border-[#d97757]/60"
      >
        <span className="mb-2 font-mono text-[10px] uppercase tracking-wider text-[#d97757]">
          {flipped ? "Answer" : "Prompt (click to flip)"}
        </span>
        <p className="text-sm leading-relaxed text-[#ecebe6]">
          {flipped ? current.back : current.front}
        </p>
      </button>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={index === 0}
            onClick={() => {
              setIndex((i) => Math.max(0, i - 1));
              setFlipped(false);
            }}
            aria-label="Previous flashcard"
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[#383630] bg-[#141413] text-[#c8c5bc] disabled:opacity-40"
          >
            <ChevronLeft className="h-4 w-4" aria-hidden="true" />
          </button>
          <button
            type="button"
            disabled={index >= deck.length - 1}
            onClick={() => {
              setIndex((i) => Math.min(deck.length - 1, i + 1));
              setFlipped(false);
            }}
            aria-label="Next flashcard"
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[#383630] bg-[#141413] text-[#c8c5bc] disabled:opacity-40"
          >
            <ChevronRight className="h-4 w-4" aria-hidden="true" />
          </button>
          {current.citation ? (
            <CitationChip
              sid={current.citation}
              citationMap={citationMap}
              onSelectCitation={onSelectCitation}
            />
          ) : null}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => {
              setStatusMap((prev) => ({ ...prev, [index]: "again" }));
              if (index < deck.length - 1) {
                setIndex((i) => i + 1);
                setFlipped(false);
              }
            }}
            className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-xs font-medium text-amber-200 hover:bg-amber-500/20"
          >
            <RotateCcw className="h-3 w-3" aria-hidden="true" />
            Again
          </button>
          <button
            type="button"
            onClick={() => {
              setStatusMap((prev) => ({ ...prev, [index]: "got_it" }));
              if (index < deck.length - 1) {
                setIndex((i) => i + 1);
                setFlipped(false);
              }
            }}
            className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-xs font-medium text-emerald-200 hover:bg-emerald-500/25"
          >
            <Check className="h-3 w-3" aria-hidden="true" />
            Got it
          </button>
        </div>
      </div>
    </div>
  );
}

export function QuizViewer({
  artifact,
  onSelectCitation,
}: {
  artifact: StudioArtifact<QuizArtifactData>;
  onSelectCitation: (citation: Citation) => void;
}) {
  const questions = artifact.data.questions ?? [];
  const [answers, setAnswers] = useState<Record<number, number>>({});

  useEffect(() => {
    setAnswers({});
  }, [artifact.id]);

  const citationMap = useMemo(() => {
    const m = new Map<string, Citation>();
    for (const c of artifact.citations) m.set(c.sid, c);
    return m;
  }, [artifact.citations]);

  const answeredCount = Object.keys(answers).length;
  const correctCount = questions.reduce(
    (acc, q, idx) => (answers[idx] === q.answer_index ? acc + 1 : acc),
    0,
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      <div className="flex items-center justify-between rounded-xl border border-[#2f2e29] bg-[#141413] px-3 py-2 font-mono text-[11px]">
        <span className="text-[#ecebe6]">
          Score: {correctCount}/{questions.length}{" "}
          <span className="text-[#9c998f]">({answeredCount} answered)</span>
        </span>
        {answeredCount > 0 ? (
          <button
            type="button"
            onClick={() => setAnswers({})}
            className="rounded border border-[#2f2e29] px-2 py-0.5 text-[10px] text-[#9c998f] hover:text-[#ecebe6]"
          >
            Reset
          </button>
        ) : null}
      </div>

      <div className="scroller flex-1 space-y-3 overflow-y-auto pr-1">
        {questions.map((q, qIdx) => {
          const picked = answers[qIdx];
          const hasPicked = picked !== undefined;
          return (
            <div
              key={qIdx}
              className="rounded-xl border border-[#2f2e29] bg-[#141413] p-3 text-xs"
            >
              <p className="font-medium text-[#ecebe6]">
                {qIdx + 1}. {q.question}
              </p>
              <div className="mt-2 space-y-1.5">
                {q.options.map((opt, optIdx) => {
                  const isCorrectOpt = optIdx === q.answer_index;
                  const isPicked = picked === optIdx;
                  let cls =
                    "flex w-full items-center justify-between rounded-lg border px-2.5 py-1.5 text-left transition-colors ";
                  if (!hasPicked) {
                    cls += "border-[#2f2e29] bg-[#1b1a17] text-[#c8c5bc] hover:border-[#d97757]/60";
                  } else if (isCorrectOpt) {
                    cls += "border-emerald-500/50 bg-emerald-500/15 text-emerald-200";
                  } else if (isPicked) {
                    cls += "border-rose-500/50 bg-rose-500/15 text-rose-200";
                  } else {
                    cls += "border-[#2f2e29] bg-[#1b1a17]/50 text-[#7c796f]";
                  }
                  return (
                    <button
                      key={optIdx}
                      type="button"
                      disabled={hasPicked}
                      onClick={() => setAnswers((prev) => ({ ...prev, [qIdx]: optIdx }))}
                      className={cls}
                    >
                      <span>{opt}</span>
                      {hasPicked && isCorrectOpt ? (
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" aria-hidden="true" />
                      ) : hasPicked && isPicked ? (
                        <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-400" aria-hidden="true" />
                      ) : null}
                    </button>
                  );
                })}
              </div>

              {hasPicked ? (
                <div className="mt-2.5 border-t border-[#2f2e29] pt-2 text-[11px] leading-relaxed text-[#c8c5bc]">
                  <p>{q.explanation}</p>
                  {q.citation ? (
                    <div className="mt-1.5">
                      <CitationChip
                        sid={q.citation}
                        citationMap={citationMap}
                        onSelectCitation={onSelectCitation}
                      />
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function parseNumericCell(raw: string): number | null {
  const cleaned = raw.replace(/[$,%\s,]/g, "").trim();
  if (!cleaned) return null;
  const num = Number(cleaned);
  return Number.isFinite(num) ? num : null;
}

export function DataTableViewer({
  artifact,
  onSelectCitation,
}: {
  artifact: StudioArtifact<TableArtifactData>;
  onSelectCitation: (citation: Citation) => void;
}) {
  const columns = artifact.data.columns ?? [];
  const rows = artifact.data.rows ?? [];

  const citationMap = useMemo(() => {
    const m = new Map<string, Citation>();
    for (const c of artifact.citations) m.set(c.sid, c);
    return m;
  }, [artifact.citations]);

  // Detect first column with numeric values for automatic Recharts visualization
  const chartModel = useMemo(() => {
    if (columns.length < 2 || rows.length === 0) return null;
    for (let colIdx = 1; colIdx < columns.length; colIdx++) {
      const nums = rows.map((r) => parseNumericCell(r.cells[colIdx] ?? ""));
      const validCount = nums.filter((n) => n !== null).length;
      if (validCount >= Math.max(1, Math.ceil(rows.length / 2))) {
        const data = rows.map((r, rIdx) => ({
          name: (r.cells[0] ?? `Row ${rIdx + 1}`).slice(0, 18),
          value: nums[rIdx] ?? 0,
        }));
        return { metricName: columns[colIdx], data };
      }
    }
    return null;
  }, [columns, rows]);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      <div className="flex items-center justify-between rounded-xl border border-[#2f2e29] bg-[#141413] px-3 py-2">
        <span className="font-mono text-[11px] text-[#9c998f]">
          {rows.length} rows × {columns.length} cols
        </span>
        <button
          type="button"
          onClick={() => exportTableCsv(`table-${artifact.id.slice(0, 8)}.csv`, columns, rows)}
          className="inline-flex items-center gap-1 rounded-md border border-[#2f2e29] px-2 py-1 font-mono text-[10px] text-[#c8c5bc] hover:border-[#d97757]/60 hover:text-[#ecebe6]"
        >
          <Download className="h-3 w-3" aria-hidden="true" />
          CSV
        </button>
      </div>

      {chartModel ? (
        <div className="h-44 shrink-0 rounded-xl border border-[#2f2e29] bg-[#141413] p-2.5">
          <p className="mb-1 font-mono text-[10px] text-[#9c998f]">
            {chartModel.metricName}
          </p>
          <ResponsiveContainer width="100%" height="88%">
            <BarChart data={chartModel.data}>
              <CartesianGrid stroke="#2f2e29" strokeDasharray="3 3" />
              <XAxis dataKey="name" tick={{ fill: "#9c998f", fontSize: 10 }} />
              <YAxis tick={{ fill: "#9c998f", fontSize: 10 }} width={40} />
              <Tooltip
                contentStyle={{
                  backgroundColor: "#1b1a17",
                  borderColor: "#383630",
                  fontSize: "11px",
                  color: "#ecebe6",
                }}
              />
              <Bar dataKey="value" fill="#d97757" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      ) : null}

      <div className="scroller flex-1 overflow-auto rounded-xl border border-[#2f2e29] bg-[#141413]">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr>
              {columns.map((col, idx) => (
                <th
                  key={idx}
                  scope="col"
                  className="sticky top-0 border-b border-[#2f2e29] bg-[#1b1a17] px-3 py-2 font-medium text-[#ecebe6]"
                >
                  {col}
                </th>
              ))}
              <th
                scope="col"
                className="sticky top-0 border-b border-[#2f2e29] bg-[#1b1a17] px-3 py-2 font-medium text-[#9c998f]"
              >
                Sources
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, rIdx) => (
              <tr key={rIdx} className="border-b border-[#2f2e29]/60">
                {columns.map((_, cIdx) => (
                  <td key={cIdx} className="px-3 py-2 text-[#c8c5bc]">
                    {row.cells[cIdx] ?? ""}
                  </td>
                ))}
                <td className="px-3 py-2">
                  <div className="flex flex-wrap gap-1">
                    {row.citations.map((sid) => (
                      <CitationChip
                        key={sid}
                        sid={sid}
                        citationMap={citationMap}
                        onSelectCitation={onSelectCitation}
                      />
                    ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
