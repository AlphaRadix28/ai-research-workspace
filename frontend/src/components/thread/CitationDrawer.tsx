import { useEffect, useRef } from "react";
import { ExternalLink, FileText, X } from "lucide-react";
import type { Citation } from "@/lib/types";

interface CitationDrawerProps {
  citation: Citation | null;
  onClose: () => void;
}

export function formatLocatorLabel(locator: Record<string, unknown>): string {
  if (typeof locator.page === "number") {
    return `Page ${locator.page}`;
  }
  if (typeof locator.slide === "number") {
    return `Slide ${locator.slide}`;
  }
  if (typeof locator.section === "number") {
    return `Section ${locator.section}`;
  }
  if (typeof locator.path === "string" && locator.path) {
    const lines = typeof locator.lines === "string" && locator.lines ? `:${locator.lines}` : "";
    return `${locator.path}${lines}`;
  }
  if (typeof locator.t_start === "number") {
    const totalSec = Math.max(0, Math.floor(locator.t_start));
    const mins = Math.floor(totalSec / 60);
    const secs = totalSec % 60;
    return `${mins}:${secs.toString().padStart(2, "0")}`;
  }
  return "Excerpt";
}

function safeHttpUrl(raw?: string | null): string | null {
  if (!raw) return null;
  try {
    const parsed = new URL(raw);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

export function CitationDrawer({ citation, onClose }: CitationDrawerProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const sheetRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (citation && !dialog.open) {
      dialog.showModal();
    } else if (!citation && dialog.open) {
      dialog.close();
    }
  }, [citation]);

  const externalHref = safeHttpUrl(citation?.url);

  return (
    <dialog
      ref={dialogRef}
      {...({ closedby: "any" } as Record<string, string>)}
      aria-labelledby="citation-drawer-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        // Fallback for browsers without native closedby="any" support
        if (sheetRef.current && !sheetRef.current.contains(e.target as Node)) {
          onClose();
        }
      }}
      className="fixed inset-0 z-50 m-0 h-dvh w-screen max-h-none max-w-none bg-transparent p-0 text-[#ecebe6] backdrop:bg-black/65"
    >
      <div className="flex h-full w-full justify-end">
        <div
          ref={sheetRef}
          className="flex h-full w-full max-w-md flex-col border-l border-[#27272a] bg-[#050505] shadow-2xl"
        >
          <div className="flex items-start justify-between gap-3 border-b border-[#1a1a1c] px-5 py-4">
            <div className="min-w-0 space-y-1">
              <div className="flex items-center gap-2">
                <span className="inline-flex items-center rounded-md border border-[#3f3f46] bg-[#18181b] px-2 py-0.5 font-mono text-xs font-semibold text-[#e4e4e7]">
                  {citation?.sid ?? ""}
                </span>
                <span className="rounded bg-[#18181b] px-2 py-0.5 font-mono text-[11px] uppercase text-[#9c998f]">
                  {citation?.source_type ?? ""}
                </span>
                {citation ? (
                  <span className="font-mono text-[11px] text-[#9c998f]">
                    {formatLocatorLabel(citation.locator)}
                  </span>
                ) : null}
              </div>
              <h3
                id="citation-drawer-title"
                className="truncate text-sm font-semibold text-[#ecebe6]"
              >
                {citation?.title ?? "Source Snippet"}
              </h3>
            </div>

            <button
              type="button"
              autoFocus
              onClick={onClose}
              aria-label="Close citation drawer"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[#27272a] bg-[#18181b] text-[#9c998f] transition-colors hover:text-[#ecebe6]"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          <div className="scroller flex-1 overflow-y-auto px-5 py-4">
            <div className="mb-3 flex items-center justify-between text-[11px] text-[#9c998f]">
              <span className="inline-flex items-center gap-1.5 font-medium uppercase tracking-wider">
                <FileText className="h-3.5 w-3.5 text-[#e4e4e7]" aria-hidden="true" />
                Retrieved Evidence
              </span>
              {externalHref ? (
                <a
                  href={externalHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-[#e4e4e7] hover:underline"
                >
                  Open URL
                  <ExternalLink className="h-3 w-3" aria-hidden="true" />
                </a>
              ) : null}
            </div>

            <div className="rounded-xl border border-[#1a1a1c] bg-[#000000] p-4 text-xs leading-relaxed text-[#ecebe6] whitespace-pre-wrap break-words">
              {citation?.text ?? ""}
            </div>
          </div>
        </div>
      </div>
    </dialog>
  );
}
