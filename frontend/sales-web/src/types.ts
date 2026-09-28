// T2.1b — switched from PC components to finished consumer electronics.
// Old fields (socket, memory, tdp_watts, wattage, form_factor, scalar price/stock,
// warranty_months) are gone; the new shape mirrors the T2.1b product schema.

export interface Variant {
  variant_sku: string;
  storage?: string;
  color?: string;
  region?: string;
  price: number;
  stock_qty: number;
}

export interface ProductSpec {
  key: string;
  value: string;
  unit?: string;
  normalized_value?: string;
}

export interface ProductWarranty {
  months: number;
  type: 'ChinhHang' | 'NhapKhau';
  conditions_doc_id?: string;
}

export interface Product {
  id: string;
  name: string;
  slug: string;
  category_id: string;
  brand: string;
  sku: string;
  model_family: string;
  status: 'Active' | 'Discontinued';
  variants: Variant[];
  accessory_fits: string[];
  specs: ProductSpec[];
  short_desc?: string;
  description?: string;
  images: string[];
  thumbnail?: string;
  warranty?: ProductWarranty;
  is_featured: boolean;
  rating: number;
  review_count: number;
  created_at?: string;
}

export interface Category {
  id: string;
  name: string;
  slug: string;
  icon?: string;
  description?: string;
  product_count?: number;
}

// ---------------------------------------------------------------------------
// T4.1 — Assistant (UC-I01, UC-I02, UC-I06)
// ---------------------------------------------------------------------------

export type AssistantOutcome = 'OK' | 'NO_DATA' | 'FALLBACK' | 'CORRECTED';
export type AssistantMode = 'FULL_CONTEXT' | 'DOS_RAG' | 'FALLBACK';

export interface AssistantCitation {
  source_type: 'document' | 'product' | 'policy';
  source_id: string;
  version_no: number;
  snippet_ref?: string | null;
  excerpt?: string | null;
  title?: string | null;
  approved_at?: string | null;
  source_label?: string | null;
}

export interface CorrectedField {
  field: string;
  original_value: string;
  replaced_with: string | number;
  reason?: string;
}

export interface AssistantAskResponse {
  answer: string;
  citations: AssistantCitation[];
  context_build_id: string;
  message_id?: string | null;
  outcome: AssistantOutcome;
  mode: AssistantMode;
  snapshot_version: number;
  latency_ms: number;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  ttft_ms?: number | null;
  model_used?: string | null;
  warnings: string[];
  corrected_fields?: CorrectedField[] | null;
}

export interface AssistantCitationsResponse {
  message_id: string;
  citations: AssistantCitation[];
}

export interface FeedbackRequestBody {
  rating: 'up' | 'down';
  comment?: string;
}

export interface FeedbackResponse {
  ok: boolean;
  message_id: string;
}

// ---------------------------------------------------------------------------
// T4.4 — UC-C05: Context Viewer (Transparency Tool)
// ---------------------------------------------------------------------------

export interface ContextSegmentMeta {
  source_type: 'doc' | 'product' | 'policy' | 'fact';
  source_id: string;
  version_no: number | null;
  original_order_index: number;
  token_count: number;
  bm25_score?: number | null;
  title?: string | null;
}

export interface ContextBuildData {
  id: string;
  snapshot_version: number;
  mode: 'FULL_CONTEXT' | 'DOS_RAG' | 'NO_DATA';
  token_budget: number;
  tokens_used: number;
  segments: ContextSegmentMeta[];
  build_latency_ms: number;
  created_at: string;
  query: string;
  F_size: number;
  R_size: number;
  P_size: number;
  D_size: number;
  /** Full prompt string actually sent to the LLM. */
  C: string;
  /**
   * T5.7 — the system half, exactly as delivered to the LLM.
   * `null` on records written before T5.7; treat as "not recorded".
   */
  system_prompt: string | null;
  /**
   * T5.7 — the user half: retrieved data (D/R/P/F) + question.
   * `null` on records written before T5.7.
   */
  user_prompt: string | null;
  /** T5.7 — tokens in the system half. `tokens_used` is the sum. */
  system_tokens: number;
  /** T5.7 — tokens in the user half. */
  user_tokens: number;
}

// ---------------------------------------------------------------------------
// T5.1 — History (UC-L01) and Trace (UC-L02)
// ---------------------------------------------------------------------------

export interface MessageListItem {
  message_id: string;
  user_id: string;
  username: string;
  user_role: string;
  query: string | null;
  content: string | null;
  outcome: AssistantOutcome | null;
  mode: AssistantMode | null;
  snapshot_version: number | null;
  latency_ms: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  ttft_ms: number | null;
  has_citations: boolean;
  has_feedback: boolean;
  feedback_rating: 'up' | 'down' | null;
  created_at: string | null;
}

export interface MessageListResponse {
  items: MessageListItem[];
  total: number;
}

export interface TracePolicySnapshot {
  policy_id: string;
  version_no: number;
  title: string;
  approved_at: string | null;
  tiers: Array<{
    min_qty: number;
    max_qty: number | null;
    percent: number;
  }>;
}

export interface TraceCitation {
  source_type: string;
  source_id: string;
  version_no: number | null;
  title: string | null;
  snippet: string | null;
  token_count: number | null;
}

export interface TraceResponse {
  message_id: string;
  conversation_id: string | null;
  user_id: string;
  username: string;
  query: string | null;
  content: string | null;
  outcome: AssistantOutcome | null;
  context_build_id: string | null;
  snapshot_version: number;
  snapshot_built_at: string | null;
  included_doc_versions: Array<{
    doc_id: string;
    version_id?: string;
    version_no: number;
    title: string;
    token_count?: number;
  }>;
  included_policy_versions: TracePolicySnapshot[];
  product_data_hash: string | null;
  mode: AssistantMode | null;
  token_budget: number | null;
  tokens_used: number | null;
  build_latency_ms: number | null;
  llm_latency_ms: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  citations: TraceCitation[];
}

