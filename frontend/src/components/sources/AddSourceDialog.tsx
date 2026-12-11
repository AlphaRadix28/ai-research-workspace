import { useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import {
  FileText,
  Globe,
  Loader2,
  ShieldAlert,
  StickyNote,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import {
  abortUpload,
  completeUpload,
  createDirectSource,
  initUploads,
  uploadPartToR2,
} from "@/lib/api";
import type {
  BinarySourceType,
  CompletedPart,
  DirectSourceType,
  SourceItem,
} from "@/lib/types";

export type AddSourceTab = "files" | "url" | "text";

interface QueuedFile {
  localId: string;
  file: File;
  sourceType: BinarySourceType;
  progressBytes: number;
  status: "pending" | "uploading" | "done" | "error" | "aborted";
  error?: string;
}

interface AddSourceDialogProps {
  open: boolean;
  initialTab: AddSourceTab;
  initialDirectType?: DirectSourceType;
  notebookId: string | null;
  appToken: string;
  onClose: () => void;
  onSourcesAdded: (created: SourceItem[]) => void;
}

const MAX_SESSION_BYTES = 1073741824; // 1 GB display guard (authoritative check on backend)

function inferBinaryType(filename: string): BinarySourceType {
  const lower = filename.toLowerCase();
  if (lower.endsWith(".docx")) return "docx";
  if (lower.endsWith(".pptx")) return "pptx";
  if (lower.endsWith(".epub")) return "epub";
  if (/\.(mp3|wav|m4a|ogg|flac|webm)$/i.test(lower)) return "audio";
  if (lower.endsWith(".zip")) return "repo";
  return "pdf";
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function AddSourceDialog({
  open,
  initialTab,
  initialDirectType = "text",
  notebookId,
  appToken,
  onClose,
  onSourcesAdded,
}: AddSourceDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  const [tab, setTab] = useState<AddSourceTab>(initialTab);
  const [queuedFiles, setQueuedFiles] = useState<QueuedFile[]>([]);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [urlKind, setUrlKind] = useState<"url" | "youtube" | "repo">("url");
  const [urlValue, setUrlValue] = useState("");
  const [urlTitle, setUrlTitle] = useState("");
  const [directType, setDirectType] = useState<"text" | "note">(
    initialDirectType === "note" ? "note" : "text",
  );
  const [directTitle, setDirectTitle] = useState("");
  const [directContent, setDirectContent] = useState("");
  const [submittingDirect, setSubmittingDirect] = useState(false);
  const [directError, setDirectError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setTab(initialTab);
    setUrlKind("url");
    setDirectType(initialDirectType === "note" ? "note" : "text");
    setUploadError(null);
    setDirectError(null);
  }, [open, initialTab, initialDirectType]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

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

  const addPickedFiles = (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const additions: QueuedFile[] = Array.from(fileList).map((file) => ({
      localId: `${file.name}-${file.size}-${Math.random().toString(36).slice(2)}`,
      file,
      sourceType: inferBinaryType(file.name),
      progressBytes: 0,
      status: "pending",
    }));
    setQueuedFiles((prev) => [...prev, ...additions]);
    setUploadError(null);
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragging(false);
    addPickedFiles(e.dataTransfer.files);
  };

  const pendingFiles = queuedFiles.filter(
    (q) => q.status === "pending" || q.status === "error" || q.status === "aborted",
  );
  const totalQueuedBytes = pendingFiles.reduce((acc, q) => acc + q.file.size, 0);

  const handleStartUpload = async () => {
    if (!notebookId || !appToken) {
      setUploadError("Select a notebook and set APP_TOKEN in Settings first.");
      return;
    }
    const pending = pendingFiles;
    if (pending.length === 0) return;

    if (totalQueuedBytes > MAX_SESSION_BYTES) {
      setUploadError("Batch exceeds 1 GB upload session limit.");
      return;
    }

    const controller = new AbortController();
    abortRef.current = controller;
    setUploading(true);
    setUploadError(null);

    const sessionId = crypto.randomUUID();
    const initiatedIds: string[] = [];

    try {
      const initResp = await initUploads(
        appToken,
        notebookId,
        sessionId,
        pending.map((item) => ({
          filename: item.file.name,
          bytes: item.file.size,
          source_type: item.sourceType,
        })),
        controller.signal,
      );

      const createdSources: SourceItem[] = [];

      for (let i = 0; i < initResp.uploads.length; i++) {
        const up = initResp.uploads[i];
        const queued = pending[i];
        initiatedIds.push(up.upload_id);

        setQueuedFiles((prev) =>
          prev.map((q) =>
            q.localId === queued.localId
              ? { ...q, status: "uploading", error: undefined }
              : q,
          ),
        );

        const completedParts: CompletedPart[] = [];
        const partBytesCompleted = new Array<number>(up.parts.length).fill(0);

        try {
          for (let pIdx = 0; pIdx < up.parts.length; pIdx++) {
            const part = up.parts[pIdx];
            const start = (part.part_number - 1) * up.part_size_bytes;
            const end = Math.min(queued.file.size, start + up.part_size_bytes);
            const slice = queued.file.slice(start, end);

            const etag = await uploadPartToR2(
              part.url,
              slice,
              (loaded) => {
                partBytesCompleted[pIdx] = loaded;
                const sumBytes = partBytesCompleted.reduce((a, b) => a + b, 0);
                setQueuedFiles((prev) =>
                  prev.map((q) =>
                    q.localId === queued.localId
                      ? { ...q, progressBytes: sumBytes }
                      : q,
                  ),
                );
              },
              controller.signal,
            );
            partBytesCompleted[pIdx] = end - start;
            completedParts.push({ part_number: part.part_number, etag });
          }

          const completed = await completeUpload(
            appToken,
            up.upload_id,
            completedParts,
          );
          createdSources.push({
            id: completed.source_id,
            notebook_id: notebookId,
            type: up.source_type,
            title: up.filename,
            status: completed.status,
            total_pages: 0,
            processed_pages: 0,
            last_processed_page: 0,
            summary: "",
            key_topics: [],
          });

          setQueuedFiles((prev) =>
            prev.map((q) =>
              q.localId === queued.localId
                ? { ...q, status: "done", progressBytes: queued.file.size }
                : q,
            ),
          );
        } catch (err) {
          if (err instanceof DOMException && err.name === "AbortError") {
            await abortUpload(appToken, up.upload_id).catch(() => undefined);
            setQueuedFiles((prev) =>
              prev.map((q) =>
                q.localId === queued.localId ? { ...q, status: "aborted" } : q,
              ),
            );
            throw err;
          }
          const msg = err instanceof Error ? err.message : "Upload failed";
          await abortUpload(appToken, up.upload_id).catch(() => undefined);
          setQueuedFiles((prev) =>
            prev.map((q) =>
              q.localId === queued.localId
                ? { ...q, status: "error", error: msg }
                : q,
            ),
          );
          setUploadError(msg);
        }
      }

      if (createdSources.length > 0) {
        onSourcesAdded(createdSources);
      }
      if (createdSources.length === pending.length) {
        setQueuedFiles([]);
        onClose();
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setUploadError("Upload cancelled.");
      } else {
        setUploadError(err instanceof Error ? err.message : "Failed to initialize upload");
      }
    } finally {
      abortRef.current = null;
      setUploading(false);
    }
  };

  const handleSubmitUrl = async (e: FormEvent) => {
    e.preventDefault();
    if (!notebookId || !appToken) {
      setDirectError("Select a notebook and set APP_TOKEN in Settings first.");
      return;
    }
    const trimmed = urlValue.trim();
    if (!trimmed) return;
    setSubmittingDirect(true);
    setDirectError(null);
    try {
      const created = await createDirectSource(appToken, notebookId, {
        type: urlKind,
        url: trimmed,
        title: urlTitle.trim() || undefined,
      });
      onSourcesAdded([created]);
      setUrlValue("");
      setUrlTitle("");
      onClose();
    } catch (err) {
      setDirectError(err instanceof Error ? err.message : "Failed to add URL source");
    } finally {
      setSubmittingDirect(false);
    }
  };

  const handleSubmitText = async (e: FormEvent) => {
    e.preventDefault();
    if (!notebookId || !appToken) {
      setDirectError("Select a notebook and set APP_TOKEN in Settings first.");
      return;
    }
    const text = directContent.trim();
    if (!text) return;
    setSubmittingDirect(true);
    setDirectError(null);
    try {
      const created = await createDirectSource(appToken, notebookId, {
        type: directType,
        title: directTitle.trim() || undefined,
        content: text,
      });
      onSourcesAdded([created]);
      setDirectTitle("");
      setDirectContent("");
      onClose();
    } catch (err) {
      setDirectError(err instanceof Error ? err.message : "Failed to save source");
    } finally {
      setSubmittingDirect(false);
    }
  };

  const handleDialogClose = () => {
    if (uploading) {
      abortRef.current?.abort();
    }
    const dialog = dialogRef.current;
    if (dialog) dialog.returnValue = "";
    onClose();
  };

  return (
    <dialog
      ref={dialogRef}
      closedby="any"
      aria-labelledby="add-source-title"
      onClose={handleDialogClose}
      className="w-full max-w-xl rounded-2xl border border-[#383630] bg-[#1f1e1b] p-0 text-[#ecebe6] shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-[#2f2e29] px-5 py-4">
        <div>
          <h1 id="add-source-title" className="text-base font-semibold">
            Add Sources
          </h1>
          <p className="mt-0.5 text-xs text-[#9c998f]">
            Upload files to Cloudflare R2 (≤1 GB/session) or attach web URLs and notes
          </p>
        </div>
        <button
          type="button"
          onClick={handleDialogClose}
          aria-label="Close add sources"
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-[#9c998f] hover:bg-[#282723] hover:text-[#ecebe6]"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <div
        role="tablist"
        aria-label="Source intake modes"
        className="flex border-b border-[#2f2e29] px-5 pt-2"
      >
        {(
          [
            { id: "files", label: "Upload Files", icon: UploadCloud },
            { id: "url", label: "Paste URL", icon: Globe },
            { id: "text", label: "Text / Note", icon: StickyNote },
          ] as const
        ).map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            onClick={() => setTab(id)}
            className={`workspace-tab inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium transition-colors ${
              tab === id ? "text-[#ecebe6]" : "text-[#9c998f] hover:text-[#ecebe6]"
            }`}
          >
            <Icon className="h-3.5 w-3.5" aria-hidden="true" />
            {label}
          </button>
        ))}
      </div>

      <div className="p-5">
        {tab === "files" ? (
          <div className="space-y-4">
            <div className="rounded-xl border border-[#d97757]/35 bg-[#d97757]/10 p-3 text-xs text-[#ecebe6]">
              <div className="flex items-start gap-2.5">
                <ShieldAlert
                  className="mt-0.5 h-4 w-4 shrink-0 text-[#d97757]"
                  aria-hidden="true"
                />
                <p>
                  Free AI APIs may log or train on content. Don&apos;t add private
                  documents.
                </p>
              </div>
            </div>

            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={handleDrop}
              className={`flex flex-col items-center justify-center rounded-xl border border-dashed p-6 text-center transition-colors ${
                dragging
                  ? "border-[#d97757] bg-[#d97757]/10"
                  : "border-[#383630] bg-[#141413]/70"
              }`}
            >
              <UploadCloud
                className="mb-2 h-7 w-7 text-[#d97757]"
                aria-hidden="true"
              />
              <p className="text-xs font-medium text-[#ecebe6]">
                Drag and drop PDF, DOCX, PPTX, EPUB, Audio, or Repo Zip
              </p>
              <p className="mt-1 text-[11px] text-[#9c998f]">
                Direct browser-to-R2 multipart upload · Max 1 GB per session
              </p>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="hidden"
                accept=".pdf,.docx,.pptx,.epub,.mp3,.wav,.m4a,.ogg,.flac,.zip"
                onChange={(e) => {
                  addPickedFiles(e.target.files);
                  e.target.value = "";
                }}
              />
              <button
                type="button"
                disabled={uploading}
                onClick={() => fileInputRef.current?.click()}
                className="mt-3 rounded-lg border border-[#383630] bg-[#282723] px-3 py-1.5 text-xs font-medium text-[#ecebe6] hover:border-[#d97757]/60 disabled:opacity-50"
              >
                Choose files
              </button>
            </div>

            {queuedFiles.length > 0 ? (
              <div className="max-h-52 space-y-2 overflow-y-auto pr-1">
                {queuedFiles.map((item) => {
                  const pct =
                    item.file.size > 0
                      ? Math.min(
                          100,
                          Math.round((item.progressBytes / item.file.size) * 100),
                        )
                      : 0;
                  return (
                    <div
                      key={item.localId}
                      className="rounded-xl border border-[#2f2e29] bg-[#141413] p-2.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-2">
                          <FileText
                            className="h-3.5 w-3.5 shrink-0 text-[#d97757]"
                            aria-hidden="true"
                          />
                          <span className="truncate font-medium text-[#ecebe6]">
                            {item.file.name}
                          </span>
                          <span className="shrink-0 font-mono text-[10px] text-[#9c998f]">
                            {formatBytes(item.file.size)}
                          </span>
                        </div>
                        <div className="flex shrink-0 items-center gap-1.5">
                          <select
                            aria-label={`Source type for ${item.file.name}`}
                            disabled={uploading}
                            value={item.sourceType}
                            onChange={(e) => {
                              const nextType = e.target.value as BinarySourceType;
                              setQueuedFiles((prev) =>
                                prev.map((q) =>
                                  q.localId === item.localId
                                    ? { ...q, sourceType: nextType }
                                    : q,
                                ),
                              );
                            }}
                            className="rounded border border-[#383630] bg-[#1f1e1b] px-1.5 py-0.5 font-mono text-[10px] text-[#ecebe6]"
                          >
                            <option value="pdf">pdf</option>
                            <option value="docx">docx</option>
                            <option value="pptx">pptx</option>
                            <option value="epub">epub</option>
                            <option value="audio">audio</option>
                            <option value="repo">repo zip</option>
                          </select>
                          {!uploading ? (
                            <button
                              type="button"
                              aria-label={`Remove ${item.file.name}`}
                              onClick={() =>
                                setQueuedFiles((prev) =>
                                  prev.filter((q) => q.localId !== item.localId),
                                )
                              }
                              className="inline-flex h-6 w-6 items-center justify-center rounded text-[#9c998f] hover:text-rose-300"
                            >
                              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                            </button>
                          ) : null}
                        </div>
                      </div>
                      <div className="mt-2 flex items-center gap-2">
                        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[#282723]">
                          <div
                            className="h-full bg-[#d97757] transition-all"
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                        <span className="w-16 text-right font-mono text-[10px] text-[#9c998f]">
                          {item.status === "done" ? "queued" : `${pct}%`}
                        </span>
                      </div>
                      {item.error ? (
                        <p className="mt-1 text-[11px] text-rose-300">{item.error}</p>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            ) : null}

            {uploadError ? (
              <p className="text-xs text-rose-300">{uploadError}</p>
            ) : null}

            <div className="flex items-center justify-between border-t border-[#2f2e29] pt-4">
              <span className="font-mono text-[11px] text-[#9c998f]">
                Batch: {formatBytes(totalQueuedBytes)} / 1.00 GB
              </span>
              <div className="flex gap-2">
                {uploading ? (
                  <button
                    type="button"
                    onClick={() => abortRef.current?.abort()}
                    className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200"
                  >
                    Abort
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={handleDialogClose}
                    className="rounded-lg border border-[#383630] px-3 py-1.5 text-xs text-[#9c998f] hover:text-[#ecebe6]"
                  >
                    Cancel
                  </button>
                )}
                <button
                  type="button"
                  disabled={uploading || queuedFiles.length === 0}
                  onClick={() => void handleStartUpload()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#d97757] px-3.5 py-1.5 text-xs font-semibold text-[#141413] disabled:opacity-50"
                >
                  {uploading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : null}
                  {uploading ? "Uploading…" : "Upload to R2"}
                </button>
              </div>
            </div>
          </div>
        ) : tab === "url" ? (
          <form onSubmit={(e) => void handleSubmitUrl(e)} className="space-y-4">
            <div className="flex items-center gap-1.5" role="group" aria-label="URL source kind">
              {(
                [
                  { id: "url", label: "Web Page" },
                  { id: "youtube", label: "YouTube" },
                  { id: "repo", label: "Git Repo" },
                ] as const
              ).map((kind) => (
                <button
                  key={kind.id}
                  type="button"
                  aria-pressed={urlKind === kind.id}
                  onClick={() => setUrlKind(kind.id)}
                  className={
                    urlKind === kind.id
                      ? "rounded-lg border border-[#d97757]/60 bg-[#d97757]/15 px-3 py-1 text-xs font-medium text-[#d97757]"
                      : "rounded-lg border border-[#383630] bg-[#141413] px-3 py-1 text-xs text-[#9c998f] hover:text-[#ecebe6]"
                  }
                >
                  {kind.label}
                </button>
              ))}
            </div>

            <div>
              <label
                htmlFor="source-url-input"
                className="mb-1.5 block text-xs font-medium text-[#9c998f]"
              >
                {urlKind === "youtube"
                  ? "YouTube Video URL (captions extracted; upload audio if IP-blocked)"
                  : urlKind === "repo"
                    ? "Public Git Repository URL (shallow-cloned read-only, SSRF-protected)"
                    : "Web Page URL (fetched via Jina Reader, SSRF-protected)"}
              </label>
              <input
                id="source-url-input"
                type="url"
                required
                autoFocus
                value={urlValue}
                onChange={(e) => setUrlValue(e.target.value)}
                placeholder={
                  urlKind === "youtube"
                    ? "https://www.youtube.com/watch?v=..."
                    : urlKind === "repo"
                      ? "https://github.com/owner/repo"
                      : "https://example.com/article"
                }
                className="w-full rounded-lg border border-[#383630] bg-[#141413] px-3 py-2 text-sm text-[#ecebe6] placeholder:text-[#6f6c63]"
              />
            </div>
            <div>
              <label
                htmlFor="source-url-title"
                className="mb-1.5 block text-xs font-medium text-[#9c998f]"
              >
                Title (optional)
              </label>
              <input
                id="source-url-title"
                type="text"
                value={urlTitle}
                onChange={(e) => setUrlTitle(e.target.value)}
                placeholder="Auto-detected from page if left blank"
                className="w-full rounded-lg border border-[#383630] bg-[#141413] px-3 py-2 text-sm text-[#ecebe6] placeholder:text-[#6f6c63]"
              />
            </div>
            {directError ? (
              <p className="text-xs text-rose-300">{directError}</p>
            ) : null}
            <div className="flex justify-end gap-2 border-t border-[#2f2e29] pt-4">
              <button
                type="button"
                onClick={handleDialogClose}
                className="rounded-lg border border-[#383630] px-3 py-1.5 text-xs text-[#9c998f]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submittingDirect || !urlValue.trim()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#d97757] px-3.5 py-1.5 text-xs font-semibold text-[#141413] disabled:opacity-50"
              >
                  {submittingDirect ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : null}
                  {urlKind === "youtube"
                    ? "Add YouTube"
                    : urlKind === "repo"
                      ? "Clone Repo"
                      : "Add URL"}
                </button>
            </div>
          </form>
        ) : (
          <form onSubmit={(e) => void handleSubmitText(e)} className="space-y-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <label
                  htmlFor="direct-type-select"
                  className="mb-1.5 block text-xs font-medium text-[#9c998f]"
                >
                  Kind
                </label>
                <select
                  id="direct-type-select"
                  value={directType}
                  onChange={(e) => setDirectType(e.target.value as "text" | "note")}
                  className="w-full rounded-lg border border-[#383630] bg-[#141413] px-3 py-2 text-sm text-[#ecebe6]"
                >
                  <option value="text">Pasted Text</option>
                  <option value="note">Note</option>
                </select>
              </div>
              <div className="sm:col-span-2">
                <label
                  htmlFor="direct-title-input"
                  className="mb-1.5 block text-xs font-medium text-[#9c998f]"
                >
                  Title
                </label>
                <input
                  id="direct-title-input"
                  type="text"
                  autoFocus
                  value={directTitle}
                  onChange={(e) => setDirectTitle(e.target.value)}
                  placeholder={directType === "note" ? "Research Note" : "Pasted Excerpt"}
                  className="w-full rounded-lg border border-[#383630] bg-[#141413] px-3 py-2 text-sm text-[#ecebe6] placeholder:text-[#6f6c63]"
                />
              </div>
            </div>
            <div>
              <label
                htmlFor="direct-content-input"
                className="mb-1.5 block text-xs font-medium text-[#9c998f]"
              >
                Content
              </label>
              <textarea
                id="direct-content-input"
                required
                rows={6}
                value={directContent}
                onChange={(e) => setDirectContent(e.target.value)}
                placeholder="Paste research notes, transcripts, or plain text…"
                className="w-full rounded-lg border border-[#383630] bg-[#141413] p-3 text-sm text-[#ecebe6] placeholder:text-[#6f6c63]"
              />
            </div>
            {directError ? (
              <p className="text-xs text-rose-300">{directError}</p>
            ) : null}
            <div className="flex justify-end gap-2 border-t border-[#2f2e29] pt-4">
              <button
                type="button"
                onClick={handleDialogClose}
                className="rounded-lg border border-[#383630] px-3 py-1.5 text-xs text-[#9c998f]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submittingDirect || !directContent.trim()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#d97757] px-3.5 py-1.5 text-xs font-semibold text-[#141413] disabled:opacity-50"
              >
                {submittingDirect ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : null}
                Save {directType === "note" ? "Note" : "Text"}
              </button>
            </div>
          </form>
        )}
      </div>
    </dialog>
  );
}
