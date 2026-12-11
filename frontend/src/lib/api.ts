import type {
  ApiErrorPayload,
  ChatMessage,
  Citation,
  CompletedPart,
  DirectSourceType,
  ErrorCode,
  HealthPayload,
  Notebook,
  PageRangeSpec,
  PlanPayload,
  ResearchMode,
  SourceItem,
  StudioArtifact,
  ToggleSource,
  TraceStep,
  UploadCompleteResponse,
  UploadInitFileSpec,
  UploadInitResponse,
} from "./types";

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.toString().replace(/\/+$/, "") ||
  "http://localhost:8000";

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: ErrorCode | "network";
  readonly retryAfter?: number;

  constructor(
    status: number,
    code: ErrorCode | "network",
    message: string,
    retryAfter?: number,
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

async function apiRequest<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "DELETE";
    token?: string;
    body?: unknown;
    signal?: AbortSignal;
  } = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.token) {
    headers.Authorization = `Bearer ${options.token}`;
  }
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiClientError(
      0,
      "network",
      err instanceof Error ? err.message : "Network error",
    );
  }

  if (!response.ok) {
    let parsed: Partial<ApiErrorPayload> = {};
    try {
      parsed = (await response.json()) as Partial<ApiErrorPayload>;
    } catch {
      // keep empty fallback
    }
    throw new ApiClientError(
      response.status,
      parsed.code ?? (response.status === 401 ? "unauthorized" : "bad_input"),
      parsed.message ?? `Request failed with HTTP ${response.status}`,
      parsed.retry_after,
    );
  }

  return (await response.json()) as T;
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthPayload> {
  return apiRequest<HealthPayload>("/health", { signal });
}

export async function fetchNotebooks(
  token: string,
  signal?: AbortSignal,
): Promise<Notebook[]> {
  const data = await apiRequest<{ notebooks: Notebook[] }>("/notebooks", {
    token,
    signal,
  });
  return data.notebooks;
}

export async function createNotebook(
  token: string,
  title: string,
): Promise<Notebook> {
  return apiRequest<Notebook>("/notebooks", {
    method: "POST",
    token,
    body: { title },
  });
}

export async function deleteNotebook(
  token: string,
  notebookId: string,
): Promise<void> {
  await apiRequest<{ deleted: boolean }>(`/notebooks/${encodeURIComponent(notebookId)}`, {
    method: "DELETE",
    token,
  });
}

export async function fetchSources(
  token: string,
  notebookId: string,
  signal?: AbortSignal,
): Promise<SourceItem[]> {
  const data = await apiRequest<{ sources: SourceItem[] }>(
    `/notebooks/${encodeURIComponent(notebookId)}/sources`,
    { token, signal },
  );
  return data.sources;
}

export async function createDirectSource(
  token: string,
  notebookId: string,
  payload: {
    type: DirectSourceType;
    title?: string;
    url?: string;
    content?: string;
  },
): Promise<SourceItem> {
  return apiRequest<SourceItem>(
    `/notebooks/${encodeURIComponent(notebookId)}/sources`,
    {
      method: "POST",
      token,
      body: payload,
    },
  );
}

export async function deleteSource(token: string, sourceId: string): Promise<void> {
  await apiRequest<{ deleted: boolean }>(`/sources/${encodeURIComponent(sourceId)}`, {
    method: "DELETE",
    token,
  });
}

export async function retrySource(token: string, sourceId: string): Promise<SourceItem> {
  return apiRequest<SourceItem>(`/sources/${encodeURIComponent(sourceId)}/retry`, {
    method: "POST",
    token,
  });
}

export async function initUploads(
  token: string,
  notebookId: string,
  sessionId: string,
  files: UploadInitFileSpec[],
  signal?: AbortSignal,
): Promise<UploadInitResponse> {
  return apiRequest<UploadInitResponse>(
    `/notebooks/${encodeURIComponent(notebookId)}/uploads/init`,
    {
      method: "POST",
      token,
      body: { session_id: sessionId, files },
      signal,
    },
  );
}

export async function completeUpload(
  token: string,
  uploadId: string,
  parts: CompletedPart[],
): Promise<UploadCompleteResponse> {
  return apiRequest<UploadCompleteResponse>(
    `/uploads/${encodeURIComponent(uploadId)}/complete`,
    {
      method: "POST",
      token,
      body: { parts },
    },
  );
}

export async function abortUpload(token: string, uploadId: string): Promise<void> {
  await apiRequest<{ aborted: boolean }>(`/uploads/${encodeURIComponent(uploadId)}/abort`, {
    method: "POST",
    token,
  });
}

export function uploadPartToR2(
  presignedUrl: string,
  chunk: Blob,
  onProgress: (loadedBytes: number) => void,
  signal?: AbortSignal,
): Promise<string> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }

    const xhr = new XMLHttpRequest();
    xhr.open("PUT", presignedUrl);

    const onAbort = () => {
      xhr.abort();
    };
    signal?.addEventListener("abort", onAbort, { once: true });

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        onProgress(event.loaded);
      }
    };

    xhr.onload = () => {
      signal?.removeEventListener("abort", onAbort);
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(new Error(`R2 part upload failed with HTTP ${xhr.status}`));
        return;
      }
      const etag = xhr.getResponseHeader("ETag") || xhr.getResponseHeader("etag");
      if (!etag) {
        reject(
          new Error(
            "Missing ETag header from R2. Check bucket CORS ExposeHeaders includes ETag.",
          ),
        );
        return;
      }
      resolve(etag);
    };

    xhr.onerror = () => {
      signal?.removeEventListener("abort", onAbort);
      reject(new Error("Network error uploading part to R2."));
    };

    xhr.onabort = () => {
      signal?.removeEventListener("abort", onAbort);
      reject(new DOMException("Aborted", "AbortError"));
    };

    // Send raw Blob with no extra Content-Type header to match R2 s3v4 signature
    xhr.send(chunk);
  });
}

export async function fetchMessages(
  token: string,
  notebookId: string,
  signal?: AbortSignal,
): Promise<ChatMessage[]> {
  const data = await apiRequest<{ messages: ChatMessage[] }>(
    `/notebooks/${encodeURIComponent(notebookId)}/messages`,
    { token, signal },
  );
  return data.messages;
}

export async function planResearch(
  token: string,
  notebookId: string,
  payload: { question: string; toggles: ToggleSource[] },
  signal?: AbortSignal,
): Promise<PlanPayload> {
  return apiRequest<PlanPayload>(
    `/notebooks/${encodeURIComponent(notebookId)}/plan`,
    {
      method: "POST",
      token,
      body: payload,
      signal,
    },
  );
}

export async function fetchArtifacts(
  token: string,
  notebookId: string,
  type?: string,
  signal?: AbortSignal,
): Promise<StudioArtifact[]> {
  const query = type ? `?type=${encodeURIComponent(type)}` : "";
  const data = await apiRequest<{ artifacts: StudioArtifact[] }>(
    `/notebooks/${encodeURIComponent(notebookId)}/artifacts${query}`,
    { token, signal },
  );
  return data.artifacts;
}

export async function generateMindMap(
  token: string,
  notebookId: string,
  payload: {
    source_ids: string[];
    page_ranges?: PageRangeSpec[];
    instruction?: string;
  },
  signal?: AbortSignal,
): Promise<StudioArtifact> {
  return apiRequest<StudioArtifact>(
    `/notebooks/${encodeURIComponent(notebookId)}/studio/mindmap`,
    {
      method: "POST",
      token,
      body: payload,
      signal,
    },
  );
}

export type ResearchSseEvent =
  | { event: "trace"; data: TraceStep }
  | { event: "sources"; data: Citation[] }
  | { event: "token"; data: { text: string } }
  | { event: "plan"; data: PlanPayload }
  | { event: "done"; data: { message_id: string; model: string } }
  | { event: "error"; data: ApiErrorPayload };

function parseSseBlock(block: string): ResearchSseEvent | null {
  let eventName = "message";
  const dataLines: string[] = [];

  for (const rawLine of block.split("\n")) {
    if (!rawLine || rawLine.startsWith(":")) {
      continue;
    }
    const colonIdx = rawLine.indexOf(":");
    const field = colonIdx === -1 ? rawLine : rawLine.slice(0, colonIdx);
    let value = colonIdx === -1 ? "" : rawLine.slice(colonIdx + 1);
    if (value.startsWith(" ")) {
      value = value.slice(1);
    }
    if (field === "event") {
      eventName = value.trim();
    } else if (field === "data") {
      dataLines.push(value);
    }
  }

  if (dataLines.length === 0) {
    return null;
  }

  const rawData = dataLines.join("\n");
  try {
    const parsed = JSON.parse(rawData) as unknown;
    switch (eventName) {
      case "trace":
        return { event: "trace", data: parsed as TraceStep };
      case "sources":
        return { event: "sources", data: parsed as Citation[] };
      case "token":
        return { event: "token", data: parsed as { text: string } };
      case "plan":
        return { event: "plan", data: parsed as PlanPayload };
      case "done":
        return { event: "done", data: parsed as { message_id: string; model: string } };
      case "error":
        return { event: "error", data: parsed as ApiErrorPayload };
      default:
        return null;
    }
  } catch {
    return null;
  }
}

export async function streamResearch(
  token: string,
  notebookId: string,
  payload: {
    question: string;
    mode: ResearchMode;
    source_ids: string[];
    toggles: ToggleSource[];
    plan?: PlanPayload;
  },
  onEvent: (event: ResearchSseEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(
      `${API_BASE_URL}/notebooks/${encodeURIComponent(notebookId)}/research`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          Accept: "text/event-stream",
        },
        body: JSON.stringify(payload),
        signal,
      },
    );
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiClientError(
      0,
      "network",
      err instanceof Error ? err.message : "Network error starting research stream",
    );
  }

  if (!response.ok) {
    let parsed: Partial<ApiErrorPayload> = {};
    try {
      parsed = (await response.json()) as Partial<ApiErrorPayload>;
    } catch {
      // keep HTTP status fallback
    }
    throw new ApiClientError(
      response.status,
      parsed.code ?? (response.status === 401 ? "unauthorized" : "bad_input"),
      parsed.message ?? `Research request failed with HTTP ${response.status}`,
      parsed.retry_after,
    );
  }

  if (!response.body) {
    throw new ApiClientError(500, "bad_input", "Missing SSE response body.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (value) {
        buffer += decoder.decode(value, { stream: !done });
        // Normalize CRLF -> LF per SSE spec
        buffer = buffer.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
        let sepIdx = buffer.indexOf("\n\n");
        while (sepIdx !== -1) {
          const frame = buffer.slice(0, sepIdx);
          buffer = buffer.slice(sepIdx + 2);
          const ev = parseSseBlock(frame);
          if (ev) {
            onEvent(ev);
          }
          sepIdx = buffer.indexOf("\n\n");
        }
      }
      if (done) {
        buffer += decoder.decode();
        buffer = buffer.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
        if (buffer) {
          const ev = parseSseBlock(buffer);
          if (ev) {
            onEvent(ev);
          }
        }
        break;
      }
    }
  } finally {
    reader.releaseLock();
  }
}
