export type ErrorCode =
  | "unauthorized"
  | "not_found"
  | "bad_input"
  | "too_large"
  | "rate_limited";

export interface ApiErrorPayload {
  code: ErrorCode;
  message: string;
  retry_after?: number;
}

export interface Notebook {
  id: string;
  title: string;
  created_at: string;
}

export interface HealthPayload {
  status: string;
  service: string;
  phase: number;
  mongo?: "connected" | "unconfigured";
  chains?: {
    research?: string[];
    fast?: string[];
    studio?: string[];
  };
}
