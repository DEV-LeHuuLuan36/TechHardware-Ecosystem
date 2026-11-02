import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  Check,
  Check as CheckIconData,
  ChevronDown,
  ChevronUp,
  ClipboardCopy,
  Eye,
  Loader2,
  PencilLine,
  Save,
  Search,
  Send,
  Settings2,
  Square,
  ThumbsDown,
  ThumbsUp,
  X,
} from 'lucide-react';
import { MorphIcon } from 'morphicons/react';
import {
  Check as CheckIconNode,
  ClipboardCopy as ClipboardCopyNode,
  Send as SendIconNode,
  Square as SquareIconNode,
} from 'lucide';

const SendIcon = SendIconNode;
const SquareIcon = SquareIconNode;
const CopyIcon = ClipboardCopyNode;
const CopiedIcon = CheckIconNode;
import { useLocation, useNavigate } from 'react-router-dom';
import { assistantAPI, contentAPI, getErrorMessage, getRetryAfterSeconds, historyAPI, marketingAPI } from '../services/api';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import type {
  AssistantAskResponse,
  AssistantCitation,
} from '../types';
import { CitationPanel } from '../components/CitationPanel';
import { ContextViewer } from '../components/ContextViewer';
import { NoDataBanner } from '../components/ModeBadge';
import FunctionMenu, {
  type AssistantFunction,
  type ContentTone,
} from '../components/FunctionMenu';
import {
  RUN_SLOT_KEYS,
  runStore,
  AssistantChatRequest,
  AssistantChatResult,
  ContentConsultRequest,
  ContentConsultResult,
  MarketingConsultRequest,
  MarketingConsultResult,
} from '../context/RunStore/store';
import { useRunSlot, useRunActions } from '../context/RunStore/useRunStore';
import { useTypewriterQueue } from '../hooks/useTypewriterQueue';

type ChatTurn =
  | {
      kind: 'qa';
      role: 'user' | 'assistant';
      content: string;
      data?: AssistantAskResponse;
      feedback?: 'up' | 'down' | 'sending' | 'failed' | null;
      citations?: AssistantCitation[];
      /** Mongo message id, present on restored assistant turns so the
       *  feedback buttons still target the right answer. */
      message_id?: string | null;
      /** Branch B progressive display: full verified text, visible prefix. */
      progressiveFull?: string | null;
      progressiveShown?: number;
      progressiveDone?: boolean;
      /** True while the smooth typewriter queue owns this turn. Drives the
       *  Dừng / Hiện toàn bộ controls even before any text arrives. */
      typewriterActive?: boolean;
      /** Set when the operator stops the turn mid-reveal; forces plain-text. */
      typewriterStopped?: boolean;
      /** True only after a normal finish (network done, queue drained). */
      markdownReady?: boolean;
    }
  | {
      kind: 'content' | 'marketing';
      role: 'user' | 'assistant';
      content: string;
      draftId: string;
      contentGenerated: string;
      contentFinal: string;
      /** Snapshot of the approved text when editing started, so cancelling
       *  restores it instead of the unverified content_generated. */
      contentApproved?: string;
      /** Tone the draft was written in, restored after a reload. */
      draftTone?: string | null;
      contentType?: ContentType;
      specWarnings?: string[];
      isEditing?: boolean;
      isSaving?: boolean;
      saveError?: string | null;
      data?: AssistantAskResponse;
      feedback?: 'up' | 'down' | 'sending' | 'failed' | null;
      citations?: AssistantCitation[];
    };

type ContentType =
  | 'customer_reply'
  | 'quote_email'
  | 'cskh_script'
  | 'marketing_post'
  | 'marketing_description';

/** Marketing is one full-post function; the server picks the exact
 *  shape (title + intro + benefits + CTA) from the request and the
 *  verified data. There is no client-side sub-type any more. */
const MARKETING_POST_TYPE = 'marketing_post' as const;

/** The reply function sends this safe default and lets the backend
 *  decide reply / bulk quote / CSKH script from the message. */
const CUSTOMER_REPLY_TYPE = 'customer_reply' as const;

/** Session-scoped pointer to the conversation this tab is in, so a
 *  reload or a revisit reopens the same thread. "New conversation"
 *  clears it. */
const ACTIVE_CONVERSATION_KEY = 'th_active_conversation';

/** The three voices both drafting functions share. */
const TONE_OPTIONS: Array<{ value: ContentTone; labelKey: string }> = [
  { value: 'friendly', labelKey: 'assistant.toneFriendly' },
  { value: 'formal', labelKey: 'assistant.toneFormal' },
  { value: 'concise', labelKey: 'assistant.toneConcise' },
];

function toneLabelKey(tone: ContentTone): string {
  return TONE_OPTIONS.find((o) => o.value === tone)?.labelKey ?? 'assistant.toneFriendly';
}

function parseModeFromUrl(value: string | null): AssistantFunction {
  if (value === 'content') return 'content';
  if (value === 'marketing') return 'marketing';
  return 'qa';
}

function isContentMarketingTurn(turn: ChatTurn): turn is Extract<ChatTurn, { kind: 'content' | 'marketing' }> {
  return turn.kind === 'content' || turn.kind === 'marketing';
}

/** Last article the backend actually produced for THIS function, used as
 *  the base for a revision. Restricted to the turn's own ``kind`` so a
 *  "Trả lời khách hàng" revision never picks up an unrelated marketing
 *  post, and vice versa. The approved/final text wins so the server
 *  edits exactly what the Sales sees and what "Sao chép" yields.
 *
 *  A refusal ("chưa hiểu rõ yêu cầu", "không có thông tin") carries no
 *  article worth editing, so it is skipped: otherwise one failed turn
 *  poisons the next request and the model keeps apologising instead of
 *  editing. */
function findLastArticle(turns: ChatTurn[], kind: 'content' | 'marketing'): string {
  const refusal = /(chưa hiểu (rõ )?yêu cầu|không có thông tin nào được cung cấp|chưa có thông tin)/i;
  for (let i = turns.length - 1; i >= 0; i -= 1) {
    const turn = turns[i];
    if (turn.kind !== kind || turn.role !== 'assistant') continue;
    const text = turn.contentApproved || turn.contentFinal || turn.contentGenerated || '';
    if (!text.trim() || refusal.test(text)) continue;
    return text;
  }
  return '';
}

/** One real catalogue product the Sales can confirm. Marketing uses this
 *  when the backend could not pick a single target from the message. */
interface MarketingProductOption {
  label: string;
  productId: string;
}

/**
 * True when ``draftId`` is a row that really exists in
 * ``generated_contents`` and can therefore be patched or rated.
 *
 * The Marketing greeting short-circuits in the backend and answers with
 * the sentinel id ``marketing_greeting`` instead of creating a draft
 * row. It is truthy, so a plain ``!draftId`` check would let the
 * thumbs-up call ``/content/consult/marketing_greeting/feedback`` and
 * take a 404. Anything without that prefix is treated as a real row.
 */
function hasPersistedDraft(draftId: string | undefined | null): boolean {
  return !!draftId && !draftId.startsWith('marketing_');
}

/**
 * True when a turn has a server-side row its rating can be stored on.
 *
 * QA ratings key off the persisted ``message_id``; content / marketing
 * ratings key off the draft row. Marketing prompt-only turns (greeting,
 * "which product?") satisfy neither, so the thumbs are hidden instead
 * of being rendered as a control that can only fail.
 */
function canRateTurn(turn: ChatTurn): boolean {
  if (turn.kind === 'qa') {
    return turn.role === 'assistant' && !!turn.data?.message_id;
  }
  return turn.role === 'assistant' && hasPersistedDraft(turn.draftId);
}

/**
 * Turn a Marketing product-resolution failure into a conversation turn.
 *
 * The server refuses to guess: an ambiguous mention comes back with the
 * real candidates so we ask the Sales to pick one, and a lookup outage
 * is reported as an error rather than as "no such product". Returns
 * `null` for every other failure so the normal error path runs.
 */
function readMarketingProductBlock(
  e: any,
  t: (key: string, fallback?: string) => string,
): { message: string; options: MarketingProductOption[] } | null {
  const status = e?.response?.status;
  // The backend wraps every error in the unified envelope, so the
  // marketing detail lives under ``error.detail`` — not directly
  // under ``data.detail``. Read both so a 422 from either shape
  // still reaches the candidate chips. A plain-string detail arrives
  // in ``error.message`` instead, so it is accepted here too —
  // otherwise that 422 is misread as a transport fault.
  const detail =
    e?.response?.data?.error?.detail ?? e?.response?.data?.detail;
  const reason =
    typeof detail === 'object' && detail !== null
      ? (detail as { reason?: string }).reason
      : typeof detail === 'string'
        ? detail
        : e?.response?.data?.error?.message;

  if (status === 503) {
    return {
      message: t('assistant.marketingProductLookupFailed'),
      options: [],
    };
  }
  if (status !== 422) return null;

  if (reason === 'marketing_product_not_found') {
    return { message: t('assistant.marketingProductNotFound'), options: [] };
  }
  if (reason === 'marketing_topic_required') {
    return { message: t('assistant.marketingTopicRequired'), options: [] };
  }
  if (reason !== 'marketing_product_ambiguous') return null;

  const raw = Array.isArray(
    typeof detail === 'object' && detail !== null
      ? (detail as { candidates?: unknown }).candidates
      : undefined,
  )
    ? ((detail as { candidates: unknown[] }).candidates as Array<{
        id?: string;
        name?: string;
        brand?: string;
        variant_label?: string | null;
        list_price?: number | null;
      }>)
    : [];
  const options: MarketingProductOption[] = raw
    .filter((c) => typeof c?.id === 'string' && c.id)
    .map((c) => ({
      label: [c.brand, c.name, c.variant_label].filter(Boolean).join(' · '),
      productId: c.id as string,
    }));
  return { message: t('assistant.marketingProductAmbiguous'), options };
}

/**
 * Convert light markdown to plain text so the copy action pastes cleanly.
 * Strips markers but keeps line breaks and link URLs for traceability.
 */
function markdownToPlainText(input: string): string {
  if (!input) return '';
  let s = input;
  s = s.replace(/`([^`]+)`/g, '$1');
  // Bold/italic markers (keep text content, drop the markers)
  s = s.replace(/\*\*([^*]+)\*\*/g, '$1');
  s = s.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, '$1$2');
  s = s.replace(/__([^_]+)__/g, '$1');
  s = s.replace(/(^|[^_])_([^_]+)_(?!_)/g, '$1$2');
  // Markdown links [label](url) -> label (url) - keep URL for traceability
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '$1 ($2)');
  // Headings at line start: "# ", "## " ...
  // Use [ \t] instead of \s so \n is not swallowed by the marker.
  s = s.replace(/^[ \t]{0,3}#{1,6}[ \t]+/gm, '');
  // Block quote prefix
  s = s.replace(/^[ \t]{0,3}>[ \t]?/gm, '');
  // Ordered/unordered list markers at line start, keep the content
  s = s.replace(/^[ \t]{0,3}(?:-|\*|\+|\d+\.)[ \t]+/gm, '');
  // Trim trailing spaces per line
  s = s
    .split('\n')
    .map((line) => line.replace(/[ \t]+$/g, ''))
    .join('\n');
  // Collapse 3+ blank lines to 2
  s = s.replace(/\n{3,}/g, '\n\n');
  return s.trim();
}

/**
 * Label for the concrete `content_type` the backend actually used.
 *
 * In "Customer reply" the Sales never picks the sub-type, so the badge
 * reflects what the SERVER inferred from the message (a bulk quote
 * becomes `quote_email`, a follow-up-care request becomes
 * `cskh_script`). That is the whole point of the badge: the Sales can
 * see what they got.
 */
function contentTypeLabelKey(t: ContentType): string {
  if (t === 'marketing_post') return 'assistant.typeMarketingPost';
  if (t === 'marketing_description') return 'assistant.typeMarketingDescription';
  if (t === 'quote_email') return 'assistant.typeQuoteEmail';
  if (t === 'cskh_script') return 'assistant.typeCskhScript';
  return 'assistant.typeCustomerReply';
}

const STREAM_RETRACTED_LABEL = 'Nội dung chưa được xác minh — không dùng để tư vấn';
const STREAM_REPLACEMENT_LABEL = 'Đáp án thay thế đã kiểm chứng';

// Render completed text with basic markdown styling without inner HTML.
function renderInline(text: string, base: string): React.ReactNode[] {
  const parts: React.ReactNode[] = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\(https?:\/\/[^)\s]+\))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let n = 0;
  const pushText = (s: string) => {
    if (s) parts.push(<React.Fragment key={`${base}-${n++}`}>{s}</React.Fragment>);
  };
  while ((m = re.exec(text)) !== null) {
    pushText(text.slice(last, m.index));
    const tok = m[0];
    const k = `${base}-${n++}`;
    if (tok.startsWith('`')) parts.push(<code key={k} className="rounded bg-th-surface-2 px-1">{tok.slice(1, -1)}</code>);
    else if (tok.startsWith('**')) parts.push(<strong key={k}>{tok.slice(2, -2)}</strong>);
    else if (tok.startsWith('*')) parts.push(<em key={k}>{tok.slice(1, -1)}</em>);
    else {
      const lm = /^\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)$/.exec(tok);
      if (lm) parts.push(<a key={k} href={lm[2]} target="_blank" rel="noreferrer" className="text-blue-300 underline">{lm[1]}</a>);
      else pushText(tok);
    }
    last = m.index + tok.length;
  }
  pushText(text.slice(last));
  return parts;
}

// Minimal block markdown for completed answers; memoized per content below.
function CompletedMarkdown({ text }: { text: string }) {
  const blocks = useMemo(() => {
    const lines = text.split('\n');
    const out: React.ReactNode[] = [];
    let list: string[] = [];
    let ordered = false;
    const flushList = (k: string) => {
      if (!list.length) return;
      const items = list.map((li, i) => <li key={`${k}-${i}`}>{renderInline(li, `${k}-${i}`)}</li>);
      out.push(ordered
        ? <ol key={k} className="list-decimal pl-5 space-y-0.5">{items}</ol>
        : <ul key={k} className="list-disc pl-5 space-y-0.5">{items}</ul>);
      list = [];
    };
    lines.forEach((line, i) => {
      const h = /^(#{1,3})\s+(.*)$/.exec(line.trim());
      const ul = /^[ \t]{0,3}[-*+][ \t]+(.*)$/.exec(line);
      const ol = /^[ \t]{0,3}\d+\.[ \t]+(.*)$/.exec(line);
      if (h) {
        flushList(`l${i}`);
        const lvl = h[1].length;
        const cls = lvl === 1 ? 'text-base font-semibold' : lvl === 2 ? 'text-[15px] font-semibold' : 'text-sm font-semibold';
        out.push(<div key={`h${i}`} className={cls}>{renderInline(h[2], `h${i}`)}</div>);
      } else if (ul || ol) {
        const wantOrdered = !!ol && !ul;
        if (list.length && wantOrdered !== ordered) flushList(`l${i}`);
        ordered = wantOrdered;
        list.push((ul?.[1] ?? ol?.[1] ?? ''));
      } else {
        flushList(`l${i}`);
        out.push(line ? <div key={`p${i}`}>{renderInline(line, `p${i}`)}</div> : <div key={`p${i}`} className="h-2" />);
      }
    });
    flushList('lend');
    return out;
  }, [text]);
  return <div className="whitespace-pre-wrap break-words text-[15px] leading-relaxed">{blocks}</div>;
}
const MemoCompletedMarkdown = React.memo(CompletedMarkdown);

// Split "prefix\n\n[retracted]\nnotice" into shown prefix and notice.
function splitConflictDisplay(content: string): { prefix: string; notice: string } {
  const marker = `[${STREAM_RETRACTED_LABEL}]`;
  const at = content.indexOf(marker);
  if (at < 0) return { prefix: content, notice: '' };
  return {
    prefix: content.slice(0, at).trim(),
    notice: content.slice(at + marker.length).trim(),
  };
}

// Copy uses the effective answer; retracted text never copies alone.
function conflictCopyText(content: string, replacement?: string | null): string {
  const cleanReplacement = (replacement || '').trim();
  if (cleanReplacement) return markdownToPlainText(cleanReplacement);
  const { prefix } = splitConflictDisplay(content);
  const cleanPrefix = markdownToPlainText(prefix || content);
  return `[${STREAM_RETRACTED_LABEL}]\n${cleanPrefix}`;
}

export const Assistant: React.FC = () => {
  const { t } = useTranslation();
  const { hasRole } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const search = location.search;

  const [mode, setMode] = useState<AssistantFunction>(() => {
    const params = new URLSearchParams(search);
    return parseModeFromUrl(params.get('mode'));
  });

  // Re-sync mode when the URL changes (footer links land on
  // /assistant?mode=content, header "new chat" adds ?new=<nonce>).
  useEffect(() => {
    const params = new URLSearchParams(search);
    const next = parseModeFromUrl(params.get('mode'));
    setMode((prev) => (prev === next ? prev : next));
  }, [search]);

  const [contentTone, setContentTone] = useState<ContentTone>('friendly');

  const [turns, setTurns] = useState<ChatTurn[]>([]);
  // Mirrors ``turns`` so async senders can read the current list without
  // re-creating their callback on every keystroke.
  const turnsRef = useRef<ChatTurn[]>(turns);
  useEffect(() => {
    turnsRef.current = turns;
  }, [turns]);
  const [input, setInput] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [viewerMessageId, setViewerMessageId] = useState<string | null>(null);
  const [suggestions, setSuggestions] = useState<string[] | null>(null);
  const [suggestionNonce, setSuggestionNonce] = useState(0);
  const [suggestionLoadFailed, setSuggestionLoadFailed] = useState<boolean>(false);
  const [catalogueProductCount, setCatalogueProductCount] = useState<number | null>(null);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [clarificationData, setClarificationData] = useState<NonNullable<AssistantAskResponse['needs_clarification']> | null>(null);
  const [clarCustomOpen, setClarCustomOpen] = useState(false);
  const [clarCustomText, setClarCustomText] = useState('');
  // A new clarification step invalidates the previous custom draft.
  useEffect(() => {
    setClarCustomOpen(false);
    setClarCustomText('');
  }, [(clarificationData as any)?.clarification_id ?? null, conversationId]);
  // Marketing product candidates awaiting confirmation. Kept separate
  // from the Q&A clarification block so neither clobbers the other.
  const [marketingCandidates, setMarketingCandidates] = useState<MarketingProductOption[]>([]);
  // The Marketing request that produced those candidates, replayed when
  // the Sales confirms one.
  const [marketingRetryTopic, setMarketingRetryTopic] = useState('');
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const messagesRef = useRef<HTMLDivElement | null>(null);
  /** Set by _scrollToBottom when the operator just sent something, so a
   *  brand-new answer always scrolls even from a mid-history position. */
  const forceScrollRef = useRef(false);

  // ---- Composer internals -------------------------------------------------
  /** Auto-growing textarea (grows to ~160px, then scrolls internally). */
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const composerRef = useRef<HTMLDivElement | null>(null);
  const functionTriggerRef = useRef<HTMLButtonElement | null>(null);
  const [functionMenuOpen, setFunctionMenuOpen] = useState(false);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);
  /** Index of the answer whose source panel is expanded. Only one is open
   *  at a time and opening one never affects the others. */
  const [sourcesOpenIdx, setSourcesOpenIdx] = useState<number | null>(null);
  /** True while an IME (Vietnamese Telex / English) is composing - Enter
   *  must insert a newline instead of submitting until composition ends. */
  const composingRef = useRef(false);
  /** Per-turn smooth typewriter queue (10ms timer + grapheme split). Queue
   *  state lives in refs; each tick flushes at most one React update. */
  const turnSeqRef = useRef(0);
  const turnKeysRef = useRef(new Map<number, string>());
  const flushTurn = useCallback((idx: number, displayed: string, full: string, done: boolean, key: string, stopped: boolean) => {
    if (turnKeysRef.current.get(idx) !== key) return;
    setTurns((prev) => {
      const next = [...prev];
      const cur = next[idx];
      if (!cur || cur.kind !== 'qa' || cur.role !== 'assistant') return prev;
      next[idx] = { ...cur, content: displayed, progressiveFull: full, progressiveShown: displayed.length, progressiveDone: done, typewriterActive: !done, typewriterStopped: stopped, markdownReady: done && !stopped };
      return next;
    });
  }, []);
  const tw = useTypewriterQueue(flushTurn);
  const twRef = useRef(tw);
  twRef.current = tw;
  const clearProgressiveTurn = useCallback((idx: number) => {
    const key = turnKeysRef.current.get(idx);
    if (key != null) twRef.current.dropKey(key);
  }, []);
  const showAllProgressiveTurn = useCallback((idx: number) => {
    const key = turnKeysRef.current.get(idx);
    if (key != null) twRef.current.showAll(key);
  }, []);
  const stopProgressiveTurn = useCallback((idx: number) => {
    const key = turnKeysRef.current.get(idx);
    if (key != null) twRef.current.stop(key);
    try {
      runStore.cancel(RUN_SLOT_KEYS.assistant);
    } catch {
      // Slot already settled — nothing to release.
    }
  }, []);

  // App-level slot: keeps the QA request alive across route navigation.
  // Content/Marketing runs use the dedicated content/marketing slots.
  const assistantSlot = useRunSlot(RUN_SLOT_KEYS.assistant);
  const marketingSlot = useRunSlot(RUN_SLOT_KEYS.marketing);
  const actions = useRunActions();

  const isRunning =
    mode === 'qa' ? assistantSlot.inProgress : marketingSlot.inProgress;
  const pendingQuery =
    mode === 'qa'
      ? (assistantSlot.request?.query ?? null)
      : (marketingSlot.request?.topic ??
        (marketingSlot.request as unknown as { sourceQuery?: string } | null)?.sourceQuery ??
        null);

  // Auto-scroll to the newest turn — but ONLY when the operator is
  // already reading near the bottom, or just asked something. A new token
  // must never yank someone who scrolled up to re-read an older answer.
  // Deliberately not fired on mount: that would clip the empty-state
  // guidance on short conversations.
  const firstRenderRef = useRef(true);
  useEffect(() => {
    if (firstRenderRef.current) {
      firstRenderRef.current = false;
      return;
    }
    const box = messagesRef.current;
    if (forceScrollRef.current) {
      forceScrollRef.current = false;
    } else if (box && box.scrollHeight - box.scrollTop - box.clientHeight > 160) {
      return; // Reading history — leave the viewport alone.
    }
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [turns, isRunning]);

  // Auto-grow the composer textarea between one and ~7 lines.
  const resizeTextarea = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    const max = 160;
    const next = Math.min(el.scrollHeight, max);
    el.style.height = `${next}px`;
    el.style.overflowY = el.scrollHeight > max ? 'auto' : 'hidden';
  }, []);

  useEffect(() => {
    resizeTextarea();
  }, [input, resizeTextarea]);

  // Reset the pill height when the conversation is cleared.
  useEffect(() => {
    if (turns.length === 0) resizeTextarea();
  }, [turns.length, resizeTextarea]);

  // Load in-context suggestions on mount and when the user starts a new
  // chat. The backend pulls from the current catalogue snapshot - the
  // LLM is NOT called.
  useEffect(() => {
    if (mode !== 'qa') {
      setSuggestions(null);
      return;
    }
    let cancelled = false;
    setSuggestions(null);
    setSuggestionLoadFailed(false);
    setCatalogueProductCount(null);
    assistantAPI
      .suggestions('qa', 3)
      .then((res) => {
        if (cancelled) return;
        const payload = (res.data || {}) as {
          suggestions?: Array<{ id?: string; text?: string } | string>;
          current_product_count?: number;
        };
        const raw = payload.suggestions || [];
        const list = raw
          .map((s) => (typeof s === 'string' ? s : (s.text || '')))
          .filter(Boolean);
        setSuggestions(list);
        if (typeof payload.current_product_count === 'number') {
          setCatalogueProductCount(payload.current_product_count);
        }
      })
      .catch(() => {
        if (cancelled) return;
        setSuggestions([]);
        setSuggestionLoadFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [suggestionNonce, mode]);

  // Header "new conversation" navigates to /assistant?new=<nonce>.
  // The nonce is not a mode, so drop the conversation here.
  const newChatNonce = new URLSearchParams(search).get('new');
  useEffect(() => {
    if (!newChatNonce) return;
    try {
      actions.cancel(RUN_SLOT_KEYS.assistant);
    } catch {
      // Slot already settled — nothing to release.
    }
    setTurns([]);
    setError(null);
    setConversationId(null);
    setClarificationData(null);
    twRef.current.cancelAll();
    turnKeysRef.current.clear();
    setClarCustomOpen(false);
    setClarCustomText('');
    setSuggestionNonce((n) => n + 1);
    setMode('qa');
    try {
      // Drop the pointer too: otherwise a reload would re-open the chat
      // the user just asked to abandon.
      sessionStorage.removeItem(ACTIVE_CONVERSATION_KEY);
    } catch {
      // Storage unavailable (private mode): in-memory state still reset.
    }
  }, [newChatNonce]);

  // Reopen the conversation this browser tab was last in. The turns and
  // the state (active product, confirmed storage/colour, pending
  // clarification) both come from the server, so a reload or a revisit
  // continues the same thread instead of starting a blank one.
  const [restoreFailed, setRestoreFailed] = useState(false);
  // One restore attempt per mount. The token guards against a late
  // response from an older attempt overwriting a newer one.
  const restoreRunRef = useRef<string | null>(null);
  useEffect(() => {
    if (newChatNonce || restoreRunRef.current) return;
    let saved: string | null = null;
    try {
      saved = sessionStorage.getItem(ACTIVE_CONVERSATION_KEY);
    } catch {
      return;
    }
    if (!saved) return;
    restoreRunRef.current = saved;
    historyAPI
      .restore(saved)
      .then((res) => {
        if (restoreRunRef.current !== saved) return;
        const data = res.data as {
          turns?: Array<{
            role: string; text: string; message_id?: string | null;
            outcome?: string | null; mode?: string | null;
            draft_id?: string | null; draft_kind?: string | null;
            draft_tone?: string | null; draft_generated?: string;
            stream_conflict?: string | null; verified_alternative?: string | null;
          }>;
          state?: {
            pending_clarification?: string | null;
            last_turn_kind?: string | null;
            candidate_variants?: Array<{
              option_id?: string; product_id?: string; product_name?: string;
              variant_sku?: string; storage?: string; color?: string;
              price?: number; stock_qty?: number;
            }>;
          };
        };
        // A replayed draft rebuilds its own content/marketing bubble so it
        // keeps the approved text, the draft id (for PATCH) and the tone.
        // ``text`` is content_final; draft_generated is only used to tell
        // a Sales' edit apart from the AI draft.
        const restoredTurns = (data.turns || []).map((t): ChatTurn => {
          if (t.draft_id) {
            const kind: 'content' | 'marketing' = t.draft_kind === 'marketing'
              ? 'marketing'
              : 'content';
            return {
              kind,
              role: t.role === 'user' ? 'user' : 'assistant',
              content: t.text,
              draftId: t.draft_id,
              contentGenerated: t.draft_generated || '',
              contentFinal: t.text,
              contentType: (t.mode as ContentType) || undefined,
              contentApproved: t.text,
              draftTone: t.draft_tone ?? null,
            } as ChatTurn;
          }
          return (
            t.role === 'user'
              ? { kind: 'qa', role: 'user', content: t.text }
              : {
                  kind: 'qa',
                  role: 'assistant',
                  content: t.text,
                  message_id: t.message_id,
                  progressiveFull: t.text,
                  progressiveShown: t.text.length,
                  progressiveDone: true,
                  typewriterActive: false,
                  typewriterStopped: false,
                  markdownReady: true,
                  data: {
                    answer: t.text,
                    citations: [],
                    context_build_id: 'restored',
                    outcome: (t.outcome as any) || 'OK',
                    mode: (t.mode as any) || 'FALLBACK',
                    snapshot_version: 1,
                    latency_ms: 0,
                    warnings: [],
                    stream_conflict: t.stream_conflict || null,
                    verified_alternative: t.verified_alternative || null,
                  } as AssistantAskResponse,
                }
          ) as ChatTurn;
        });
        setTurns(restoredTurns);
        setConversationId(saved);

        // Open in the mode the thread was last written in, and restore the
        // tone, so the composer matches what is on screen.
        const lastDraft = [...restoredTurns]
          .reverse()
          .find((x): x is Extract<ChatTurn, { kind: 'content' | 'marketing' }> =>
            x.kind === 'content' || x.kind === 'marketing');
        if (lastDraft) {
          changeMode(lastDraft.kind === 'marketing' ? 'marketing' : 'content');
          if (lastDraft.draftTone) {
            setContentTone(lastDraft.draftTone as ContentTone);
          }
        }
        // The pending question survives reload: restore ids so the
        // next choice continues the same clarification step.
        const pending = (data.state as any)?.pending_clarification;
        if (pending) {
          setClarificationData({
            field: pending,
            reason: (data.state as any)?.pending_reason || '',
            clarification_id: (data.state as any)?.pending_clarification_id || null,
            product_id: (data.state as any)?.active_product_id || null,
            product_name: (data.state as any)?.active_product_name || null,
            candidates: (data.state?.candidate_variants || []).map((c) => ({
              option_id: (c as any).option_id || (c as any).product_id || c.variant_sku || '',
              product_id: (c as any).product_id || null,
              product_name: (c as any).product_name || null,
              variant_sku: c.variant_sku || '',
              storage: c.storage || '',
              color: c.color || '',
              price: c.price,
              stock_qty: c.stock_qty,
            })),
          });
        } else {
          setClarificationData(null);
        }
        setRestoreFailed(false);
      })
      .catch(() => {
        if (restoreRunRef.current !== saved) return;
        // The conversation is gone or not ours: start clean rather than
        // leaving a dangling id that every next turn would carry.
        setRestoreFailed(true);
        try {
          sessionStorage.removeItem(ACTIVE_CONVERSATION_KEY);
        } catch {
          // ignore
        }
      });
  }, [newChatNonce]);

  const stopRunning = () => {
    try {
      turnKeysRef.current.forEach((key) => twRef.current.stop(key));
    } catch {
      // No active queue — still release the slot below.
    }
    if (mode === 'qa') actions.cancel(RUN_SLOT_KEYS.assistant);
    else actions.cancel(RUN_SLOT_KEYS.marketing);
  };

  // Release the slot on unmount so a late disconnect never leaves Send stuck as Stop.
  useEffect(() => {
    return () => {
      try {
        actions.cancel(RUN_SLOT_KEYS.assistant);
      } catch {
        // Slot already settled — nothing to release.
      }
      twRef.current.cancelAll();
      turnKeysRef.current.clear();
    };
  }, []);

  // A suggestion chip fills the composer so the Sales can read and edit
  // it. It never sends on its own: sending stays an explicit action.
  // An existing unsent draft is appended to rather than discarded, so a
  // half-written question is never silently destroyed.
  const [draftAppendNotice, setDraftAppendNotice] = useState(false);
  const applySuggestion = useCallback((text: string) => {
    const suggestion = text.trim();
    if (!suggestion) return;
    setInput((prev) => {
      const draft = prev.trim();
      if (!draft) return suggestion;
      setDraftAppendNotice(true);
      return `${draft}\n${suggestion}`;
    });
    requestAnimationFrame(() => textareaRef.current?.focus());
  }, []);

  useEffect(() => {
    if (!draftAppendNotice) return;
    const timer = window.setTimeout(() => setDraftAppendNotice(false), 4000);
    return () => window.clearTimeout(timer);
  }, [draftAppendNotice]);

  // ---- QA send ----
  const sendQa = async (
    text: string,
    extra?: {
      clarification_id?: string | null;
      option_id?: string | null;
      selected_product_id?: string | null;
      is_skip?: boolean;
      custom_input?: string | null;
    },
  ) => {
    const query = text.trim();
    if (!query && !extra?.is_skip) return;
    setError(null);
    setInput('');

    const started = actions.begin(RUN_SLOT_KEYS.assistant, { query } as AssistantChatRequest);
    if (!started) return;
    const slotKey = RUN_SLOT_KEYS.assistant;
    const requestSnapshot = runStore.getSlot(slotKey).request;
    forceScrollRef.current = true;
    const userLabel = extra?.is_skip
      ? `${query} (bỏ qua lựa chọn)`
      : extra?.custom_input
        ? `${query} (nhập khác: ${extra.custom_input})`
        : query;
    setTurns((prev) => [...prev, { kind: 'qa', role: 'user', content: userLabel }]);
    const assistantIdxRef: { idx: number | null } = { idx: null };
    const reservedIdx = turnsRef.current.length + 1;
    assistantIdxRef.idx = reservedIdx;
    setTurns((prev) => {
      if (assistantIdxRef.idx == null) return prev;
      if (prev.length > assistantIdxRef.idx) return prev;
      return [...prev, { kind: 'qa', role: 'assistant', content: '', progressiveFull: '', progressiveShown: 0, progressiveDone: false, typewriterActive: true, typewriterStopped: false, markdownReady: false } as ChatTurn];
    });
    let settled = false;
    const finishSlot = (fn: () => void) => {
      if (runStore.getSlot(slotKey).request !== requestSnapshot) return;
      if (settled) return;
      settled = true;
      fn();
    };
    let streamBranch: string | null = null;
    const convoAtStart = conversationId;
    const turnKey = `tw-${convoAtStart || 'pending'}-${Date.now().toString(36)}-${turnSeqRef.current++}`;
    const liveKeyFor = (idx: number | null) => {
      if (idx == null) return null;
      return turnKeysRef.current.get(idx) === turnKey ? turnKey : null;
    };
    // Reserve the assistant placeholder index up front so deltas can join
    // the queue even before the first render commits.
    turnKeysRef.current.set(reservedIdx, turnKey);
    tw.beginTurn(turnKey, reservedIdx, requestSnapshot);
    try {
      const data = (await assistantAPI.askStream(
        {
          query, qty: 1, mode: 'assistant', tone: contentTone, conversation_id: conversationId,
          clarification_id: extra?.clarification_id ?? null,
          option_id: extra?.option_id ?? null,
          selected_product_id: extra?.selected_product_id ?? null,
          is_skip: extra?.is_skip ?? false,
          custom_input: extra?.custom_input ?? null,
        },
        {
          signal: started.abortController.signal,
          onStreamMeta: (meta: { branch?: string }) => {
            if (meta?.branch) streamBranch = meta.branch;
          },
          onDelta: (delta: string) => {
            if (!delta) return;
            if (runStore.getSlot(slotKey).request !== requestSnapshot) return;
            runStore.appendStream(slotKey, delta);
            const idx = assistantIdxRef.idx;
            const key = liveKeyFor(idx);
            if (idx == null || key == null) return;
            // Branch A: enqueue each delta; the 10ms timer reveals it.
            tw.appendDelta(key, idx, delta);
          },
        },
      )) as AssistantAskResponse;
      if (data.conversation_id) {
        setConversationId(data.conversation_id);
        try {
          sessionStorage.setItem(ACTIVE_CONVERSATION_KEY, data.conversation_id);
        } catch {
          // Storage unavailable: the chat still works in this tab.
        }
      }
      setClarificationData(data.needs_clarification || null);

      let enriched = data.citations || [];
      if (data.message_id) {
        try {
          const cit = await assistantAPI.getCitations(data.message_id);
          enriched = (cit.data as { citations: AssistantCitation[] }).citations || enriched;
        } catch {
          // Keep the ask-response citations as fallback.
        }
      }
      const result: AssistantChatResult = {
        answer: data.answer,
        citations: enriched,
        message_id: data.message_id,
        outcome: data.outcome,
      };
      finishSlot(() => actions.finish(RUN_SLOT_KEYS.assistant, result));
      const idx = assistantIdxRef.idx;
      const finalText = data.answer || '';
      const key = liveKeyFor(idx);
      const branch = (data as any)?.stream_branch || streamBranch || null;
      const applyMeta = (doneHint: boolean) => {
        if (idx == null) return;
        setTurns((prev) => {
          const next = [...prev];
          if (idx == null || !next[idx]) return prev;
          const cur = next[idx];
          if (cur.kind !== 'qa' || cur.role !== 'assistant') return prev;
          next[idx] = {
            ...cur,
            data: data as AssistantAskResponse,
            citations: enriched,
            message_id: (data as AssistantAskResponse).message_id,
            progressiveFull: finalText,
            progressiveDone: doneHint ? true : cur.progressiveDone,
            typewriterActive: doneHint ? false : true,
            typewriterStopped: cur.typewriterStopped ?? false,
            markdownReady: doneHint ? !cur.typewriterStopped : false,
          };
          return next;
        });
      };
      if (idx != null && key != null) {
        if (branch === 'B') {
          const isShort = finalText.length <= 120 && !finalText.includes('\n');
          if (isShort) {
            tw.dropKey(key);
            turnKeysRef.current.delete(idx);
            setTurns((prev) => {
              const next = [...prev];
              if (idx == null || !next[idx]) return prev;
              const cur = next[idx];
              if (cur.kind !== 'qa' || cur.role !== 'assistant') return prev;
              next[idx] = {
                kind: 'qa', role: 'assistant', content: finalText,
                data: data as AssistantAskResponse, citations: enriched,
                message_id: (data as AssistantAskResponse).message_id,
                progressiveFull: finalText, progressiveShown: finalText.length, progressiveDone: true,
                typewriterActive: false, typewriterStopped: false, markdownReady: true,
              };
              return next;
            });
          } else {
            // Branch B: bubble starts empty, final enters the queue once.
            applyMeta(false);
            tw.enqueueFinalB(key, idx, finalText);
          }
        } else {
          // Branch A final: same content only marks networkDone; suffix
          // (retracted notice / validator remainder) keeps revealing.
          const received = tw.getReceived(key);
          applyMeta(false);
          if (finalText === received) {
            tw.finishBranchA(key, '');
          } else if (finalText.startsWith(received)) {
            tw.finishBranchA(key, finalText.slice(received.length));
          } else if (!received) {
            tw.finishBranchA(key, finalText);
          } else {
            // Different content: keep the conflict contract, never overwrite silently.
            tw.dropKey(key);
            turnKeysRef.current.delete(idx);
            setTurns((prev) => {
              const next = [...prev];
              if (idx == null || !next[idx]) return prev;
              const cur = next[idx];
              if (cur.kind !== 'qa' || cur.role !== 'assistant') return prev;
              next[idx] = {
                kind: 'qa', role: 'assistant', content: finalText,
                data: data as AssistantAskResponse, citations: enriched,
                message_id: (data as AssistantAskResponse).message_id,
                progressiveFull: finalText, progressiveShown: finalText.length, progressiveDone: true,
                typewriterActive: false, typewriterStopped: false, markdownReady: true,
              };
              return next;
            });
          }
        }
      } else if (idx != null) {
        if (idx != null) clearProgressiveTurn(idx);
        setTurns((prev) => {
          const next = [...prev];
          if (idx == null || !next[idx]) return prev;
          const cur = next[idx];
          if (cur.kind !== 'qa' || cur.role !== 'assistant') return prev;
          next[idx] = {
            kind: 'qa',
            role: 'assistant',
            content: data.answer,
            data,
            citations: enriched,
            progressiveDone: true,
            typewriterActive: false,
            typewriterStopped: false,
            markdownReady: true,
          };
          return next;
        });
      }
    } catch (e: any) {
      if (e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError' || e?.name === 'AbortError') {
        // Stop keeps what already streamed; drop only an empty placeholder.
        setTurns((prev) => {
          if (assistantIdxRef.idx == null) return prev.slice(0, -1);
          const next = [...prev];
          const cur = next[assistantIdxRef.idx];
          if (cur && cur.kind === 'qa' && cur.role === 'assistant' && !(cur.content || '').trim()) {
            return prev.filter((_, i) => i !== assistantIdxRef.idx);
          }
          return next;
        });
        finishSlot(() => actions.cancel(RUN_SLOT_KEYS.assistant));
        return;
      }
      if (e?.code === 'ALREADY_RUNNING') {
        const msg = t('assistant.busyRetry', 'Trợ lý đang bận, bạn gửi lại sau 2 giây nhé.');
        setError(msg);
        finishSlot(() => actions.fail(RUN_SLOT_KEYS.assistant, msg));
        setTurns((prev) => prev.slice(0, -1));
        return;
      }
      const retryAfter = getRetryAfterSeconds(e);
      if (retryAfter !== null) {
        const msg = t(
          'assistant.rateLimited',
          'Bạn hỏi hơi nhanh. Vui lòng thử lại sau {n} giây.',
        ).replace('{n}', String(retryAfter));
        setError(msg);
        finishSlot(() => actions.fail(RUN_SLOT_KEYS.assistant, msg));
        setTurns((prev) => prev.slice(0, -1));
        return;
      }
      const detail = getErrorMessage(e, t('errors.unknown'));
      setError(
        t('assistant.connectionErrorPrefix', 'Không thể kết nối backend: {detail}').replace(
          '{detail}',
          detail,
        ),
      );
      finishSlot(() => actions.fail(RUN_SLOT_KEYS.assistant, detail));
      setTurns((prev) => [...prev, { kind: 'qa', role: 'assistant', content: t('assistant.fallbackError') }]);
    } finally {
      finishSlot(() => actions.fail(RUN_SLOT_KEYS.assistant, ''));
    }
  };

  // ---- Content / Marketing send ----
  // `confirmedProductId` is set only when the Sales picked one of the
  // real candidates the server offered; the first attempt always lets
  // the server infer from the text.
  const sendContent = async (text: string, confirmedProductId = '') => {
    const query = text.trim();
    if (!query) {
      setError(t('assistant.validationMissingQuery'));
      return;
    }
    setError(null);
    setInput('');

    const isMarketing = mode === 'marketing';
    const slotKey = isMarketing ? RUN_SLOT_KEYS.marketing : RUN_SLOT_KEYS.assistant;
    // A revision ("rút gọn", "đổi giọng") edits the article already on
    // screen, so the client hands that exact final text to the server
    // instead of asking for a brand-new draft. Scoped to this function's
    // own turns: a customer reply never edits a marketing post.
    const previousArticle = findLastArticle(
      turnsRef.current,
      isMarketing ? 'marketing' : 'content',
    );
    const reqPayload: ContentConsultRequest | MarketingConsultRequest = isMarketing
      ? ({
          contentType: MARKETING_POST_TYPE,
          productId: confirmedProductId,
          topic: query,
          tone: contentTone,
          previousContent: previousArticle || undefined,
        } as MarketingConsultRequest)
      : ({
          contentType: CUSTOMER_REPLY_TYPE,
          sourceQuery: query,
          tone: contentTone,
          ...(previousArticle ? { previousContent: previousArticle } : {}),
        } as ContentConsultRequest);

    const started = actions.begin(slotKey, reqPayload as unknown as AssistantChatRequest);
    if (!started) return;
    forceScrollRef.current = true;

    setTurns((prev) => [
      ...prev,
      {
        kind: isMarketing ? 'marketing' : 'content',
        role: 'user',
        content: query,
        draftId: '',
        contentGenerated: '',
        contentFinal: '',
      },
    ]);

    try {
      // Reuse the current thread so the draft is replayed here after a
      // reload. With no conversation yet, the server mints one and we
      // store it below.
      const linkedConversationId = conversationId ?? undefined;
      const res = await contentAPI.consult(
        isMarketing
          ? {
              content_type: MARKETING_POST_TYPE,
              // Omitted on the first attempt so the server infers the
              // product from the text; present once the Sales confirms.
              ...(confirmedProductId ? { product_id: confirmedProductId } : {}),
              topic: query,
              tone: contentTone,
              ...(linkedConversationId ? { conversation_id: linkedConversationId } : {}),
              ...(previousArticle ? { previous_content: previousArticle } : {}),
            }
          : {
              // "Customer reply": ask the server to read the message
              // and decide reply / bulk quote / CSKH script. The client
              // sends the safe default; the response echoes back the
              // concrete type it actually used.
              content_type: CUSTOMER_REPLY_TYPE,
              infer_content_type: true,
              source_query: query,
              tone: contentTone,
              ...(linkedConversationId ? { conversation_id: linkedConversationId } : {}),
              ...(previousArticle ? { previous_content: previousArticle } : {}),
            },
        { signal: started.abortController.signal },
      );
      const data = res.data as {
        id: string;
        content: string;
        content_generated: string;
        content_type?: ContentType;
        source_query: string;
        conversation_id?: string | null;
        tone?: string | null;
        spec_warnings?: string[];
        warnings?: string[];
      };
      // The server's verdict wins: show the type it actually drafted.
      const resolvedType: ContentType =
        data.content_type || (isMarketing ? MARKETING_POST_TYPE : CUSTOMER_REPLY_TYPE);

      // Remember the thread so a reload reopens this draft. Without it
      // the draft would be orphaned and vanish on refresh.
      const draftConversationId = data.conversation_id || null;
      if (draftConversationId && draftConversationId !== conversationId) {
        setConversationId(draftConversationId);
        try {
          sessionStorage.setItem(ACTIVE_CONVERSATION_KEY, draftConversationId);
        } catch {
          // Storage unavailable: the chat still works in this tab.
        }
      }

      // ``content`` is the approved text. An empty/absent value means the
      // draft could not be approved; render nothing rather than falling
      // back to content_generated, which is still unverified.
      const approvedText = (data.content || '').trim();
      if (!approvedText) {
        actions.fail(slotKey, 'empty_approved_content');
        setTurns((prev) => [
          ...prev,
          {
            kind: isMarketing ? 'marketing' : 'content',
            role: 'assistant',
            content: t('assistant.draftNotLoaded'),
            draftId: '',
            contentGenerated: '',
            contentFinal: '',
            contentType: resolvedType,
          },
        ]);
        return;
      }

      const result = isMarketing
        ? ({
            id: data.id,
            content: data.content,
            content_generated: data.content_generated,
            spec_warnings: data.spec_warnings || data.warnings || [],
          } as MarketingConsultResult)
        : ({
            id: data.id,
            content: data.content,
            content_generated: data.content_generated,
          } as ContentConsultResult);
      actions.finish(slotKey, result as unknown as AssistantChatResult);

      // The product is settled — drop any pending confirmation chips.
      setMarketingCandidates([]);
      setMarketingRetryTopic('');

      setTurns((prev) => {
        if (prev.length > 0 && prev[prev.length - 1].role === 'assistant') return prev;
        return [
          ...prev,
          {
            kind: isMarketing ? 'marketing' : 'content',
            role: 'assistant',
            content: data.content,
            draftId: data.id,
            contentGenerated: data.content_generated,
            contentFinal: data.content,
            contentType: resolvedType,
            specWarnings: data.spec_warnings || data.warnings || [],
          },
        ];
      });
    } catch (e: any) {
      if (e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError') {
        setTurns((prev) => prev.slice(0, -1));
        return;
      }
      const detail = getErrorMessage(e, t('errors.unknown'));
      // Marketing product resolution failures are CONVERSATION
      // outcomes, not transport errors: the server could not pick a
      // product, so we ask the Sales instead of showing a raw error.
      const marketingBlock = readMarketingProductBlock(e, t);
      if (marketingBlock) {
        // The slot must be released here. Leaving it in progress makes
        // ``runStore.begin`` refuse every later attempt, so the Sales
        // could never confirm one of the offered candidates.
        actions.fail(slotKey, '');
        setTurns((prev) => [
          ...prev,
          {
            kind: 'marketing',
            role: 'assistant',
            content: marketingBlock.message,
            draftId: '',
            contentGenerated: '',
            contentFinal: marketingBlock.message,
            contentType: MARKETING_POST_TYPE,
          },
        ]);
        setMarketingCandidates(marketingBlock.options);
        setMarketingRetryTopic(query);
        return;
      }
      setError(
        t('assistant.connectionErrorPrefix', 'Không thể kết nối backend: {detail}').replace(
          '{detail}',
          detail,
        ),
      );
      actions.fail(slotKey, detail);
      setTurns((prev) => [
        ...prev,
        {
          kind: isMarketing ? 'marketing' : 'content',
          role: 'assistant',
          content: t('assistant.fallbackError'),
          draftId: '',
          contentGenerated: '',
          contentFinal: t('assistant.fallbackError'),
          contentType: isMarketing ? MARKETING_POST_TYPE : CUSTOMER_REPLY_TYPE,
        },
      ]);
    }
  };

  // Public send dispatcher used by the composer.
  const send = (text: string) => {
    if (mode === 'qa') return sendQa(text);
    return sendContent(text);
  };

  // ---- Feedback ----
  // Sends a Sales thumbs-up/down for a single assistant answer bubble.
  // Works for both QA answers (uses message_id) and content / marketing
  // drafts (uses draftId). UX rules:
  //   - click an unselected thumb  ->  save that rating
  //   - click the selected thumb   ->  clear the rating
  //   - click the other thumb      ->  switch the rating
  //   - save failure               ->  restore the previous rating
  const submitFeedback = async (
    turnIdx: number,
    rating: 'up' | 'down' | null,
  ) => {
    const turn = turns[turnIdx];
    if (!turn) return;
    if (!isContentMarketingTurn(turn) && turn.kind !== 'qa') return;

    // Figure out what the server should store. Toggling the same rating
    // means "clear", clicking the other thumb means "switch".
    const currentRating = turn.feedback === 'up' || turn.feedback === 'down'
      ? turn.feedback
      : null;
    const nextRating: 'up' | 'down' | null =
      rating === null
        ? null
        : currentRating === rating
          ? null
          : rating;

    const draftId = isContentMarketingTurn(turn) ? turn.draftId : '';
    const messageId = !isContentMarketingTurn(turn) && turn.kind === 'qa'
      ? turn.data?.message_id
      : undefined;

    // QA needs a server-side message_id; drafts need a saved draftId.
    // Without either we cannot persist the rating.
    if (isContentMarketingTurn(turn) && !hasPersistedDraft(turn.draftId)) {
      setTurns((prev) => {
        const next = [...prev];
        const current = next[turnIdx];
        if (!isContentMarketingTurn(current)) return prev;
        next[turnIdx] = { ...current, feedback: 'failed' };
        return next;
      });
      return;
    }
    if (!isContentMarketingTurn(turn) && !messageId) {
      setTurns((prev) => {
        const next = [...prev];
        const current = next[turnIdx];
        if (current.kind !== 'qa') return prev;
        next[turnIdx] = { ...current, feedback: 'failed' };
        return next;
      });
      return;
    }

    // Optimistic update with a "sending" marker so the UI reflects the
    // in-flight call and any retry / double-click is rejected.
    setTurns((prev) => {
      const next = [...prev];
      const current = next[turnIdx];
      next[turnIdx] = {
        ...current,
        feedback: nextRating === null ? null : 'sending',
      } as ChatTurn;
      return next;
    });

    try {
      if (isContentMarketingTurn(turn)) {
        await contentAPI.sendFeedback(draftId, { rating: nextRating });
      } else if (turn.kind === 'qa' && messageId) {
        await assistantAPI.sendFeedback(messageId, { rating: nextRating });
      }
      setTurns((prev) => {
        const next = [...prev];
        const current = next[turnIdx];
        next[turnIdx] = {
          ...current,
          feedback: nextRating,
        } as ChatTurn;
        return next;
      });
    } catch {
      // Restore the previous rating so the bubble reflects what is
      // actually persisted on the server.
      setTurns((prev) => {
        const next = [...prev];
        const current = next[turnIdx];
        next[turnIdx] = {
          ...current,
          feedback: currentRating,
        } as ChatTurn;
        return next;
      });
    }
  };

  // ---- Draft editing / saving (content + marketing) ----
  const updateDraft = (turnIdx: number, content: string) => {
    setTurns((prev) => {
      const next = [...prev];
      const current = next[turnIdx];
      if (!isContentMarketingTurn(current)) return prev;
      next[turnIdx] = { ...current, contentFinal: content, isEditing: true };
      return next;
    });
  };

  const saveDraft = async (turnIdx: number) => {
    const turn = turns[turnIdx];
    if (!turn || !isContentMarketingTurn(turn)) return;
    if (!hasPersistedDraft(turn.draftId)) return;
    setTurns((prev) => {
      const next = [...prev];
      const current = next[turnIdx];
      if (!isContentMarketingTurn(current)) return prev;
      next[turnIdx] = { ...current, isSaving: true, saveError: null };
      return next;
    });
    try {
      await contentAPI.patch(turn.draftId, { content: turn.contentFinal });
      setTurns((prev) => {
        const next = [...prev];
        const current = next[turnIdx];
        if (!isContentMarketingTurn(current)) return prev;
        next[turnIdx] = { ...current, isSaving: false, isEditing: false };
        return next;
      });
    } catch (e) {
      setTurns((prev) => {
        const next = [...prev];
        const current = next[turnIdx];
        if (!isContentMarketingTurn(current)) return prev;
        next[turnIdx] = {
          ...current,
          isSaving: false,
          saveError: getErrorMessage(e, t('errors.unknown')),
        };
        return next;
      });
    }
  };

  const changeMode = (next: AssistantFunction) => {
    setMode(next);
    const params = new URLSearchParams(location.search);
    params.delete('new');
    if (next === 'qa') params.delete('mode');
    else params.set('mode', next);
    const qs = params.toString();
    navigate(qs ? `/assistant?${qs}` : '/assistant', { replace: true });
  };

  const inputPlaceholder = t('assistant.composerPlaceholder');

  // -- Copy-to-clipboard helper
  //
  // Rules:
  //   1. Run markdown-to-plain-text first (answers may be light markdown).
  //   2. No backend call, no feedback side effects.
  //   3. Icon switches to a check for ~2s; width is not fixed, so the
  //      row does not jump when VI/EN labels differ in length.
  //   4. A clipboard failure must surface, never report false success.
  //   5. Only shown once the answer is complete - i.e. final content
  //      exists. Hidden while editing / saving.
  const handleCopy = async (idx: number, rawText: string) => {
    const cleaned = markdownToPlainText(rawText);
    if (!cleaned) {
      setCopyError(t('assistant.copyEmpty', 'Không có nội dung để sao chép.'));
      return;
    }
    try {
      if (typeof navigator === 'undefined' || !navigator.clipboard) {
        throw new Error('Clipboard API unavailable');
      }
      await navigator.clipboard.writeText(cleaned);
      setCopiedIdx(idx);
      setCopyError(null);
      window.setTimeout(
        () => setCopiedIdx((p) => (p === idx ? null : p)),
        2000,
      );
    } catch {
      setCopyError(
        t(
          'assistant.copyFailed',
          'Không sao chép được. Bạn thử lại hoặc kiểm tra quyền trình duyệt.',
        ),
      );
    }
  };

  const functionButtonLabel =
    mode === 'qa'
      ? t('assistant.functionDefault')
      : mode === 'marketing'
        ? t('assistant.modeMarketing')
        : t('assistant.modeCustomerReply');

  const functionMenuLabels = useMemo(
    () => ({
      qa: {
        label: t('assistant.functionQa'),
        desc: t('assistant.functionDescQa'),
      },
      reply: {
        label: t('assistant.modeCustomerReply'),
        desc: t('assistant.functionDescCustomerReply'),
      },
      marketing: {
        label: t('assistant.modeMarketing'),
        desc: t('assistant.functionDescMarketing'),
      },
      toneLabel: t('assistant.functionMenuLabel'),
      tones: TONE_OPTIONS.map((o) => ({
        value: o.value,
        label: t(o.labelKey),
      })),
    }),
    [t],
  );

  return (
    <div className="assistant-viewport">
      {/* ---- Messages: blends into the page background, centred column ---- */}
      <div
        ref={messagesRef}
        className="assistant-messages"
        data-testid="assistant-messages"
        role="log"
        aria-live="polite"
      >
        {/* The inner column carries `margin-top:auto` (see index.css) so a
            short conversation sits just above the composer instead of
            floating at the top of a tall empty box. */}
        <div className="assistant-messages-inner">
          {/* Empty state - no enclosing card, just soft suggestion chips */}
          {turns.length === 0 && mode === 'qa' && (
            <div className="pt-6 sm:pt-10 text-center space-y-5">
              <p className="text-sm text-th-text-muted max-w-lg mx-auto">
                {t('assistant.emptyStateLead')}
              </p>
              <div className="flex flex-wrap justify-center gap-2 max-w-2xl mx-auto">
                {suggestions === null ? (
                  <span className="text-xs text-th-text-faint italic">…</span>
                ) : suggestionLoadFailed ? (
                  <span className="text-xs text-th-danger-text">
                    {t('assistant.suggestionsLoadError', 'Không tải được gợi ý, thử lại sau.')}
                  </span>
                ) : suggestions.length === 0 ? (
                  (catalogueProductCount ?? 0) > 0 ? (
                    <span className="text-xs text-th-text-faint italic">
                      {t('assistant.suggestionsNone', 'Chưa có gợi ý phù hợp cho chế độ hiện tại.')}
                    </span>
                  ) : (
                    <span className="text-xs text-th-text-faint italic">
                      {t('assistant.noProductsInKb', 'Chưa có sản phẩm trong kho tri thức.')}
                    </span>
                  )
                ) : (
                  suggestions.map((s, i) => (
                    <button
                      key={i}
                      type="button"
                      onClick={() => applySuggestion(s)}
                      disabled={isRunning}
                      className="text-xs bg-th-surface-1 hover:bg-th-surface-2 hover:text-th-text text-th-text-muted border border-th-border-strong rounded-full px-3.5 py-2 transition-colors disabled:opacity-50 cursor-pointer text-left"
                    >
                      {s}
                    </button>
                  ))
                )}
              </div>
            </div>
          )}

          {/* Chat turns */}
          {turns.map((turn, idx) => (
            <div
              key={idx}
              data-testid={turn.role === 'user' ? 'turn-user' : 'turn-assistant'}
              className={`flex ${turn.role === 'user' ? 'justify-end' : 'justify-start'}`}
            >
              <div
                className={
                  turn.role === 'user'
                    ? // User: right-aligned rounded bubble on --th-surface-1
                      'max-w-[85%] sm:max-w-[75%] rounded-2xl rounded-br-md bg-th-surface-1 border border-th-border-strong px-4 py-2.5 text-[15px] leading-relaxed text-th-text'
                    : // Assistant: transparent canvas, no bubble chrome
                      'w-full max-w-[95%] sm:max-w-[92%] text-[15px] text-th-text'
                }
              >
                {turn.role === 'assistant' && turn.data?.outcome === 'CORRECTED' &&
                  turn.data.corrected_fields &&
                  turn.data.corrected_fields.length > 0 && (
                    <div className="mb-2 flex items-center gap-2 flex-wrap">
                      <span className="text-[11px] text-th-text-muted">
                        {t('assistant.correctedNotice', 'Đã sửa {n} số liệu cho khớp')
                          .replace('{n}', String(turn.data.corrected_fields.length))}
                      </span>
                    </div>
                  )}

                {isContentMarketingTurn(turn) && turn.role === 'assistant' && (
                  <div className="mb-2 flex items-center gap-2 flex-wrap text-[10px]">
                    {/* The type the BACKEND resolved. In "Customer reply"
                        this is inferred from the message, so it is the
                        per-turn value, not the composer state. */}
                    <span className="px-2 py-0.5 rounded-full bg-th-primary-soft text-blue-300 border border-blue-500/30 font-semibold">
                      {t(
                        contentTypeLabelKey(
                          turn.contentType ||
                            (turn.kind === 'marketing' ? MARKETING_POST_TYPE : CUSTOMER_REPLY_TYPE),
                        ),
                      )}
                    </span>
                    {/* Tone is a composer choice, never inferred. */}
                    <span className="px-2 py-0.5 rounded-full bg-th-surface-2 text-th-text-muted border border-th-border">
                      {t(toneLabelKey(contentTone))}
                    </span>
                    {/* "user edited" only when a draft exists AND differs from the
                        AI text. A prompt-only turn (greeting, product
                        question) has no draft, so comparing the two
                        would falsely label it as user-edited. */}
                    {turn.contentGenerated &&
                      turn.contentFinal &&
                      turn.contentFinal !== turn.contentGenerated && (
                      <span className="px-2 py-0.5 rounded-full bg-th-success/10 text-emerald-300 border border-emerald-500/30">
                        {t('assistant.userDraftBadge')}
                      </span>
                    )}
                    {turn.contentFinal === turn.contentGenerated && turn.contentGenerated && (
                      <span className="px-2 py-0.5 rounded-full bg-th-surface-2 text-th-text-muted border border-th-border">
                        {t('assistant.aiDraftBadge')}
                      </span>
                    )}
                  </div>
                )}

                {isContentMarketingTurn(turn) && turn.role === 'assistant' && turn.specWarnings && turn.specWarnings.length > 0 && (
                  <div className="mb-3 text-[12px] text-amber-200/90 bg-th-warning/10 border border-th-warning/30 rounded-xl p-3">
                    <div className="font-semibold mb-1">{t('assistant.specWarnings')}</div>
                    <ul className="list-disc pl-4 space-y-0.5">
                      {turn.specWarnings.map((w, i) => <li key={i}>{w}</li>)}
                    </ul>
                  </div>
                )}

                {isContentMarketingTurn(turn) && turn.role === 'assistant' && turn.isEditing ? (
                  <textarea
                    className="w-full bg-th-surface-1 border border-th-border-strong rounded-xl p-3 text-[15px] text-th-text min-h-[120px] focus:outline-none focus:border-th-primary"
                    value={turn.contentFinal}
                    onChange={(e) => updateDraft(idx, e.target.value)}
                    placeholder={t('assistant.draftPlaceholder')}
                  />
                ) : turn.kind === 'qa' && turn.role === 'assistant' && turn.data?.stream_conflict ? (
                  <div className="space-y-3">
                    <div
                      data-testid="stream-conflict-retracted"
                      className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 opacity-80"
                    >
                      <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-amber-300">
                        {STREAM_RETRACTED_LABEL}
                      </div>
                      <div className="whitespace-pre-line text-[14px] text-th-text-muted line-through">
                        {splitConflictDisplay(turn.content).prefix}
                      </div>
                      {splitConflictDisplay(turn.content).notice && (
                        <div className="mt-2 text-[12px] text-amber-200/90">
                          {splitConflictDisplay(turn.content).notice}
                        </div>
                      )}
                    </div>
                    {turn.data?.verified_alternative && (
                      <div
                        data-testid="stream-conflict-replacement"
                        className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3"
                      >
                        <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-emerald-300">
                          {STREAM_REPLACEMENT_LABEL}
                        </div>
                        <div className="whitespace-pre-line text-[15px] text-th-text">
                          {turn.data.verified_alternative}
                        </div>
                      </div>
                    )}
                  </div>
                ) : turn.kind === 'qa' && turn.role === 'assistant' ? (
                  turn.markdownReady && turn.progressiveDone && !turn.typewriterActive && !turn.typewriterStopped ? (
                    <div data-testid="qa-markdown">
                      <MemoCompletedMarkdown text={turn.content || (turn.data?.outcome === 'NO_DATA' ? t('noData.title') : '')} />
                    </div>
                  ) : (
                    <div data-testid="qa-plain" className="whitespace-pre-wrap break-words text-[15px] leading-relaxed">
                      {turn.content ||
                        (turn.data?.outcome === 'NO_DATA'
                          ? t('noData.title')
                          : '')}
                    </div>
                  )
                ) : (
                  <div className="whitespace-pre-line">
                    {(isContentMarketingTurn(turn)
                      ? turn.contentFinal || turn.content
                      : turn.content) ||
                      (turn.role === 'assistant' && turn.kind === 'qa' && turn.data?.outcome === 'NO_DATA'
                        ? t('noData.title')
                        : '')}
                  </div>
                )}

                {turn.role === 'assistant' && turn.kind === 'qa' && turn.data?.outcome === 'NO_DATA' && <NoDataBanner />}

                {turn.role === 'assistant' && (
                  <div className="mt-3 flex items-center gap-1.5 flex-wrap">
                    {/* Action row: Copy -> Helpful -> Not helpful, then the
                        draft-only and context-only controls. */}
                    {(() => {
                      // Copy uses the effective answer, never a partial frame:
                      // verified replacement wins, else the full received text.
                      let copyText: string | null = null;
                      if (turn.kind === 'qa') {
                        const effective = turn.progressiveFull || turn.content;
                        if (turn.data?.stream_conflict) {
                          copyText = conflictCopyText(
                            effective,
                            turn.data?.verified_alternative,
                          );
                        } else if (effective) copyText = effective;
                        else if (turn.data?.outcome === 'NO_DATA' && !isRunning) {
                          copyText = t('noData.title');
                        }
                      } else if (!turn.isSaving) {
                        // Approved text only. content_generated is the raw
                        // LLM draft and must never be copied in its place.
                        copyText = turn.contentFinal || turn.content || null;
                      }
                      const labelKey =
                        copiedIdx === idx ? 'assistant.copied' : 'assistant.copy';
                      if (!copyText) return null;
                      return (
                        <button
                          type="button"
                          data-testid="copy-btn"
                          onClick={() => handleCopy(idx, copyText!)}
                          aria-label={t(labelKey)}
                          title={t(labelKey)}
                          className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[11px] font-medium transition-colors cursor-pointer ${
                            copiedIdx === idx
                              ? 'bg-th-primary-soft border-blue-500/40 text-blue-300'
                              : 'bg-transparent hover:bg-th-surface-2 border-th-border-strong text-th-text-muted hover:text-th-text'
                          }`}
                        >
                          {copiedIdx === idx ? (
                            <MorphIcon
                              icon={CopiedIcon}
                              size={14}
                              reducedMotion="user"
                              label={t('assistant.copied')}
                            />
                          ) : (
                            <MorphIcon
                              icon={CopyIcon}
                              size={14}
                              reducedMotion="user"
                              label={t('assistant.copy')}
                            />
                          )}
                          <span>{t(labelKey)}</span>
                        </button>
                      );
                    })()}

                    {/* Rating needs a real persisted row. A Marketing prompt-only turn
                        (greeting, or a "which product?" question) has no
                        draft, so a rating could never be stored — the
                        button is hidden rather than shown as a dead
                        control that reports a failure. */}
                    {canRateTurn(turn) && (
                      <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => submitFeedback(idx, 'up')}
                        aria-label={t('assistant.feedbackUp')}
                        title={t('assistant.feedbackUp')}
                        aria-pressed={turn.feedback === 'up'}
                        data-testid="feedback-up"
                        className={`p-1.5 rounded-lg transition-colors cursor-pointer ${
                          turn.feedback === 'up'
                            ? 'bg-th-primary-soft text-blue-300'
                            : 'text-th-text-muted hover:bg-th-surface-2 hover:text-th-text'
                        }`}
                      >
                        <ThumbsUp className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => submitFeedback(idx, 'down')}
                        aria-label={t('assistant.feedbackDown')}
                        title={t('assistant.feedbackDown')}
                        aria-pressed={turn.feedback === 'down'}
                        data-testid="feedback-down"
                        className={`p-1.5 rounded-lg transition-colors cursor-pointer ${
                          turn.feedback === 'down'
                            ? 'bg-th-danger/12 text-th-danger-text'
                            : 'text-th-text-muted hover:bg-th-surface-2 hover:text-th-text'
                        }`}
                      >
                        <ThumbsDown className="w-3.5 h-3.5" />
                      </button>
                      {turn.feedback === 'sending' && (
                        <span className="text-[11px] text-th-text-faint">{t('assistant.feedbackSending')}</span>
                      )}
                      {turn.feedback === 'failed' && (
                        <span className="text-[11px] text-th-danger-text">{t('assistant.feedbackFailed')}</span>
                      )}
                      </div>
                    )}

                    {/* Smooth typewriter controls: stay visible while the queue owns the turn. */}
                    {turn.kind === 'qa' && turn.role === 'assistant' && (turn.typewriterActive || (turn.progressiveFull && !turn.progressiveDone)) && (
                      <>
                        <button
                          type="button"
                          data-testid="progressive-stop"
                          onClick={() => stopProgressiveTurn(idx)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[11px] font-medium transition-colors cursor-pointer bg-transparent hover:bg-th-surface-2 border-th-border-strong text-th-text-muted hover:text-th-text"
                        >
                          {t('assistant.stopProgressive', 'Dừng')}
                        </button>
                        <button
                          type="button"
                          data-testid="progressive-show-all"
                          onClick={() => showAllProgressiveTurn(idx)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[11px] font-medium transition-colors cursor-pointer bg-transparent hover:bg-th-surface-2 border-th-border-strong text-th-text-muted hover:text-th-text"
                        >
                          {t('assistant.showAllProgressive', 'Hiện toàn bộ')}
                        </button>
                      </>
                    )}

                    {/* Source arrow. Hidden for answers that carry no
                        citation metadata at all (e.g. a bare greeting). */}
                    {turn.citations && turn.citations.length > 0 && (
                      <button
                        type="button"
                        data-testid="sources-toggle"
                        aria-expanded={sourcesOpenIdx === idx}
                        aria-label={
                          sourcesOpenIdx === idx
                            ? t('citationPanel.toggleOpenLabel')
                            : t('citationPanel.toggleLabel')
                        }
                        title={
                          sourcesOpenIdx === idx
                            ? t('citationPanel.toggleOpenLabel')
                            : t('citationPanel.toggleLabel')
                        }
                        onClick={() =>
                          setSourcesOpenIdx((prev) => (prev === idx ? null : idx))
                        }
                        className={`p-1.5 rounded-lg transition-colors cursor-pointer ${
                          sourcesOpenIdx === idx
                            ? 'bg-th-primary-soft text-blue-300'
                            : 'text-th-text-muted hover:bg-th-surface-2 hover:text-th-text'
                        }`}
                      >
                        {sourcesOpenIdx === idx ? (
                          <ChevronDown className="w-3.5 h-3.5" />
                        ) : (
                          <ChevronUp className="w-3.5 h-3.5" />
                        )}
                      </button>
                    )}

{isContentMarketingTurn(turn) && (
                      <>
                        {/* Copy already lives on the row above, next to the
                            thumbs, so there is no separate button here. */}
                        {/* Edit/Save need a REAL persisted draft. The
                            greeting reply carries a sentinel id that is not
                            a row in ``generated_contents``, so it must not
                            offer save — it would PATCH a missing id. */}
                        {hasPersistedDraft(turn.draftId) && (
                          turn.isEditing ? (
                            <>
                              <button
                                type="button"
                                onClick={() => saveDraft(idx)}
                                disabled={turn.isSaving}
                                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-th-primary hover:bg-th-primary-hover disabled:opacity-40 text-white text-[11px] font-medium transition-colors cursor-pointer"
                              >
                                {turn.isSaving ? (
                                  <><Loader2 className="w-3 h-3 animate-spin" />{t('assistant.saving')}</>
                                ) : (
                                  <><Save className="w-3 h-3" />{t('assistant.saveDraft')}</>
                                )}
                              </button>
                              <button
                                type="button"
                                onClick={() => setTurns((prev) => {
                                  const next = [...prev];
                                  const cur = next[idx];
                                  if (!isContentMarketingTurn(cur)) return prev;
                                  next[idx] = {
                                    ...cur,
                                    isEditing: false,
                                    // Restore the approved text. Falling back to
                                    // content_generated would put the unverified
                                    // LLM draft back on screen and into copy.
                                    contentFinal:
                                      cur.contentApproved ?? cur.contentFinal,
                                    contentApproved: undefined,
                                  };
                                  return next;
                                })}
                                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg hover:bg-th-surface-2 border border-th-border-strong text-th-text-muted text-[11px] font-medium transition-colors cursor-pointer"
                              >
                                {t('assistant.cancelEdit')}
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
onClick={() => setTurns((prev) => {
                                  const next = [...prev];
                                  const cur = next[idx];
                                  if (!isContentMarketingTurn(cur)) return prev;
                                  next[idx] = {
                                    ...cur,
                                    isEditing: true,
                                    contentApproved: cur.contentFinal,
                                  };
                                  return next;
                                })}
                              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-th-surface-2 hover:bg-th-surface-2 border border-th-border-strong text-th-text text-[11px] font-medium transition-colors cursor-pointer"
                            >
                              <PencilLine className="w-3 h-3" />{t('assistant.editDraft')}
                            </button>
                          )
                        )}
                        {turn.saveError && (
                          <span className="text-th-danger-text text-[11px]">{turn.saveError}</span>
                        )}
                      </>
                    )}

                    {hasRole('SALES_MANAGER', 'SYSTEM_ADMIN') &&
                      turn.kind === 'qa' &&
                      turn.data?.message_id && (
                        <button
                          type="button"
                          onClick={() => setViewerMessageId(turn.data!.message_id!)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-th-surface-2 hover:bg-th-surface-2 border border-th-border-strong text-th-text text-[11px] font-medium transition-colors cursor-pointer"
                          title={t('assistant.contextTitle')}
                        >
                          <Eye className="w-3 h-3" />{t('assistant.contextBtn')}
                        </button>
                      )}
                  </div>
                )}

                {/* Source panel opens inline under its own answer only. */}
                {turn.role === 'assistant' && sourcesOpenIdx === idx && (
                  <div className="mt-2">
                    {turn.citations && turn.citations.length > 0 ? (
                      <CitationPanel citations={turn.citations} />
                    ) : (
                      <div
                        data-testid="sources-empty"
                        className="text-[11px] text-th-text-muted border-t border-th-border pt-2"
                      >
                        {t('citationPanel.empty')}
                      </div>
                    )}
                  </div>
                )}

                {/* Clipboard error - shown only under the turn that was clicked */}
                {copyError && (
                  <div
                    className="mt-2 text-[11px] text-th-danger-text bg-th-danger/10 border border-th-danger/30 rounded-lg px-2.5 py-1.5 inline-flex items-center gap-2"
                    role="alert"
                  >
                    <span>{copyError}</span>
                    <button
                      type="button"
                      onClick={() => setCopyError(null)}
                      className="text-th-danger-text hover:text-red-300 underline-offset-2 hover:underline cursor-pointer"
                    >
                      {t('common.dismiss', 'Bỏ qua')}
                    </button>
                  </div>
                )}
              </div>
            </div>
          ))}

          {/* Loading indicator */}
          {isRunning && (
            <div className="flex justify-start">
              <div className="inline-flex items-center gap-2 bg-th-surface-1 border border-th-border-strong rounded-full px-3.5 py-2 text-xs text-th-text-muted">
                <Loader2 className="w-3.5 h-3.5 animate-spin text-th-primary" />
                <span>{t('assistant.loadingThinking')}</span>
                {pendingQuery && (
                  <span className="text-th-text-faint italic line-clamp-1 max-w-[16rem] truncate">
                    {pendingQuery}
                  </span>
                )}
              </div>
            </div>
          )}
        </div>
        <div ref={messagesEndRef} />
      </div>

      {/* ---- Error bar ---- */}
      {error && (
        <div className="shrink-0 mb-2 rounded-xl border border-th-danger/30 bg-th-danger/10 px-4 py-2.5 text-xs text-th-danger-text">
          {error}
        </div>
      )}
      {restoreFailed && (
        <div className="shrink-0 mb-2 rounded-xl border border-th-warning/30 bg-th-warning/10 px-4 py-2.5 text-xs text-amber-200">
          {t(
            'assistant.restoreFailed',
            'Không mở lại được cuộc trò chuyện cũ. Đã bắt đầu cuộc trò chuyện mới.',
          )}
        </div>
      )}

      {/* ---- Clarification buttons ---- */}
      {clarificationData && mode === 'qa' && (
        <div className="shrink-0 mb-2 bg-th-surface-1 border border-th-warning/30 rounded-xl p-4 space-y-3">
          <div className="text-xs text-amber-200 font-semibold">
            {clarificationData.reason ||
              t('assistant.clarificationPrompt', 'Vui lòng chọn một tùy chọn:')}
          </div>
          <div className="flex flex-wrap gap-2">
            {clarificationData.candidates.map((c, i) => {
              const isProductPick = (clarificationData as any)?.field === 'product';
              const label = isProductPick
                ? ((c as any).product_name || `Tùy chọn ${i + 1}`)
                : [
                c.storage || '',
                c.color || '',
                c.price != null ? c.price.toLocaleString('vi-VN') + 'đ' : '',
              ]
                .filter(Boolean)
                .join(' · ');
              const disabled = isProductPick ? false : (c.price == null || c.price <= 0);
              const optId = (c as any).option_id || (c as any).product_id || (c as any).variant_sku || '';
              return (
                <button
                  key={(c as any).option_id || (c as any).product_id || (c as any).variant_sku || i}
                  type="button"
                  disabled={disabled || isRunning}
                  onClick={() => {
                    if (isRunning) return;
                    const clarId = (clarificationData as any)?.clarification_id ?? null;
                    if (isProductPick) {
                      sendQa((c as any).product_name || label, {
                        clarification_id: clarId,
                        option_id: optId || null,
                        selected_product_id: (c as any).product_id || optId || null,
                      });
                      return;
                    }
                    sendQa(
                      (c.storage ? 'bản ' + c.storage + ' ' : '') +
                      (c.color ? c.color + ' ' : '') +
                      (c.price != null && c.price > 0
                        ? 'giá ' + c.price.toLocaleString('vi-VN') + 'đ'
                        : ''),
                      { clarification_id: clarId, option_id: optId || null },
                    );
                  }}
                  className="px-3.5 py-2 bg-th-surface-2 hover:bg-th-surface-2 disabled:bg-th-bg disabled:text-th-text-faint text-th-text text-xs rounded-full border border-th-border-strong font-medium transition-colors disabled:cursor-not-allowed cursor-pointer"
                >
                  {label || `Tùy chọn ${i + 1}`}
                </button>
              );
            })}
          </div>
          <div className="flex flex-wrap gap-2 pt-1">
            <button
              type="button"
              disabled={isRunning}
              onClick={() => {
                if (isRunning) return;
                const clarId = (clarificationData as any)?.clarification_id ?? null;
                sendQa('Bỏ qua lựa chọn', { clarification_id: clarId, is_skip: true });
              }}
              className="px-3 py-1.5 text-xs rounded-full border border-th-border-strong text-th-text-muted hover:text-th-text disabled:cursor-not-allowed cursor-pointer"
            >
              {t('assistant.clarificationSkip', 'Bỏ qua')}
            </button>
            {!clarCustomOpen ? (
              <button
                type="button"
                disabled={isRunning}
                onClick={() => setClarCustomOpen(true)}
                className="px-3 py-1.5 text-xs rounded-full border border-th-border-strong text-th-text-muted hover:text-th-text disabled:cursor-not-allowed cursor-pointer"
              >
                {t('assistant.clarificationCustom', 'Nhập khác')}
              </button>
            ) : (
              <div className="flex gap-2 items-center w-full">
                <input
                  value={clarCustomText}
                  onChange={(e) => setClarCustomText(e.target.value)}
                  placeholder={t('assistant.clarificationCustomPh', 'Nhập dung lượng / màu / nhu cầu khác…')}
                  className="flex-1 px-3 py-1.5 text-xs rounded-full bg-th-bg border border-th-border-strong text-th-text outline-none"
                />
                <button
                  type="button"
                  disabled={isRunning || !clarCustomText.trim()}
                  onClick={() => {
                    if (isRunning) return;
                    const v = clarCustomText.trim();
                    if (!v) return;
                    const clarId = (clarificationData as any)?.clarification_id ?? null;
                    setClarCustomOpen(false);
                    setClarCustomText('');
                    sendQa(v, { clarification_id: clarId, custom_input: v });
                  }}
                  className="px-3 py-1.5 text-xs rounded-full bg-th-primary text-white disabled:opacity-50 cursor-pointer"
                >
                  {t('common.send', 'Gửi')}
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ---- Marketing product confirmation ----
          Rendered only when the server could not pick a single target
          from the message. Every chip is a real catalogue product. */}
      {marketingCandidates.length > 0 && mode === 'marketing' && (
        <div className="shrink-0 mb-2 flex flex-wrap gap-2" data-testid="marketing-candidates">
          {marketingCandidates.map((c) => (
            <button
              key={c.productId}
              type="button"
              disabled={isRunning}
              data-testid={`marketing-candidate-${c.productId}`}
              onClick={() => {
                setMarketingCandidates([]);
                sendContent(marketingRetryTopic, c.productId);
              }}
              className="px-3.5 py-2 bg-th-surface-2 hover:bg-th-surface-2 disabled:text-th-text-faint text-th-text text-xs rounded-full border border-th-border-strong font-medium transition-colors disabled:cursor-not-allowed cursor-pointer"
            >
              {c.label}
            </button>
          ))}
        </div>
      )}

      {/* ---- Unified pill composer ----
          One rounded container: [ Chức năng ] [ textarea ......... ] [ ➤ ]
          Everything lives inside the --th-surface-1 fill with a
          --th-border-strong outline. No separate dropdown above the
          input, no standalone mode tabs. */}
      <div className="assistant-composer">
        <div
          ref={composerRef}
          data-testid="composer-pill"
          className="relative flex items-end gap-2 bg-th-surface-1 border border-th-border-strong rounded-full pl-2 pr-2 py-2 min-h-[56px]"
        >
          {/* Function picker (left, inside the pill) */}
          <button
            ref={functionTriggerRef}
            type="button"
            data-testid="function-trigger"
            onClick={() => setFunctionMenuOpen((v) => !v)}
            aria-haspopup="menu"
            aria-expanded={functionMenuOpen}
            aria-label={t('assistant.functionLabel')}
            className={`shrink-0 h-10 px-3 sm:px-3.5 inline-flex items-center gap-1.5 rounded-full text-[13px] font-medium transition-colors cursor-pointer ${
              functionMenuOpen || mode !== 'qa'
                ? 'bg-th-primary-soft text-blue-300'
                : 'text-th-text-muted hover:bg-th-surface-2 hover:text-th-text'
            }`}
          >
            <Settings2 className="w-4 h-4 shrink-0" />
            <span className="whitespace-nowrap max-w-[7.5rem] truncate">
              {functionButtonLabel}
            </span>
          </button>

          {/* Upward-anchored function popover */}
          {functionMenuOpen && (
            <FunctionMenu
              labels={functionMenuLabels}
              value={mode}
              tone={contentTone}
              onSelect={(next) => {
                changeMode(next);
                setFunctionMenuOpen(false);
              }}
              onSelectTone={(next) => setContentTone(next)}
              onClose={() => setFunctionMenuOpen(false)}
              anchorRef={functionTriggerRef}
            />
          )}

          {/* Auto-growing textarea */}
          <textarea
            ref={textareaRef}
            data-testid="composer-input"
            rows={1}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onCompositionStart={() => {
              composingRef.current = true;
            }}
            onCompositionEnd={() => {
              composingRef.current = false;
            }}
            onKeyDown={(e) => {
              // IME composition (Vietnamese Telex) - Enter must NOT send.
              if (
                e.key === 'Enter' &&
                !e.shiftKey &&
                !composingRef.current &&
                !e.nativeEvent.isComposing
              ) {
                e.preventDefault();
                if (input.trim()) send(input);
              }
            }}
            placeholder={inputPlaceholder}
            className="flex-1 min-w-0 bg-transparent border-none outline-none resize-none text-[15px] leading-relaxed text-th-text placeholder-th-text-faint py-2.5 max-h-[160px]"
            style={{ scrollbarWidth: 'thin' }}
          />

          {/* Circular primary send / stop button — one container, the icon
              morphs between Send and Square so the frame never jumps. */}
          <button
            type={isRunning ? 'button' : 'submit'}
            data-testid={isRunning ? 'stop-btn' : 'send-btn'}
            disabled={!isRunning && !input.trim()}
            title={isRunning ? t('assistant.stopTitle', 'Dừng') : t('assistant.sendTitle')}
            aria-label={isRunning ? t('assistant.stopTitle', 'Dừng') : t('assistant.sendTitle')}
            onClick={(e) => {
              e.preventDefault();
              if (isRunning) {
                stopRunning();
                return;
              }
              if (input.trim()) send(input);
            }}
            className="w-10 h-10 shrink-0 rounded-full bg-th-primary text-white hover:bg-th-primary-hover disabled:bg-th-surface-2 disabled:text-th-text-faint transition-colors flex items-center justify-center cursor-pointer disabled:cursor-not-allowed"
          >
            <MorphIcon
              icon={isRunning ? SquareIcon : SendIcon}
              size={16}
              strokeWidth={2}
              reducedMotion="user"
              label={isRunning ? t('assistant.stopTitle', 'Dừng') : t('assistant.sendTitle')}
            />
          </button>
        </div>

        {/* Hint line under the pill - subtle, never a heavy footer. */}
        {mode === 'content' && (
          <p className="mt-2 px-4 text-[11px] text-th-text-faint text-center">
            {t('assistant.replyHint')}
          </p>
        )}
        {draftAppendNotice && (
          <p className="mt-2 px-4 text-[11px] text-th-text-faint text-center">
            {t('assistant.suggestionAppended', 'Đã thêm gợi ý vào nội dung đang soạn.')}
          </p>
        )}
        {/* AI disclaimer: appears once, after the first user message of the
            open conversation, inside the composer layout. */}
        {turns.some((turn) => turn.role === 'user') && (
          <p className="mt-2 px-4 text-[11px] text-th-text-faint text-center">
            {t('assistant.disclaimer')}
          </p>
        )}
      </div>

      {/* Context viewer modal */}
      {viewerMessageId && (
        <ContextViewer messageId={viewerMessageId} onClose={() => setViewerMessageId(null)} />
      )}
    </div>
  );
};
