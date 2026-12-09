import { useEffect, useRef, useState, type FormEvent } from "react";
import { Eye, EyeOff, KeyRound, ShieldAlert, X } from "lucide-react";

export interface WorkspaceProfile {
  displayName: string;
  subtitle: string;
  appToken: string;
}

export type HealthInfo =
  | { status: "checking" }
  | {
      status: "online";
      phase: number;
      chains?: {
        research?: string[];
        fast?: string[];
        studio?: string[];
      };
    }
  | { status: "offline"; message: string };

interface SettingsDialogProps {
  open: boolean;
  onClose: () => void;
  profile: WorkspaceProfile;
  onSaveProfile: (next: WorkspaceProfile) => void;
  apiBaseUrl: string;
  health: HealthInfo;
  onRefreshHealth: () => void;
  initialSection?: "general" | "models" | "shortcuts";
}

export function SettingsDialog({
  open,
  onClose,
  profile,
  onSaveProfile,
  apiBaseUrl,
  health,
  onRefreshHealth,
  initialSection = "general",
}: SettingsDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [section, setSection] = useState<"general" | "models" | "shortcuts">(
    initialSection,
  );
  const [displayName, setDisplayName] = useState(profile.displayName);
  const [subtitle, setSubtitle] = useState(profile.subtitle);
  const [appToken, setAppToken] = useState(profile.appToken);
  const [showToken, setShowToken] = useState(false);

  useEffect(() => {
    setSection(initialSection);
  }, [initialSection, open]);

  useEffect(() => {
    setDisplayName(profile.displayName);
    setSubtitle(profile.subtitle);
    setAppToken(profile.appToken);
  }, [profile, open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open && !dialog.open) {
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  // Fallback light-dismiss for browsers without <dialog closedby="any">
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;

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
    const onDown = (e: PointerEvent) => {
      pressedOutside = isOutside(e);
    };
    const onUp = (e: PointerEvent) => {
      if (pressedOutside && isOutside(e)) dialog.close();
    };
    dialog.addEventListener("pointerdown", onDown);
    dialog.addEventListener("pointerup", onUp);
    return () => {
      dialog.removeEventListener("pointerdown", onDown);
      dialog.removeEventListener("pointerup", onUp);
    };
  }, []);

  const handleCloseEvent = () => {
    const dialog = dialogRef.current;
    if (dialog) dialog.returnValue = "";
    onClose();
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    onSaveProfile({
      displayName: displayName.trim() || "Personal",
      subtitle: subtitle.trim() || "Single-user",
      appToken: appToken.trim(),
    });
    onClose();
  };

  return (
    <dialog
      ref={dialogRef}
      closedby="any"
      aria-labelledby="settings-dialog-title"
      onClose={handleCloseEvent}
      className="w-full max-w-xl rounded-2xl border border-[#383630] bg-[#1f1e1b] p-0 text-[#ecebe6] shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-[#2f2e29] px-5 py-4">
        <div>
          <h1 id="settings-dialog-title" className="text-base font-semibold">
            Workspace Settings
          </h1>
          <p className="mt-0.5 text-xs text-[#9c998f]">
            Dark mode is locked as default · Personal single-user instance
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close settings"
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-[#9c998f] transition-colors hover:bg-[#282723] hover:text-[#ecebe6]"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <div
        role="tablist"
        aria-label="Settings sections"
        className="flex border-b border-[#2f2e29] px-5 pt-2"
      >
        {(
          [
            { id: "general", label: "General & Auth" },
            { id: "models", label: "Models & Health" },
            { id: "shortcuts", label: "Shortcuts" },
          ] as const
        ).map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            onClick={() => setSection(tab.id)}
            className={`workspace-tab px-3 py-2 text-xs font-medium transition-colors ${
              section === tab.id
                ? "text-[#ecebe6]"
                : "text-[#9c998f] hover:text-[#ecebe6]"
            }`}
            aria-selected={section === tab.id}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <form onSubmit={handleSubmit} className="p-5">
        {section === "general" ? (
          <div className="space-y-4">
            <div className="rounded-xl border border-[#d97757]/35 bg-[#d97757]/10 p-3 text-xs text-[#ecebe6]">
              <div className="flex items-start gap-2.5">
                <ShieldAlert
                  className="mt-0.5 h-4 w-4 shrink-0 text-[#d97757]"
                  aria-hidden="true"
                />
                <p className="leading-relaxed">
                  Free AI APIs may log or train on content. Don&apos;t add private
                  documents.
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="profile-name"
                  className="mb-1.5 block text-xs font-medium text-[#9c998f]"
                >
                  Profile Label
                </label>
                <input
                  id="profile-name"
                  type="text"
                  autoFocus
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="Personal"
                  className="w-full rounded-lg border border-[#383630] bg-[#141413] px-3 py-2 text-sm text-[#ecebe6] placeholder:text-[#6f6c63]"
                />
              </div>
              <div>
                <label
                  htmlFor="profile-tier"
                  className="mb-1.5 block text-xs font-medium text-[#9c998f]"
                >
                  Workspace Tag
                </label>
                <input
                  id="profile-tier"
                  type="text"
                  value={subtitle}
                  onChange={(e) => setSubtitle(e.target.value)}
                  placeholder="Single-user"
                  className="w-full rounded-lg border border-[#383630] bg-[#141413] px-3 py-2 text-sm text-[#ecebe6] placeholder:text-[#6f6c63]"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="app-token-input"
                className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-[#9c998f]"
              >
                <KeyRound className="h-3.5 w-3.5 text-[#d97757]" aria-hidden="true" />
                API Bearer Token (<code className="font-mono text-[#ecebe6]">APP_TOKEN</code>)
              </label>
              <span id="app-token-hint" className="mb-1.5 block text-[11px] text-[#838076]">
                Stored in browser localStorage and sent on protected Phase 2+ routes.
              </span>
              <div className="relative">
                <input
                  id="app-token-input"
                  type={showToken ? "text" : "password"}
                  aria-describedby="app-token-hint"
                  value={appToken}
                  onChange={(e) => setAppToken(e.target.value)}
                  placeholder="Paste APP_TOKEN from .env"
                  className="w-full rounded-lg border border-[#383630] bg-[#141413] py-2 pr-10 pl-3 font-mono text-xs text-[#ecebe6] placeholder:text-[#6f6c63]"
                />
                <button
                  type="button"
                  onClick={() => setShowToken((prev) => !prev)}
                  aria-label={showToken ? "Hide APP_TOKEN" : "Show APP_TOKEN"}
                  className="absolute inset-y-0 right-1.5 my-auto inline-flex h-7 w-7 items-center justify-center rounded text-[#9c998f] hover:text-[#ecebe6]"
                >
                  {showToken ? (
                    <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                </button>
              </div>
            </div>
          </div>
        ) : section === "models" ? (
          <div className="space-y-4">
            <div className="flex items-center justify-between rounded-xl border border-[#2f2e29] bg-[#141413] p-3">
              <div>
                <p className="text-xs font-medium text-[#ecebe6]">Backend API</p>
                <p className="mt-0.5 font-mono text-[11px] text-[#9c998f]">{apiBaseUrl}</p>
              </div>
              <div className="flex items-center gap-2">
                <span className="font-mono text-xs text-[#ecebe6]">
                  {health.status === "online"
                    ? `Online · P${health.phase}`
                    : health.status === "checking"
                      ? "Checking…"
                      : "Offline"}
                </span>
                <button
                  type="button"
                  onClick={onRefreshHealth}
                  className="rounded-lg border border-[#383630] bg-[#282723] px-2.5 py-1 text-xs hover:border-[#d97757]/60"
                >
                  Test
                </button>
              </div>
            </div>

            {health.status === "online" && health.chains ? (
              <div className="space-y-2.5 rounded-xl border border-[#2f2e29] bg-[#141413] p-3 font-mono text-[11px]">
                <div>
                  <span className="text-[#9c998f]">CHAIN_RESEARCH:</span>{" "}
                  <span className="text-[#ecebe6]">
                    {health.chains.research?.join(" → ") || "—"}
                  </span>
                </div>
                <div>
                  <span className="text-[#9c998f]">CHAIN_FAST:</span>{" "}
                  <span className="text-[#ecebe6]">
                    {health.chains.fast?.join(" → ") || "—"}
                  </span>
                </div>
                <div>
                  <span className="text-[#9c998f]">CHAIN_STUDIO:</span>{" "}
                  <span className="text-[#ecebe6]">
                    {health.chains.studio?.join(" → ") || "—"}
                  </span>
                </div>
              </div>
            ) : (
              <p className="text-xs text-[#9c998f]">
                Start the FastAPI server to inspect active routing chains from{" "}
                <code className="font-mono text-[#ecebe6]">.env</code>.
              </p>
            )}
          </div>
        ) : (
          <div className="space-y-2 text-xs">
            {[
              ["Toggle Left Sidebar", "Ctrl / Cmd + B"],
              ["Open Settings", "Ctrl / Cmd + ,"],
              ["Command Palette (Phase 13)", "Ctrl / Cmd + K"],
              ["Slash Commands (Phase 13)", "/report  /table  /timeline  /compare"],
            ].map(([label, keys]) => (
              <div
                key={label}
                className="flex items-center justify-between rounded-lg border border-[#2f2e29] bg-[#141413] px-3 py-2"
              >
                <span className="text-[#ecebe6]">{label}</span>
                <kbd className="rounded border border-[#383630] bg-[#282723] px-2 py-0.5 font-mono text-[11px] text-[#9c998f]">
                  {keys}
                </kbd>
              </div>
            ))}
          </div>
        )}

        <div className="mt-5 flex justify-end gap-2 border-t border-[#2f2e29] pt-4">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-[#383630] bg-transparent px-3.5 py-1.5 text-xs font-medium text-[#9c998f] hover:bg-[#282723] hover:text-[#ecebe6]"
          >
            Cancel
          </button>
          <button
            type="submit"
            className="rounded-lg bg-[#d97757] px-3.5 py-1.5 text-xs font-semibold text-[#141413] transition-colors hover:bg-[#e3886a]"
          >
            Save
          </button>
        </div>
      </form>
    </dialog>
  );
}
