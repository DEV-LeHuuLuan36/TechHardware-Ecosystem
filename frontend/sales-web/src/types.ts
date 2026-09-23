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
}

