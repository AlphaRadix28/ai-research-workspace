import { useEffect, useMemo, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  GitCompareArrows,
  Pause,
  Play,
  Presentation,
  Square,
  Volume2,
} from "lucide-react";
import { exportSlidesPptx } from "@/lib/exports";
import type {
  AudioArtifactData,
  Citation,
  DisagreementArtifactData,
  SlidesArtifactData,
  StudioArtifact,
  TimelineArtifactData,
} from "@/lib/types";
import { formatLocatorLabel } from "@/components/thread/CitationDrawer";

function CitationBadge({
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

export function DisagreementViewer({
  artifact,
  onSelectCitation,
}: {
  artifact: StudioArtifact<DisagreementArtifactData>;
  onSelectCitation: (citation: Citation) => void;
}) {
  const items = artifact.data.items ?? [];
  const citationMap = useMemo(
    () => new Map(artifact.citations.map((c) => [c.sid, c])),
    [artifact.citations],
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5 overflow-y-auto pr-1">
      <div className="flex items-center gap-2 rounded-xl border border-[#2f2e29] bg-[#141413] px-3 py-2 text-xs font-semibold text-[#ecebe6]">
        <GitCompareArrows className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
        <span>Disagreement &amp; Contrast Comparison ({items.length})</span>
      </div>

      {items.map((item, idx) => (
        <div
          key={`${item.claim}-${idx}`}
          className="rounded-xl border border-[#2f2e29] bg-[#141413] p-3"
        >
          <p className="text-xs font-medium text-[#ecebe6]">{item.claim}</p>
          <div className="mt-2.5 grid gap-2 sm:grid-cols-2">
            <div className="rounded-lg border border-[#2f2e29] bg-[#1b1a17] p-2.5">
              <p className="mb-1 font-mono text-[10px] uppercase tracking-wider text-[#d97757]">
                Position A
              </p>
              <p className="text-[11px] leading-relaxed text-[#c8c5bc]">{item.side_a}</p>
              {item.cites_a.length > 0 ? (
                <div className="mt-2 flex flex-wrap gap-1">
                  {item.cites_a.map((sid) => (
                    <CitationBadge
                      key={sid}
                      sid={sid}
                      citationMap={citationMap}
                      onSelectCitation={onSelectCitation}
                    />
                  ))}
                </div>
              ) : null}
            </div>

            <div className="rounded-lg border border-[#2f2e29] bg-[#1b1a17] p-2.5">
              <p className="mb-1 font-mono text-[10px] uppercase tracking-wider text-[#58b88a]">
                Position B
              </p>
              <p className="text-[11px] leading-relaxed text-[#c8c5bc]">{item.side_b}</p>
              {item.cites_b.length > 0 ? (
                <div className="mt-2 flex flex-wrap gap-1">
                  {item.cites_b.map((sid) => (
                    <CitationBadge
                      key={sid}
                      sid={sid}
                      citationMap={citationMap}
                      onSelectCitation={onSelectCitation}
                    />
                  ))}
                </div>
              ) : null}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

export function TimelineViewer({
  artifact,
  onSelectCitation,
}: {
  artifact: StudioArtifact<TimelineArtifactData>;
  onSelectCitation: (citation: Citation) => void;
}) {
  const events = artifact.data.events ?? [];
  const citationMap = useMemo(
    () => new Map(artifact.citations.map((c) => [c.sid, c])),
    [artifact.citations],
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5 overflow-y-auto pr-1">
      <div className="flex items-center gap-2 rounded-xl border border-[#2f2e29] bg-[#141413] px-3 py-2 text-xs font-semibold text-[#ecebe6]">
        <Clock className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
        <span>Chronological Timeline ({events.length})</span>
      </div>

      <ol className="relative ml-2 space-y-3 border-l border-[#383630] pl-4">
        {events.map((ev, idx) => (
          <li
            key={`${ev.date}-${idx}`}
            className="relative rounded-xl border border-[#2f2e29] bg-[#141413] p-3"
          >
            <span
              aria-hidden="true"
              className="absolute -left-[21px] top-4 h-2.5 w-2.5 rounded-full border border-[#141413] bg-[#d97757]"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="rounded bg-[#d97757]/15 px-1.5 py-0.5 font-mono text-[10px] font-medium text-[#d97757]">
                {ev.date}
              </span>
              {ev.citation ? (
                <CitationBadge
                  sid={ev.citation}
                  citationMap={citationMap}
                  onSelectCitation={onSelectCitation}
                />
              ) : null}
            </div>
            <p className="mt-1.5 text-xs leading-relaxed text-[#ecebe6]">{ev.event}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}

export function AudioOverviewViewer({
  artifact,
}: {
  artifact: StudioArtifact<AudioArtifactData>;
}) {
  const turns = artifact.data.turns ?? [];
  const speechSupported =
    typeof window !== "undefined" && "speechSynthesis" in window;

  const [playing, setPlaying] = useState(false);
  const [paused, setPaused] = useState(false);
  const [activeTurnIdx, setActiveTurnIdx] = useState<number | null>(null);
  const [rate, setRate] = useState<number>(1.0);
  const cancelledRef = useRef(false);

  const stopSpeech = () => {
    cancelledRef.current = true;
    if (speechSupported) {
      window.speechSynthesis.cancel();
    }
    setPlaying(false);
    setPaused(false);
    setActiveTurnIdx(null);
  };

  useEffect(() => {
    return () => {
      cancelledRef.current = true;
      if (speechSupported) {
        window.speechSynthesis.cancel();
      }
    };
  }, [artifact.id, speechSupported]);

  const speakTurn = (startIdx: number) => {
    if (!speechSupported || turns.length === 0) return;
    cancelledRef.current = false;
    window.speechSynthesis.cancel();
    setPlaying(true);
    setPaused(false);

    const voices = window.speechSynthesis.getVoices();
    const engVoices = voices.filter((v) => v.lang.toLowerCase().startsWith("en"));
    const pool = engVoices.length >= 2 ? engVoices : voices;
    const voiceA = pool[0] ?? null;
    const voiceB = pool[1] ?? pool[0] ?? null;

    const queueNext = (idx: number) => {
      if (cancelledRef.current || idx >= turns.length) {
        if (!cancelledRef.current) {
          setPlaying(false);
          setPaused(false);
          setActiveTurnIdx(null);
        }
        return;
      }
      const turn = turns[idx];
      const utter = new SpeechSynthesisUtterance(turn.text);
      utter.rate = rate;
      utter.pitch = turn.speaker === "A" ? 1.04 : 0.92;
      if (turn.speaker === "A" && voiceA) utter.voice = voiceA;
      if (turn.speaker === "B" && voiceB) utter.voice = voiceB;

      utter.onstart = () => setActiveTurnIdx(idx);
      utter.onend = () => {
        if (!cancelledRef.current) queueNext(idx + 1);
      };
      utter.onerror = () => {
        if (!cancelledRef.current) queueNext(idx + 1);
      };
      window.speechSynthesis.speak(utter);
    };

    queueNext(startIdx);
  };

  const handlePauseResume = () => {
    if (!speechSupported || !playing) return;
    if (paused) {
      window.speechSynthesis.resume();
      setPaused(false);
    } else {
      window.speechSynthesis.pause();
      setPaused(true);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#2f2e29] bg-[#141413] px-3 py-2">
        <div className="flex items-center gap-2 text-xs font-semibold text-[#ecebe6]">
          <Volume2 className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
          <span>Audio Overview (2-Host Script)</span>
        </div>

        <div className="flex items-center gap-1.5">
          {speechSupported ? (
            <>
              <button
                type="button"
                onClick={() =>
                  playing ? handlePauseResume() : speakTurn(activeTurnIdx ?? 0)
                }
                className="inline-flex items-center gap-1 rounded-lg bg-[#d97757] px-2.5 py-1 text-[11px] font-medium text-[#141413] hover:bg-[#e3886a]"
              >
                {playing && !paused ? (
                  <>
                    <Pause className="h-3 w-3" aria-hidden="true" />
                    Pause
                  </>
                ) : (
                  <>
                    <Play className="h-3 w-3" aria-hidden="true" />
                    {playing && paused ? "Resume" : "Play"}
                  </>
                )}
              </button>
              {playing ? (
                <button
                  type="button"
                  onClick={stopSpeech}
                  aria-label="Stop audio playback"
                  className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[#383630] bg-[#1b1a17] text-[#c8c5bc] hover:text-[#ecebe6]"
                >
                  <Square className="h-3 w-3" aria-hidden="true" />
                </button>
              ) : null}
              <button
                type="button"
                onClick={() =>
                  setRate((prev) => (prev === 1.0 ? 1.25 : prev === 1.25 ? 1.5 : 1.0))
                }
                className="rounded-md border border-[#2f2e29] bg-[#1b1a17] px-2 py-1 font-mono text-[10px] text-[#c8c5bc] hover:text-[#ecebe6]"
              >
                {rate}x
              </button>
            </>
          ) : (
            <span className="font-mono text-[10px] text-[#9c998f]">
              Web Speech API unavailable
            </span>
          )}
        </div>
      </div>

      <div className="scroller min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
        {turns.map((turn, idx) => {
          const isCurrent = activeTurnIdx === idx;
          return (
            <button
              key={`${turn.speaker}-${idx}`}
              type="button"
              onClick={() => speakTurn(idx)}
              className={
                isCurrent
                  ? "flex w-full items-start gap-2.5 rounded-xl border border-[#d97757] bg-[#d97757]/10 p-2.5 text-left transition-colors"
                  : "flex w-full items-start gap-2.5 rounded-xl border border-[#2f2e29] bg-[#141413] p-2.5 text-left transition-colors hover:border-[#383630]"
              }
            >
              <span
                className={
                  turn.speaker === "A"
                    ? "mt-0.5 shrink-0 rounded bg-[#d97757]/20 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#d97757]"
                    : "mt-0.5 shrink-0 rounded bg-[#58b88a]/20 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#58b88a]"
                }
              >
                Host {turn.speaker}
              </span>
              <span className="text-xs leading-relaxed text-[#ecebe6]">{turn.text}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function SlidesViewer({
  artifact,
  onSelectCitation,
}: {
  artifact: StudioArtifact<SlidesArtifactData>;
  onSelectCitation: (citation: Citation) => void;
}) {
  const slides = artifact.data.slides ?? [];
  const [slideIdx, setSlideIdx] = useState(0);
  const [exporting, setExporting] = useState(false);

  const citationMap = useMemo(
    () => new Map(artifact.citations.map((c) => [c.sid, c])),
    [artifact.citations],
  );

  useEffect(() => {
    setSlideIdx(0);
  }, [artifact.id]);

  const current = slides[Math.min(slideIdx, Math.max(0, slides.length - 1))];

  const handleExportPptx = async () => {
    if (exporting || slides.length === 0) return;
    setExporting(true);
    try {
      await exportSlidesPptx(
        `slides-${artifact.id.slice(0, 8)}.pptx`,
        slides[0]?.title || "Research Slides",
        slides,
      );
    } finally {
      setExporting(false);
    }
  };

  if (!current) return null;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#2f2e29] bg-[#141413] px-3 py-2">
        <div className="flex items-center gap-2 text-xs font-semibold text-[#ecebe6]">
          <Presentation className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
          <span>
            Slide {slideIdx + 1} / {slides.length}
          </span>
        </div>

        <button
          type="button"
          disabled={exporting}
          onClick={() => void handleExportPptx()}
          className="inline-flex items-center gap-1 rounded-md border border-[#d97757]/60 bg-[#d97757]/15 px-2.5 py-1 font-mono text-[10px] font-medium text-[#d97757] hover:bg-[#d97757]/25 disabled:opacity-50"
        >
          <Download className="h-3 w-3" aria-hidden="true" />
          {exporting ? "Exporting…" : ".pptx"}
        </button>
      </div>

      <div className="scroller flex min-h-0 flex-1 flex-col justify-between rounded-xl border border-[#2f2e29] bg-[#141413] p-4 overflow-y-auto">
        <div>
          <h3 className="text-sm font-semibold text-[#ecebe6]">{current.title}</h3>
          <ul className="mt-3 space-y-1.5 text-xs leading-relaxed text-[#c8c5bc]">
            {current.bullets.map((b, idx) => (
              <li key={idx} className="flex items-start gap-2">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#d97757]" />
                <span>{b}</span>
              </li>
            ))}
          </ul>

          {current.citations.length > 0 ? (
            <div className="mt-3 flex flex-wrap gap-1">
              {current.citations.map((sid) => (
                <CitationBadge
                  key={sid}
                  sid={sid}
                  citationMap={citationMap}
                  onSelectCitation={onSelectCitation}
                />
              ))}
            </div>
          ) : null}
        </div>

        {current.notes ? (
          <div className="mt-4 rounded-lg border border-[#2f2e29] bg-[#1b1a17] p-2.5">
            <p className="font-mono text-[10px] uppercase tracking-wider text-[#9c998f]">
              Speaker Notes
            </p>
            <p className="mt-1 text-[11px] leading-relaxed text-[#9c998f]">
              {current.notes}
            </p>
          </div>
        ) : null}
      </div>

      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => setSlideIdx((i) => Math.max(0, i - 1))}
          disabled={slideIdx === 0}
          className="inline-flex items-center gap-1 rounded-lg border border-[#2f2e29] bg-[#141413] px-2.5 py-1 text-xs text-[#c8c5bc] disabled:opacity-40"
        >
          <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Prev
        </button>

        <div className="flex items-center gap-1">
          {slides.map((_, idx) => (
            <button
              key={idx}
              type="button"
              aria-label={`Slide ${idx + 1}`}
              onClick={() => setSlideIdx(idx)}
              className={
                idx === slideIdx
                  ? "h-1.5 w-4 rounded-full bg-[#d97757]"
                  : "h-1.5 w-1.5 rounded-full bg-[#383630] hover:bg-[#9c998f]"
              }
            />
          ))}
        </div>

        <button
          type="button"
          onClick={() => setSlideIdx((i) => Math.min(slides.length - 1, i + 1))}
          disabled={slideIdx >= slides.length - 1}
          className="inline-flex items-center gap-1 rounded-lg border border-[#2f2e29] bg-[#141413] px-2.5 py-1 text-xs text-[#c8c5bc] disabled:opacity-40"
        >
          Next
          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}
