// Type aliases shared by the Admin pages (history, trace). Kept
// narrow on purpose — the Admin portal only renders a subset of the
// assistant message shape, and the Sales portal owns the full
// typing.

export type AssistantOutcome =
  | 'OK'
  | 'NO_DATA'
  | 'FALLBACK'
  | 'CORRECTED'
  | 'NEEDS_CLARIFICATION';

export interface MessageListItem {
  message_id: string;
  user_id: string;
  username: string;
  user_role: string;
  query?: string | null;
  content?: string | null;
  outcome?: AssistantOutcome | string | null;
  mode?: string | null;
  snapshot_version?: number | null;
  has_citations: boolean;
  has_feedback: boolean;
  feedback_rating?: 'up' | 'down' | null;
  created_at?: string | null;
}

export interface MessageListResponse {
  items: MessageListItem[];
  total: number;
}

export interface TracePolicySnapshot {
  policy_id: string;
  version_no: number;
  title: string;
  approved_at?: string | null;
  tiers: Array<Record<string, unknown>>;
}

export interface TraceResponse {
  message_id: string;
  conversation_id?: string | null;
  user_id: string;
  username: string;
  query?: string | null;
  content?: string | null;
  outcome?: string | null;
  context_build_id?: string | null;
  snapshot_version: number;
  snapshot_built_at?: string | null;
  included_doc_versions: Array<Record<string, unknown>>;
  included_policy_versions: TracePolicySnapshot[];
  product_data_hash?: string | null;
  mode?: string | null;
  token_budget?: number | null;
  tokens_used?: number | null;
  build_latency_ms?: number | null;
  llm_latency_ms?: number | null;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  citations: Array<{
    source_type: string;
    source_id: string;
    version_no?: number | null;
    title?: string | null;
    snippet?: string | null;
    token_count?: number | null;
  }>;
}
