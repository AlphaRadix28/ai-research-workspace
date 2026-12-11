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

export type BinarySourceType = "pdf" | "docx" | "pptx" | "epub" | "audio" | "repo";
export type DirectSourceType = "url" | "text" | "note" | "repo" | "youtube";
export type SourceStatus = "queued" | "processing" | "indexing" | "ready" | "error";

export interface SourceItem {
  id: string;
  notebook_id: string;
  type: string;
  title: string;
  url?: string | null;
  status: SourceStatus;
  error?: string | null;
  index_warning?: string | null;
  total_pages: number;
  processed_pages: number;
  last_processed_page: number;
  summary: string;
  key_topics: string[];
  created_at?: string | null;
}

export interface UploadInitFileSpec {
  filename: string;
  bytes: number;
  source_type: BinarySourceType;
}

export interface PresignedPart {
  part_number: number;
  url: string;
}

export interface UploadInitFile {
  upload_id: string;
  r2_key: string;
  filename: string;
  source_type: BinarySourceType;
  bytes: number;
  part_size_bytes: number;
  parts: PresignedPart[];
}

export interface UploadInitResponse {
  session_id: string;
  uploads: UploadInitFile[];
}

export interface CompletedPart {
  part_number: number;
  etag: string;
}

export interface UploadCompleteResponse {
  upload_id: string;
  source_id: string;
  job_id: string;
  status: SourceStatus;
  bytes: number;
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

export type ResearchMode = "research" | "optimised";
export type ToggleSource = "web" | "hn" | "se" | "arxiv" | "reddit";

export interface Citation {
  sid: string;
  source_type: string;
  title: string;
  url?: string | null;
  locator: Record<string, unknown>;
  text: string;
}

export interface TraceStep {
  step: string;
  status: "start" | "ok" | "warn" | "error";
  ms?: number;
  detail?: string;
}

export interface PlanPayload {
  queries: string[];
  sources: string[];
}

export interface ConsensusPayload {
  verdict: string;
  pros: string[];
  cons: string[];
  links: string[];
  item_count: number;
}

export interface ChatMessage {
  id: string;
  notebook_id: string;
  role: "user" | "assistant";
  mode?: ResearchMode | null;
  content: string;
  citations: Citation[];
  trace: TraceStep[];
  plan?: PlanPayload | null;
  consensus?: ConsensusPayload | null;
  model?: string | null;
  created_at: string;
}

export interface PageRangeSpec {
  source_id: string;
  from: number;
  to: number;
}

export interface MindMapNodeData {
  id: string;
  parent_id: string | null;
  label: string;
  summary: string;
  citations: string[];
}

export interface MindMapArtifactData {
  nodes: MindMapNodeData[];
}

export type ReportKind = "briefing" | "study_guide" | "faq";

export interface ReportArtifactData {
  title: string;
  markdown: string;
}

export interface FlashcardItem {
  front: string;
  back: string;
  citation: string;
}

export interface FlashcardsArtifactData {
  cards: FlashcardItem[];
}

export interface QuizQuestionItem {
  question: string;
  options: string[];
  answer_index: number;
  explanation: string;
  citation: string;
}

export interface QuizArtifactData {
  questions: QuizQuestionItem[];
}

export interface TableRowData {
  cells: string[];
  citations: string[];
}

export interface TableArtifactData {
  columns: string[];
  rows: TableRowData[];
}

export interface DisagreementItemData {
  claim: string;
  side_a: string;
  cites_a: string[];
  side_b: string;
  cites_b: string[];
}

export interface DisagreementArtifactData {
  items: DisagreementItemData[];
}

export interface TimelineEventData {
  date: string;
  event: string;
  citation: string;
}

export interface TimelineArtifactData {
  events: TimelineEventData[];
}

export interface AudioTurnData {
  speaker: "A" | "B";
  text: string;
}

export interface AudioArtifactData {
  turns: AudioTurnData[];
}

export interface SlideItemData {
  title: string;
  bullets: string[];
  notes: string;
  citations: string[];
}

export interface SlidesArtifactData {
  slides: SlideItemData[];
}

export interface StudioArtifact<TData = unknown> {
  id: string;
  notebook_id: string;
  type: string;
  cache_key: string;
  data: TData;
  citations: Citation[];
  created_at: string;
}
