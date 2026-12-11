import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  Activity,
  BookMarked,
  Check,
  ChevronDown,
  ChevronUp,
  Cpu,
  FolderKanban,
  KeyRound,
  Keyboard,
  Layers3,
  Loader2,
  PanelLeftClose,
  PanelLeftOpen,
  PlayCircle,
  Plus,
  RefreshCw,
  Search,
  Settings,
  Trash2,
  X,
} from "lucide-react";
import type { Notebook } from "@/lib/types";
import type { HealthInfo, WorkspaceProfile } from "./SettingsDialog";

export type NotebooksLoadState =
  | { status: "loading" }
  | { status: "ready" }
  | { status: "unauthorized"; message: string }
  | { status: "error"; message: string };

interface AppSidebarProps {
  collapsed: boolean;
  onToggleCollapse: () => void;
  notebooks: Notebook[];
  notebooksState: NotebooksLoadState;
  activeNotebookId: string | null;
  onSelectNotebook: (id: string) => void;
  onCreateNotebook: (title: string) => Promise<void>;
  onDeleteNotebook: (id: string) => Promise<void>;
  onReloadNotebooks: () => void;
  profile: WorkspaceProfile;
  health: HealthInfo;
  onOpenSettings: (section?: "general" | "models" | "shortcuts") => void;
  onRefreshHealth: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  demoMode?: boolean;
  onToggleDemoMode?: () => void;
}

export function AppSidebar({
  collapsed,
  onToggleCollapse,
  notebooks,
  notebooksState,
  activeNotebookId,
  onSelectNotebook,
  onCreateNotebook,
  onDeleteNotebook,
  onReloadNotebooks,
  profile,
  health,
  onOpenSettings,
  onRefreshHealth,
  mobileOpen,
  onCloseMobile,
  demoMode = false,
  onToggleDemoMode,
}: AppSidebarProps) {
  const [recentsOpen, setRecentsOpen] = useState(true);
  const [creating, setCreating] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deleteBusyId, setDeleteBusyId] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const [menuOpen, setMenuOpen] = useState(false);
  const menuContainerRef = useRef<HTMLDivElement>(null);
  const menuTriggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      if (!menuContainerRef.current?.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setMenuOpen(false);
        menuTriggerRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  const handleMenuKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
    const items = Array.from(
      e.currentTarget.querySelectorAll<HTMLButtonElement>(
        'button[role="menuitem"]:not(:disabled)',
      ),
    );
    if (items.length === 0) return;
    e.preventDefault();
    const current = items.indexOf(document.activeElement as HTMLButtonElement);
    const next =
      e.key === "Home"
        ? 0
        : e.key === "End"
          ? items.length - 1
          : current < 0
            ? 0
            : (current + (e.key === "ArrowUp" ? -1 : 1) + items.length) %
              items.length;
    items[next]?.focus();
  };

  const handleCreateSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = newTitle.trim();
    if (!trimmed || createBusy) return;
    setCreateBusy(true);
    setCreateError(null);
    try {
      await onCreateNotebook(trimmed);
      setNewTitle("");
      setCreating(false);
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : "Failed to create notebook");
    } finally {
      setCreateBusy(false);
    }
  };

  const handleConfirmDelete = async (id: string) => {
    if (deleteBusyId) return;
    setDeleteBusyId(id);
    setDeleteError(null);
    try {
      await onDeleteNotebook(id);
      setConfirmDeleteId(null);
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : "Failed to delete notebook");
    } finally {
      setDeleteBusyId(null);
    }
  };

  const initial = (profile.displayName.trim()[0] || "P").toUpperCase();

  const content = (
    <aside
      aria-label="Workspace navigation"
      className={`flex h-full shrink-0 flex-col border-r border-[#2f2e29] bg-[#1b1a17] transition-[width] duration-150 ${
        collapsed ? "w-14" : "w-60"
      }`}
    >
      {/* Top wordmark + collapse toggle */}
      <div className="flex h-12 shrink-0 items-center justify-between px-3">
        {!collapsed ? (
          <div className="flex items-center gap-2 overflow-hidden">
            <span
              className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-[#d97757]/15 font-mono text-[11px] font-semibold text-[#d97757]"
              aria-hidden="true"
            >
              RW
            </span>
            <span className="truncate text-sm font-semibold tracking-tight text-[#ecebe6]">
              Research Desk
            </span>
          </div>
        ) : null}
        <button
          type="button"
          onClick={() => {
            if (mobileOpen) {
              onCloseMobile();
            } else {
              onToggleCollapse();
            }
          }}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[#9c998f] transition-colors hover:bg-[#282723] hover:text-[#ecebe6]"
        >
          {collapsed ? (
            <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
          ) : (
            <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
          )}
        </button>
      </div>

      {/* Primary action + navigation */}
      <div className="space-y-1 px-2.5">
        <button
          type="button"
          onClick={() => {
            if (collapsed) onToggleCollapse();
            setCreating((prev) => !prev);
            setCreateError(null);
          }}
          aria-label="New notebook"
          className={`flex w-full items-center gap-2.5 rounded-xl border border-[#383630] bg-[#282723] text-xs font-medium text-[#ecebe6] transition-colors hover:border-[#d97757]/60 ${
            collapsed ? "justify-center p-2" : "px-3 py-2"
          }`}
        >
          <Plus className="h-4 w-4 shrink-0 text-[#d97757]" aria-hidden="true" />
          {!collapsed ? <span>New notebook</span> : null}
        </button>

        {!collapsed && creating ? (
          <form
            onSubmit={(e) => void handleCreateSubmit(e)}
            className="mt-1.5 space-y-1.5 rounded-xl border border-[#383630] bg-[#141413] p-2"
          >
            <input
              type="text"
              autoFocus
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  setCreating(false);
                  setCreateError(null);
                }
              }}
              placeholder="Notebook title…"
              aria-label="New notebook title"
              className="w-full rounded-md border border-[#2f2e29] bg-[#1f1e1b] px-2.5 py-1.5 text-xs text-[#ecebe6] placeholder:text-[#7c796f]"
            />
            {createError ? (
              <p className="text-[11px] text-rose-300">{createError}</p>
            ) : null}
            <div className="flex justify-end gap-1.5">
              <button
                type="button"
                onClick={() => {
                  setCreating(false);
                  setCreateError(null);
                }}
                className="rounded-md px-2 py-1 text-[11px] text-[#9c998f] hover:text-[#ecebe6]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={!newTitle.trim() || createBusy}
                className="inline-flex items-center gap-1 rounded-md bg-[#d97757] px-2.5 py-1 text-[11px] font-semibold text-[#141413] disabled:opacity-50"
              >
                {createBusy ? (
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                ) : null}
                Create
              </button>
            </div>
          </form>
        ) : null}

        <nav aria-label="Primary sections" className="space-y-0.5 pt-1">
          <button
            type="button"
            disabled
            title="Command palette unlocks in Phase 13"
            className={`flex w-full items-center rounded-lg text-xs text-[#9c998f] opacity-75 ${
              collapsed ? "justify-center p-2" : "justify-between px-2.5 py-2"
            }`}
          >
            <span className="flex items-center gap-2.5">
              <Search className="h-4 w-4 shrink-0" aria-hidden="true" />
              {!collapsed ? <span>Search</span> : null}
            </span>
            {!collapsed ? (
              <span className="font-mono text-[10px] text-[#706d64]">Ctrl+K</span>
            ) : null}
          </button>

          <button
            type="button"
            onClick={() => {
              if (collapsed) onToggleCollapse();
              setRecentsOpen(true);
            }}
            className={`flex w-full items-center rounded-lg text-xs text-[#ecebe6] transition-colors hover:bg-[#282723]/70 ${
              collapsed ? "justify-center p-2" : "justify-between px-2.5 py-2"
            }`}
          >
            <span className="flex items-center gap-2.5">
              <FolderKanban className="h-4 w-4 shrink-0 text-[#d97757]" aria-hidden="true" />
              {!collapsed ? <span>Notebooks</span> : null}
            </span>
            {!collapsed ? (
              <span className="font-mono text-[10px] text-[#9c998f]">
                {notebooks.length}
              </span>
            ) : null}
          </button>

          <button
            type="button"
            disabled
            title="Artifacts index unlocks in Phase 11"
            className={`flex w-full items-center rounded-lg text-xs text-[#9c998f] opacity-75 ${
              collapsed ? "justify-center p-2" : "justify-between px-2.5 py-2"
            }`}
          >
            <span className="flex items-center gap-2.5">
              <Layers3 className="h-4 w-4 shrink-0" aria-hidden="true" />
              {!collapsed ? <span>Artifacts</span> : null}
            </span>
            {!collapsed ? (
              <span className="font-mono text-[10px] text-[#706d64]">P11</span>
            ) : null}
          </button>
        </nav>
      </div>

      {/* Recents / Notebooks list */}
      <div className="scroller mt-3 flex-1 overflow-y-auto px-2.5">
        {!collapsed ? (
          <>
            <button
              type="button"
              onClick={() => setRecentsOpen((prev) => !prev)}
              aria-expanded={recentsOpen}
              className="mb-1.5 flex w-full items-center justify-between px-2 py-1 text-[11px] font-medium text-[#9c998f] hover:text-[#ecebe6]"
            >
              <span>Recents</span>
              <ChevronDown
                className={`h-3 w-3 transition-transform ${
                  recentsOpen ? "" : "-rotate-90"
                }`}
                aria-hidden="true"
              />
            </button>

            {recentsOpen ? (
              notebooksState.status === "loading" ? (
                <div className="flex items-center gap-2 px-2.5 py-2 text-xs text-[#9c998f]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  Loading notebooks…
                </div>
              ) : notebooksState.status === "unauthorized" ? (
                <div className="space-y-2 rounded-xl border border-[#383630] bg-[#141413] p-2.5 text-xs">
                  <p className="text-[#9c998f]">{notebooksState.message}</p>
                  <button
                    type="button"
                    onClick={() => onOpenSettings("general")}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#282723] px-2.5 py-1 text-[11px] font-medium text-[#ecebe6] hover:border-[#d97757]"
                  >
                    <KeyRound className="h-3 w-3 text-[#d97757]" aria-hidden="true" />
                    Set APP_TOKEN
                  </button>
                </div>
              ) : notebooksState.status === "error" ? (
                <div className="space-y-2 rounded-xl border border-rose-500/30 bg-[#141413] p-2.5 text-xs">
                  <p className="text-rose-300">{notebooksState.message}</p>
                  <button
                    type="button"
                    onClick={onReloadNotebooks}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#282723] px-2.5 py-1 text-[11px] text-[#ecebe6]"
                  >
                    <RefreshCw className="h-3 w-3" aria-hidden="true" />
                    Retry
                  </button>
                </div>
              ) : notebooks.length === 0 ? (
                <div className="rounded-xl border border-dashed border-[#2f2e29] p-3 text-center text-[11px] text-[#9c998f]">
                  No notebooks yet. Click <span className="text-[#ecebe6]">New notebook</span> to start.
                </div>
              ) : (
                <ul className="space-y-0.5">
                  {deleteError ? (
                    <li className="px-2 py-1 text-[11px] text-rose-300">
                      {deleteError}
                    </li>
                  ) : null}
                  {notebooks.map((nb) => {
                    const active = nb.id === activeNotebookId;
                    const confirming = confirmDeleteId === nb.id;
                    return (
                      <li
                        key={nb.id}
                        className={`group flex items-center rounded-lg transition-colors ${
                          active
                            ? "bg-[#282723] text-[#ecebe6]"
                            : "text-[#9c998f] hover:bg-[#282723]/60 hover:text-[#ecebe6]"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => {
                            onSelectNotebook(nb.id);
                            onCloseMobile();
                          }}
                          className={`flex min-w-0 flex-1 items-center gap-2 px-2.5 py-1.5 text-left text-xs ${
                            active ? "font-medium" : ""
                          }`}
                        >
                          <BookMarked
                            className={`h-3.5 w-3.5 shrink-0 ${
                              active ? "text-[#d97757]" : "text-[#706d64]"
                            }`}
                            aria-hidden="true"
                          />
                          <span className="truncate">{nb.title}</span>
                        </button>

                        {confirming ? (
                          <div className="flex shrink-0 items-center gap-0.5 pr-1">
                            <button
                              type="button"
                              aria-label={`Confirm delete ${nb.title}`}
                              disabled={deleteBusyId === nb.id}
                              onClick={() => void handleConfirmDelete(nb.id)}
                              className="inline-flex h-6 w-6 items-center justify-center rounded text-rose-300 hover:bg-rose-500/20"
                            >
                              {deleteBusyId === nb.id ? (
                                <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                              ) : (
                                <Check className="h-3 w-3" aria-hidden="true" />
                              )}
                            </button>
                            <button
                              type="button"
                              aria-label="Cancel delete"
                              onClick={() => setConfirmDeleteId(null)}
                              className="inline-flex h-6 w-6 items-center justify-center rounded text-[#9c998f] hover:text-[#ecebe6]"
                            >
                              <X className="h-3 w-3" aria-hidden="true" />
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            aria-label={`Delete ${nb.title}`}
                            onClick={() => setConfirmDeleteId(nb.id)}
                            className="mr-1 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-[#706d64] opacity-0 transition-opacity hover:bg-[#32302b] hover:text-rose-300 group-hover:opacity-100 focus-visible:opacity-100"
                          >
                            <Trash2 className="h-3 w-3" aria-hidden="true" />
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )
            ) : null}
          </>
        ) : null}
      </div>

      {/* Bottom Account / Workspace Bar + Popover Menu */}
      <div
        ref={menuContainerRef}
        className="relative shrink-0 border-t border-[#2f2e29] p-2.5"
      >
        {menuOpen ? (
          <div
            role="menu"
            aria-label="Account and workspace menu"
            onKeyDown={handleMenuKeyDown}
            className="absolute bottom-full left-2.5 z-40 mb-2 w-60 rounded-xl border border-[#3c3a34] bg-[#262521] p-1.5 text-xs text-[#ecebe6] shadow-2xl"
          >
            <div className="px-2.5 py-2">
              <p className="truncate font-medium text-[#ecebe6]">
                {profile.displayName} · {profile.subtitle}
              </p>
              <p className="mt-0.5 font-mono text-[11px] text-[#9c998f]">
                {health.status === "online"
                  ? `API online · Phase ${health.phase}`
                  : health.status === "checking"
                    ? "Checking API…"
                    : "API offline"}
              </p>
            </div>
            <hr className="my-1 border-[#383630]" />
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                onOpenSettings("general");
              }}
              className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left hover:bg-[#32302b]"
            >
              <span className="flex items-center gap-2.5">
                <Settings className="h-3.5 w-3.5 text-[#9c998f]" aria-hidden="true" />
                Settings &amp; Token
              </span>
              <span className="font-mono text-[10px] text-[#9c998f]">Ctrl+,</span>
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                onOpenSettings("models");
              }}
              className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-[#32302b]"
            >
              <Cpu className="h-3.5 w-3.5 text-[#9c998f]" aria-hidden="true" />
              Models &amp; Chains
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                onOpenSettings("shortcuts");
              }}
              className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-[#32302b]"
            >
              <Keyboard className="h-3.5 w-3.5 text-[#9c998f]" aria-hidden="true" />
              Keyboard shortcuts
            </button>
            <hr className="my-1 border-[#383630]" />
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                onToggleDemoMode?.();
              }}
              className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left hover:bg-[#32302b]"
            >
              <span className="flex items-center gap-2.5">
                <PlayCircle className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
                {demoMode ? "Exit demo mode" : "Demo mode (?demo=1)"}
              </span>
              <span
                className={
                  demoMode
                    ? "rounded bg-[#d97757]/20 px-1.5 py-0.5 font-mono text-[10px] text-[#d97757]"
                    : "font-mono text-[10px] text-[#9c998f]"
                }
              >
                {demoMode ? "ON" : "Offline"}
              </span>
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                onRefreshHealth();
                setMenuOpen(false);
              }}
              className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-[#32302b]"
            >
              <Activity className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
              Refresh API health
            </button>
          </div>
        ) : null}

        <div className="flex items-center gap-1.5">
          <button
            ref={menuTriggerRef}
            type="button"
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((prev) => !prev)}
            className={`flex min-w-0 flex-1 items-center gap-2.5 rounded-xl p-1.5 transition-colors hover:bg-[#282723] ${
              collapsed ? "justify-center" : ""
            }`}
          >
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#d97757] text-xs font-bold text-[#141413]">
              {initial}
            </span>
            {!collapsed ? (
              <>
                <span className="min-w-0 flex-1 text-left">
                  <span className="block truncate text-xs font-medium text-[#ecebe6]">
                    {profile.displayName}
                  </span>
                  <span className="block truncate text-[11px] text-[#9c998f]">
                    {profile.subtitle}
                  </span>
                </span>
                <ChevronUp
                  className={`h-3.5 w-3.5 shrink-0 text-[#9c998f] transition-transform ${
                    menuOpen ? "rotate-180" : ""
                  }`}
                  aria-hidden="true"
                />
              </>
            ) : null}
          </button>

          {!collapsed ? (
            <button
              type="button"
              onClick={() => onOpenSettings("general")}
              aria-label="Open workspace settings"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[#9c998f] transition-colors hover:bg-[#282723] hover:text-[#ecebe6]"
            >
              <Settings className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          ) : null}
        </div>
      </div>
    </aside>
  );

  if (mobileOpen) {
    return (
      <div className="fixed inset-0 z-50 flex min-[900px]:hidden">
        <div
          className="fixed inset-0 bg-black/65"
          aria-hidden="true"
          onClick={onCloseMobile}
        />
        <div className="relative z-10 h-full">{content}</div>
      </div>
    );
  }

  return content;
}
