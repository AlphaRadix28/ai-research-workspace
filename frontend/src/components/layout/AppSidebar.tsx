import { useEffect, useRef, useState } from "react";
import {
  Activity,
  BookMarked,
  ChevronDown,
  ChevronUp,
  Cpu,
  FolderKanban,
  Keyboard,
  Layers3,
  PanelLeftClose,
  PanelLeftOpen,
  PlayCircle,
  Plus,
  Search,
  Settings,
} from "lucide-react";
import type { HealthInfo, WorkspaceProfile } from "./SettingsDialog";

export interface NotebookPreview {
  id: string;
  title: string;
  sourceCount: number;
}

interface AppSidebarProps {
  collapsed: boolean;
  onToggleCollapse: () => void;
  notebooks: NotebookPreview[];
  activeNotebookId: string;
  onSelectNotebook: (id: string) => void;
  profile: WorkspaceProfile;
  health: HealthInfo;
  onOpenSettings: (section?: "general" | "models" | "shortcuts") => void;
  onRefreshHealth: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

export function AppSidebar({
  collapsed,
  onToggleCollapse,
  notebooks,
  activeNotebookId,
  onSelectNotebook,
  profile,
  health,
  onOpenSettings,
  onRefreshHealth,
  mobileOpen,
  onCloseMobile,
}: AppSidebarProps) {
  const [recentsOpen, setRecentsOpen] = useState(true);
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
      e.currentTarget.querySelectorAll<HTMLButtonElement>('button[role="menuitem"]:not(:disabled)'),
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
            : (current + (e.key === "ArrowUp" ? -1 : 1) + items.length) % items.length;
    items[next]?.focus();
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
          disabled
          title="Notebook creation connects in Phase 2"
          aria-label="New notebook"
          className={`flex w-full items-center gap-2.5 rounded-xl border border-[#383630] bg-[#282723] text-xs font-medium text-[#ecebe6] opacity-85 transition-colors ${
            collapsed ? "justify-center p-2" : "px-3 py-2"
          }`}
        >
          <Plus className="h-4 w-4 shrink-0 text-[#d97757]" aria-hidden="true" />
          {!collapsed ? <span>New notebook</span> : null}
        </button>

        <nav aria-label="Primary sections" className="space-y-0.5 pt-1">
          {[
            { label: "Search", icon: Search, hint: "Ctrl+K" },
            { label: "Notebooks", icon: FolderKanban, hint: "P2" },
            { label: "Artifacts", icon: Layers3, hint: "P8" },
          ].map(({ label, icon: Icon, hint }) => (
            <button
              key={label}
              type="button"
              disabled
              title={`${label} unlocks in ${hint}`}
              className={`flex w-full items-center rounded-lg text-xs text-[#9c998f] transition-colors hover:bg-[#282723]/60 disabled:cursor-default disabled:opacity-75 ${
                collapsed ? "justify-center p-2" : "justify-between px-2.5 py-2"
              }`}
            >
              <span className="flex items-center gap-2.5">
                <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                {!collapsed ? <span>{label}</span> : null}
              </span>
              {!collapsed ? (
                <span className="font-mono text-[10px] text-[#706d64]">{hint}</span>
              ) : null}
            </button>
          ))}
        </nav>
      </div>

      {/* Recents / Notebooks list */}
      <div className="scroller mt-4 flex-1 overflow-y-auto px-2.5">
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
              <ul className="space-y-0.5">
                {notebooks.map((nb) => {
                  const active = nb.id === activeNotebookId;
                  return (
                    <li key={nb.id}>
                      <button
                        type="button"
                        onClick={() => {
                          onSelectNotebook(nb.id);
                          onCloseMobile();
                        }}
                        className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                          active
                            ? "bg-[#282723] font-medium text-[#ecebe6]"
                            : "text-[#9c998f] hover:bg-[#282723]/60 hover:text-[#ecebe6]"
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
                    </li>
                  );
                })}
              </ul>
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
              disabled
              title="Offline demo mode unlocks in Phase 12"
              className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-[#9c998f] opacity-70"
            >
              <span className="flex items-center gap-2.5">
                <PlayCircle className="h-3.5 w-3.5" aria-hidden="true" />
                Demo mode (?demo=1)
              </span>
              <span className="font-mono text-[10px]">P12</span>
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
