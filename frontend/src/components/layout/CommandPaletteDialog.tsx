import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { Command, CornerDownLeft, Search, X } from "lucide-react";

export interface PaletteAction {
  id: string;
  label: string;
  group: string;
  hint?: string;
  run: () => void;
}

interface CommandPaletteDialogProps {
  open: boolean;
  onClose: () => void;
  actions: PaletteAction[];
}

export function CommandPaletteDialog({
  open,
  onClose,
  actions,
}: CommandPaletteDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return actions;
    return actions.filter(
      (a) =>
        a.label.toLowerCase().includes(q) ||
        a.group.toLowerCase().includes(q) ||
        (a.hint && a.hint.toLowerCase().includes(q)),
    );
  }, [actions, query]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open) {
      setQuery("");
      setActiveIndex(0);
      if (!dialog.open) {
        dialog.showModal();
      }
      requestAnimationFrame(() => inputRef.current?.focus());
    } else if (dialog.open) {
      dialog.close();
    }
  }, [open]);

  // Modern Web Guidance light-dismiss fallback alongside native closedby="any"
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    let pressedOutside = false;
    const isOutside = (e: PointerEvent) => {
      const r = dialog.getBoundingClientRect();
      return (
        e.clientX < r.left ||
        e.clientX > r.right ||
        e.clientY < r.top ||
        e.clientY > r.bottom
      );
    };

    const onPointerDown = (e: PointerEvent) => {
      pressedOutside = isOutside(e);
    };
    const onPointerUp = (e: PointerEvent) => {
      if (pressedOutside && isOutside(e)) {
        dialog.close();
      }
    };
    const onCloseEvent = () => {
      dialog.returnValue = "";
      onClose();
    };

    dialog.addEventListener("pointerdown", onPointerDown);
    dialog.addEventListener("pointerup", onPointerUp);
    dialog.addEventListener("close", onCloseEvent);
    return () => {
      dialog.removeEventListener("pointerdown", onPointerDown);
      dialog.removeEventListener("pointerup", onPointerUp);
      dialog.removeEventListener("close", onCloseEvent);
    };
  }, [onClose]);

  const executeIndex = (idx: number) => {
    const action = filtered[idx];
    if (!action) return;
    onClose();
    action.run();
  };

  const handleKeyDown = (e: ReactKeyboardEvent<HTMLDialogElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((prev) =>
        filtered.length === 0 ? 0 : (prev + 1) % filtered.length,
      );
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((prev) =>
        filtered.length === 0 ? 0 : (prev - 1 + filtered.length) % filtered.length,
      );
    } else if (e.key === "Enter") {
      e.preventDefault();
      executeIndex(activeIndex);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="command-palette-heading"
      {...({ closedby: "any" } as Record<string, string>)}
      onKeyDown={handleKeyDown}
      className="m-auto w-[min(92vw,34rem)] overflow-hidden rounded-2xl border border-[#27272a] bg-[#0e0e11] p-0 text-[#ecebe6] shadow-2xl"
    >
      <div className="flex items-center gap-2.5 border-b border-[#1a1a1c] px-4 py-3">
        <Search className="h-4 w-4 shrink-0 text-[#e4e4e7]" aria-hidden="true" />
        <h1 id="command-palette-heading" className="sr-only">
          Command Palette
        </h1>
        <input
          ref={inputRef}
          type="search"
          autoFocus
          aria-label="Search commands, Studio outputs, or notebooks"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActiveIndex(0);
          }}
          placeholder="Type a command or slash shortcut (/mindmap, /quiz, /compare, /report)…"
          className="min-w-0 flex-1 bg-transparent text-sm text-[#ecebe6] placeholder:text-[#7c796f] focus:outline-none"
        />
        <button
          type="button"
          onClick={onClose}
          aria-label="Close command palette"
          className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#9c998f] hover:bg-[#18181b] hover:text-[#ecebe6]"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <div className="scroller max-h-80 overflow-y-auto p-2">
        {filtered.length === 0 ? (
          <p className="px-3 py-6 text-center text-xs text-[#9c998f]">
            No matching commands for “{query}”
          </p>
        ) : (
          <ul className="space-y-1">
            {filtered.map((item, idx) => {
              const selected = idx === activeIndex;
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    onMouseEnter={() => setActiveIndex(idx)}
                    onClick={() => executeIndex(idx)}
                    className={
                      selected
                        ? "flex w-full items-center justify-between gap-3 rounded-xl bg-[#18181b] px-3 py-2 text-left text-xs text-[#ecebe6]"
                        : "flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left text-xs text-[#c8c5bc] hover:bg-[#18181b]/60"
                    }
                  >
                    <div className="min-w-0 flex items-center gap-2">
                      <Command className="h-3.5 w-3.5 shrink-0 text-[#e4e4e7]" aria-hidden="true" />
                      <span className="truncate font-medium">{item.label}</span>
                      <span className="rounded bg-[#000000] px-1.5 py-0.5 font-mono text-[10px] text-[#9c998f]">
                        {item.group}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {item.hint ? (
                        <span className="font-mono text-[10px] text-[#9c998f]">
                          {item.hint}
                        </span>
                      ) : null}
                      {selected ? (
                        <CornerDownLeft className="h-3 w-3 text-[#e4e4e7]" aria-hidden="true" />
                      ) : null}
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="flex items-center justify-between border-t border-[#1a1a1c] bg-[#000000] px-4 py-2 font-mono text-[10px] text-[#9c998f]">
        <span>↑↓ Navigate · Enter Run</span>
        <span>Esc Dismiss</span>
      </div>
    </dialog>
  );
}
