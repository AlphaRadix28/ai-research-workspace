import type { ApiErrorPayload, ErrorCode, HealthPayload, Notebook } from "./types";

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
