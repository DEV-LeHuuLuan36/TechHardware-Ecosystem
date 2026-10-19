import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Bot,
  Check,
  ClipboardCopy,
  Eye,
  Loader2,
  Megaphone,
  PencilLine,
  Save,
  Search,
  Send,
  Sparkles,
  Square,
  ThumbsDown,
  ThumbsUp,
  RotateCcw,
  X,
} from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { assistantAPI, contentAPI, getErrorMessage, marketingAPI } from '../services/api';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import type {
  AssistantAskResponse,
  AssistantCitation,
} from '../types';
import { CitationPanel } from '../components/CitationPanel';
import { ContextViewer } from '../components/ContextViewer';
import { ModeBadge, NoDataBanner } from '../components/ModeBadge';
import {
  RUN_SLOT_KEYS,
  AssistantChatRequest,
  AssistantChatResult,
  ContentConsultRequest,
  ContentConsultResult,
  MarketingConsultRequest,
  MarketingConsultResult,
} from '../context/RunStore/store';
import { useRunSlot, useRunActions } from '../context/RunStore/useRunStore';

type ChatTurn =
  | {
      kind: 'qa';
      role: 'user' | 'assistant';
      content: string;
      data?: AssistantAskResponse;
      feedback?: 'up' | 'down' | 'sending' | 'failed' | null;
      citations?: AssistantCitation[];
    }
  | {
      kind: 'content' | 'marketing';
      role: 'user' | 'assistant';
      content: string;
      draftId: string;
      contentGenerated: string;
      contentFinal: string;
      specWarnings?: string[];
      isEditing?: boolean;
      isSaving?: boolean;
      saveError?: string | null;
      data?: AssistantAskResponse;
      feedback?: 'up' | 'down' | 'sending' | 'failed' | null;
      citations?: AssistantCitation[];
    };

type AssistantMode = 'qa' | 'content' | 'marketing';

type ContentType =
  | 'customer_reply'
  | 'quote_email'
  | 'cskh_script'
  | 'marketing_post'
  | 'marketing_description';

type ContentTone =
  | 'friendly'
  | 'formal'
  | 'concise'
  | 'persuasive'
  | 'informative'
  | 'playful';

const CONTENT_MODE_OPTIONS: Array<{
  value: 'customer_reply' | 'quote_email' | 'cskh_script';
  labelKey: string;
}> = [
  { value: 'customer_reply', labelKey: 'assistant.typeCustomerReply' },
  { value: 'quote_email', labelKey: 'assistant.typeQuoteEmail' },
  { value: 'cskh_script', labelKey: 'assistant.typeCskhScript' },
];

const MARKETING_MODE_OPTIONS: Array<{
  value: 'marketing_post' | 'marketing_description';
  labelKey: string;
}> = [
  { value: 'marketing_post', labelKey: 'assistant.typeMarketingPost' },
  { value: 'marketing_description', labelKey: 'assistant.typeMarketingDescription' },
];

const CONTENT_TONE_OPTIONS: Array<{ value: ContentTone; labelKey: string }> = [
  { value: 'friendly', labelKey: 'assistant.toneFriendly' },
  { value: 'formal', labelKey: 'assistant.toneFormal' },
  { value: 'concise', labelKey: 'assistant.toneConcise' },
];

const MARKETING_TONE_OPTIONS: Array<{ value: ContentTone; labelKey: string }> = [
  { value: 'friendly', labelKey: 'assistant.toneFriendly' },
  { value: 'formal', labelKey: 'assistant.toneFormal' },
  { value: 'concise', labelKey: 'assistant.toneConcise' },
  { value: 'persuasive', labelKey: 'assistant.tonePersuasive' },
  { value: 'informative', labelKey: 'assistant.toneInformative' },
  { value: 'playful', labelKey: 'assistant.tonePlayful' },
];

interface MarketingProduct {
  id: string;
  name: string;
  brand: string;
  model_family?: string | null;
  list_price?: number | null;
  variant_label?: string | null;
}

function parseModeFromUrl(value: string | null): AssistantMode {
  if (value === 'content') return 'content';
  if (value === 'marketing') return 'marketing';
  return 'qa';
}

function isContentMarketingTurn(turn: ChatTurn): turn is Extract<ChatTurn, { kind: 'content' | 'marketing' }> {
  return turn.kind === 'content' || turn.kind === 'marketing';
}

function assistantModeForType(t: ContentType): AssistantMode {
  if (t === 'marketing_post' || t === 'marketing_description') return 'marketing';
  return 'content';
}

function contentTypeLabelKey(t: ContentType): string {
  if (t === 'marketing_post') return 'assistant.typeMarketingPost';
  if (t === 'marketing_description') return 'assistant.typeMarketingDescription';
  if (t === 'quote_email') return 'assistant.typeQuoteEmail';
  if (t === 'cskh_script') return 'assistant.typeCskhScript';
  return 'assistant.typeCustomerReply';
}

export const Assistant: React.FC = () => {
  const { t } = useTranslation();
  const { hasRole, user } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const search = location.search;

  const [mode, setMode] = useState<AssistantMode>(() => {
    const params = new URLSearchParams(search);
    return parseModeFromUrl(params.get('mode'));
  });

  // Re-sync mode when the URL changes (e.g. user clicks a footer
  // link to /assistant?mode=content).
  useEffect(() => {
    const params = new URLSearchParams(search);
    const next = parseModeFromUrl(params.get('mode'));
    setMode((prev) => (prev === next ? prev : next));
  }, [search]);

  // Mode-specific form state.
  const [contentType, setContentType] = useState<ContentType>('customer_reply');
  const [contentTone, setContentTone] = useState<ContentTone>('friendly');
  const [marketingProductId, setMarketingProductId] = useState('');
  const [marketingProducts, setMarketingProducts] = useState<MarketingProduct[]>([]);
  const [marketingProductsLoading, setMarketingProductsLoading] = useState(false);
  const [marketingSearch, setMarketingSearch] = useState('');
  const [marketingProductError, setMarketingProductError] = useState<string | null>(null);

  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [viewerMessageId, setViewerMessageId] = useState<string | null>(null);
  const [suggestions, setSuggestions] = useState<string[] | null>(null);
  const [suggestionNonce, setSuggestionNonce] = useState(0);
  const [suggestionLoadFailed, setSuggestionLoadFailed] = useState<boolean>(false);
  const [catalogueProductCount, setCatalogueProductCount] = useState<number | null>(null);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [clarificationData, setClarificationData] = useState<NonNullable<AssistantAskResponse['needs_clarification']> | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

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

  // Scroll to bottom when turns change or a slot is streaming.
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [turns, isRunning]);

  // Load marketing target products on demand.
  useEffect(() => {
    if (mode !== 'marketing') return;
    if (marketingProducts.length > 0) return;
    let cancelled = false;
    setMarketingProductError(null);
    setMarketingProductsLoading(true);
    marketingAPI
      .listTargetProducts()
      .then((res) => {
        if (cancelled) return;
        const items = ((res.data as { items?: MarketingProduct[] })?.items ||
          []) as MarketingProduct[];
        setMarketingProducts(items);
        if (items.length === 0) {
          setMarketingProductError(
            t('assistant.draftLoadFailed', 'Không tải được sản phẩm để chọn. Thử lại sau.'),
          );
        }
      })
      .catch(() => {
        if (cancelled) return;
        setMarketingProductError(
          t('assistant.draftLoadFailed', 'Không tải được sản phẩm để chọn. Thử lại sau.'),
        );
      })
      .finally(() => {
        if (!cancelled) setMarketingProductsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [mode, marketingProducts.length, t]);

  // Load in-context suggestions on mount and when the user starts a new
  // chat. The backend pulls from the current catalogue snapshot — the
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

  // Keep the content type's mode consistent. If the user is in
  // marketing mode, restrict the picker to marketing types. If in
  // content mode, restrict to non-marketing types. Switching modes
  // does NOT auto-send a request.
  useEffect(() => {
    if (mode === 'content' && (contentType === 'marketing_post' || contentType === 'marketing_description')) {
      setContentType('customer_reply');
    }
    if (mode === 'marketing' && contentType !== 'marketing_post' && contentType !== 'marketing_description') {
      setContentType('marketing_post');
    }
  }, [mode, contentType]);

  const stopRunning = () => {
    if (mode === 'qa') actions.cancel(RUN_SLOT_KEYS.assistant);
    else actions.cancel(RUN_SLOT_KEYS.marketing);
  };

  // ---- QA send ----
  const sendQa = async (text: string) => {
    const query = text.trim();
    if (!query) return;
    setError(null);
    setInput('');

    const started = actions.begin(RUN_SLOT_KEYS.assistant, { query } as AssistantChatRequest);
    if (!started) return;
    setTurns((prev) => [...prev, { kind: 'qa', role: 'user', content: query }]);
    try {
      const res = await assistantAPI.ask(
        { query, qty: 1, mode: 'assistant', conversation_id: conversationId },
        { signal: started.abortController.signal },
      );
      const data = res.data as AssistantAskResponse;
      if (data.conversation_id) setConversationId(data.conversation_id);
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
      actions.finish(RUN_SLOT_KEYS.assistant, result);
      setTurns((prev) => {
        if (prev.length > 0 && prev[prev.length - 1].role === 'assistant') return prev;
        return [
          ...prev,
          {
            kind: 'qa',
            role: 'assistant',
            content: data.answer,
            data,
            citations: enriched,
          },
        ];
      });
    } catch (e: any) {
      if (e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError') {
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
      actions.fail(RUN_SLOT_KEYS.assistant, detail);
      setTurns((prev) => [...prev, { kind: 'qa', role: 'assistant', content: t('assistant.fallbackError') }]);
    }
  };

  // ---- Content / Marketing send ----
  const sendContent = async (text: string) => {
    const query = text.trim();
    if (!query) {
      setError(t('assistant.validationMissingQuery'));
      return;
    }
    if (mode === 'marketing' && !marketingProductId) {
      setError(t('assistant.validationMissingProduct'));
      return;
    }
    setError(null);
    setInput('');

    const isMarketing = mode === 'marketing';
    const slotKey = isMarketing ? RUN_SLOT_KEYS.marketing : RUN_SLOT_KEYS.assistant;
    const reqPayload: ContentConsultRequest | MarketingConsultRequest = isMarketing
      ? ({
          contentType,
          productId: marketingProductId,
          topic: query,
          tone: contentTone,
        } as MarketingConsultRequest)
      : ({
          contentType,
          sourceQuery: query,
          tone: contentTone,
        } as ContentConsultRequest);

    const started = actions.begin(slotKey, reqPayload as unknown as AssistantChatRequest);
    if (!started) return;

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
      const res = await contentAPI.consult(
        isMarketing
          ? {
              content_type: contentType as
                | 'marketing_post'
                | 'marketing_description',
              product_id: marketingProductId,
              topic: query,
              tone: contentTone,
            }
          : {
              content_type: contentType as
                | 'customer_reply'
                | 'quote_email'
                | 'cskh_script',
              source_query: query,
              tone: contentTone,
            },
        { signal: started.abortController.signal },
      );
      const data = res.data as {
        id: string;
        content: string;
        content_generated: string;
        source_query: string;
        spec_warnings?: string[];
        warnings?: string[];
      };

      const result = isMarketing
        ? ({
            id: data.id,
            content_generated: data.content_generated,
            spec_warnings: data.spec_warnings || data.warnings || [],
          } as MarketingConsultResult)
        : ({
            id: data.id,
            content_generated: data.content_generated,
          } as ContentConsultResult);
      actions.finish(slotKey, result as unknown as AssistantChatResult);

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
        },
      ]);
    }
  };

  // Public send dispatcher used by the input form.
  const send = (text: string) => {
    if (mode === 'qa') return sendQa(text);
    return sendContent(text);
  };

  // ---- Feedback ----
  // Sends a Sales thumbs-up/down for a single assistant answer
  // bubble. Works for both QA answers (uses ``message_id``) and
  // content / marketing drafts (uses ``draftId``). The same UX
  // rules apply to both kinds:
  //   - click an unselected thumb  ->  save that rating
  //   - click the selected thumb   ->  clear the rating
  //   - click the other thumb      ->  switch the rating
  //   - save failure               ->  restore the previous rating
  //   - reload                     ->  rating stays persisted on the
  //                                   server, so we re-fetch when
  //                                   the conversation is restored
  //                                   from history.
  const submitFeedback = async (
    turnIdx: number,
    rating: 'up' | 'down' | null,
  ) => {
    const turn = turns[turnIdx];
    if (!turn) return;
    if (!isContentMarketingTurn(turn) && turn.kind !== 'qa') return;

    // Figure out what the server should store. Toggling the same
    // rating means "clear", clicking the other thumb means "switch".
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

    // QA needs a server-side message_id; drafts need a saved
    // draftId. Without either we cannot persist the rating.
    if (isContentMarketingTurn(turn) && !draftId) {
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

    // Optimistic update with a "sending" marker so the UI reflects
    // the in-flight call and any retry / double-click is rejected.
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
      // Restore the previous rating so the bubble reflects what
      // is actually persisted on the server.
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
    if (!turn || !isContentMarketingTurn(turn) || !turn.draftId) return;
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

  const handleClear = () => {
    setTurns([]);
    setError(null);
    setSuggestionNonce((n) => n + 1);
    setConversationId(null);
    setClarificationData(null);
  };

  const changeMode = (next: AssistantMode) => {
    setMode(next);
    const params = new URLSearchParams(location.search);
    if (next === 'qa') params.delete('mode');
    else params.set('mode', next);
    const qs = params.toString();
    navigate(qs ? `/assistant?${qs}` : '/assistant', { replace: true });
  };

  const inputPlaceholder = (() => {
    if (mode === 'content') return t('assistant.inputPlaceholderContent');
    if (mode === 'marketing') return t('assistant.inputPlaceholderMarketing');
    return t('assistant.inputPlaceholder');
  })();

  // -- Copy-to-clipboard helper
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);
  const handleCopy = async (idx: number, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedIdx(idx);
      setTimeout(() => setCopiedIdx((p) => (p === idx ? null : p)), 1500);
    } catch {
      // ignore
    }
  };

  // -- Marketing product search
  const filteredMarketingProducts = useMemo(() => {
    if (!marketingSearch.trim()) return marketingProducts.slice(0, 30);
    const q = marketingSearch.trim().toLowerCase();
    return marketingProducts
      .filter(
        (p) =>
          p.name.toLowerCase().includes(q) ||
          p.brand.toLowerCase().includes(q) ||
          (p.model_family || '').toLowerCase().includes(q),
      )
      .slice(0, 30);
  }, [marketingProducts, marketingSearch]);

  return (
    <div className="max-w-4xl mx-auto px-4 py-3 w-full flex flex-col flex-1 min-h-0">
      {/* Compact title — single line so the working area keeps the
          largest possible height for the chat. Title is fixed to
          "Trợ lý Sales" per task §5.2; no model / "có căn cứ" suffix. */}
      <div className="flex items-center justify-between gap-2">
        <h1 className="text-base sm:text-lg font-bold text-slate-100 truncate">
          {t('assistant.title')}
        </h1>
        <button
          type="button"
          onClick={handleClear}
          className="p-1.5 rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800 transition-colors shrink-0"
          title={t('assistant.clearTitle')}
          aria-label={t('assistant.clearTitle')}
        >
          <RotateCcw className="w-4 h-4" />
        </button>
      </div>

      {/* Chat card — flex column so the message list scrolls while
          the input bar is pinned to the bottom of the work area. */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/50 flex-1 min-h-0 mt-3 flex flex-col">
        <div className="flex-1 min-h-0 overflow-y-auto pr-1 space-y-3 p-3">
          {/* Empty state — shown only for QA mode; content/marketing
              modes still render the suggestions hint via the message
              list, but to keep the working area compact we render
              them inside the same scrollable container. */}
          {turns.length === 0 && mode === 'qa' && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 text-center space-y-3">
              <p className="text-xs text-slate-300">
                {t('assistant.emptyStateLead')}
              </p>
              <div className="flex flex-wrap justify-center gap-2">
                {suggestions === null ? (
                  <span className="text-xs text-slate-500 italic">…</span>
                ) : suggestionLoadFailed ? (
                  <span className="text-xs text-rose-400">
                    {t('assistant.suggestionsLoadError', 'Không tải được gợi ý, thử lại sau.')}
                  </span>
                ) : suggestions.length === 0 ? (
                  (catalogueProductCount ?? 0) > 0 ? (
                    <span className="text-xs text-slate-500 italic">
                      {t('assistant.suggestionsNone', 'Chưa có gợi ý phù hợp cho chế độ hiện tại.')}
                    </span>
                  ) : (
                    <span className="text-xs text-slate-500 italic">
                      {t('assistant.noProductsInKb', 'Chưa có sản phẩm trong kho tri thức.')}
                    </span>
                  )
                ) : (
                  suggestions.map((s, i) => (
                    <button
                      key={i}
                      type="button"
                      onClick={() => sendQa(s)}
                      disabled={isRunning}
                      className="text-xs bg-slate-800 hover:bg-slate-700 hover:text-cyan-300 text-slate-300 border border-slate-700 rounded-full px-3 py-1.5 transition-all disabled:opacity-50"
                    >
                      {s}
                    </button>
                  ))
                )}
              </div>
            </div>
          )}
          {turns.map((turn, idx) => (
            <div
              key={idx}
              className={`flex gap-3 ${turn.role === 'user' ? 'justify-end' : 'justify-start'}`}
            >
              {turn.role === 'assistant' && (
                <div className="w-9 h-9 rounded-lg bg-blue-600/20 border border-blue-500/30 flex items-center justify-center text-blue-400 shrink-0">
                  <Sparkles className="w-4 h-4" />
                </div>
              )}
              <div
                className={`relative max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                  turn.role === 'user'
                    ? 'bg-blue-600 text-white shadow-md'
                    : 'bg-slate-800/90 text-slate-200 border border-slate-700/80 shadow'
                }`}
              >
                {turn.role === 'assistant' && turn.data && (
                  <div className="mb-2 flex items-center gap-2 flex-wrap">
                    <ModeBadge mode={turn.data.mode} outcome={turn.data.outcome} compact />
                    {turn.data.outcome === 'CORRECTED' &&
                      turn.data.corrected_fields &&
                      turn.data.corrected_fields.length > 0 && (
                        <span className="text-[10px] text-amber-300/90">
                          {t('assistant.correctedNotice', 'Đã sửa {n} số liệu cho khớp')
                            .replace('{n}', String(turn.data.corrected_fields.length))}
                        </span>
                      )}
                  </div>
                )}

                {isContentMarketingTurn(turn) && turn.role === 'assistant' && (
                  <div className="mb-2 flex items-center gap-2 flex-wrap text-[10px]">
                    <span className="px-2 py-0.5 rounded-full bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 font-semibold">
                      {t(contentTypeLabelKey(contentType))}
                    </span>
                    <span className="px-2 py-0.5 rounded-full bg-violet-500/15 text-violet-300 border border-violet-500/30">
                      {t(
                        contentTone === 'friendly'
                          ? 'assistant.toneFriendly'
                          : contentTone === 'formal'
                            ? 'assistant.toneFormal'
                            : contentTone === 'concise'
                              ? 'assistant.toneConcise'
                              : contentTone === 'persuasive'
                                ? 'assistant.tonePersuasive'
                                : contentTone === 'informative'
                                  ? 'assistant.toneInformative'
                                  : 'assistant.tonePlayful',
                      )}
                    </span>
                    {turn.contentFinal && turn.contentFinal !== turn.contentGenerated && (
                      <span className="px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                        {t('assistant.userDraftBadge')}
                      </span>
                    )}
                    {turn.contentFinal === turn.contentGenerated && turn.contentGenerated && (
                      <span className="px-2 py-0.5 rounded-full bg-slate-700/50 text-slate-300 border border-slate-600">
                        {t('assistant.aiDraftBadge')}
                      </span>
                    )}
                  </div>
                )}

                {isContentMarketingTurn(turn) && turn.role === 'assistant' && turn.specWarnings && turn.specWarnings.length > 0 && (
                  <div className="mb-2 text-[11px] text-amber-300/90 bg-amber-500/10 border border-amber-500/30 rounded-md p-2">
                    <div className="font-semibold mb-1">{t('assistant.specWarnings')}</div>
                    <ul className="list-disc pl-4 space-y-0.5">
                      {turn.specWarnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {isContentMarketingTurn(turn) && turn.role === 'assistant' && turn.isEditing ? (
                  <textarea
                    className="w-full bg-slate-950 border border-slate-700 rounded-md p-2 text-sm text-slate-100 min-h-[120px]"
                    value={turn.contentFinal}
                    onChange={(e) => updateDraft(idx, e.target.value)}
                    placeholder={t('assistant.draftPlaceholder')}
                  />
                ) : (
                  <div className="whitespace-pre-line text-sm">
                    {turn.content ||
                      (turn.role === 'assistant' && turn.kind === 'qa' && turn.data?.outcome === 'NO_DATA'
                        ? t('noData.title')
                        : '')}
                  </div>
                )}

                {turn.role === 'assistant' &&
                  turn.kind === 'qa' &&
                  turn.data?.outcome === 'NO_DATA' && <NoDataBanner />}

                {turn.role === 'assistant' &&
                  turn.kind === 'qa' &&
                  turn.citations &&
                  turn.citations.length > 0 && (
                    <CitationPanel citations={turn.citations} />
                  )}

                {turn.role === 'assistant' && (
                  <div className="mt-3 flex items-center gap-2 flex-wrap">
                    <div className="flex items-center gap-2 text-[11px] text-slate-400">
                      <span>{t('assistant.feedbackPrompt')}</span>
                      <button
                        type="button"
                        onClick={() => submitFeedback(idx, 'up')}
                        aria-label={t('assistant.feedbackUp')}
                        className={`p-1 rounded transition-colors ${
                          turn.feedback === 'up'
                            ? 'bg-emerald-500/20 text-emerald-300'
                            : 'hover:bg-slate-700 text-slate-400 hover:text-emerald-300'
                        }`}
                      >
                        <ThumbsUp className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => submitFeedback(idx, 'down')}
                        aria-label={t('assistant.feedbackDown')}
                        className={`p-1 rounded transition-colors ${
                          turn.feedback === 'down'
                            ? 'bg-rose-500/20 text-rose-300'
                            : 'hover:bg-slate-700 text-slate-400 hover:text-rose-300'
                        }`}
                      >
                        <ThumbsDown className="w-3.5 h-3.5" />
                      </button>
                      {turn.feedback === 'sending' && (
                        <span className="text-slate-500">{t('assistant.feedbackSending')}</span>
                      )}
                      {turn.feedback === 'failed' && (
                        <span className="text-rose-400">{t('assistant.feedbackFailed')}</span>
                      )}
                    </div>

                    {isContentMarketingTurn(turn) && (
                      <>
                        <button
                          type="button"
                          onClick={() => handleCopy(idx, turn.contentFinal || turn.content)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-700/60 hover:bg-slate-700 border border-slate-600 text-slate-200 text-[11px] font-medium transition-colors"
                        >
                          {copiedIdx === idx ? (
                            <>
                              <Check className="w-3 h-3" />
                              {t('assistant.copied')}
                            </>
                          ) : (
                            <>
                              <ClipboardCopy className="w-3 h-3" />
                              {t('assistant.copy')}
                            </>
                          )}
                        </button>
                        {turn.draftId && (
                          turn.isEditing ? (
                            <>
                              <button
                                type="button"
                                onClick={() => saveDraft(idx)}
                                disabled={turn.isSaving}
                                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-700 border border-emerald-700 text-white text-[11px] font-medium transition-colors"
                              >
                                {turn.isSaving ? (
                                  <Loader2 className="w-3 h-3 animate-spin" />
                                ) : (
                                  <Save className="w-3 h-3" />
                                )}
                                {t('assistant.saveDraft')}
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  setTurns((prev) => {
                                    const next = [...prev];
                                    const current = next[idx];
                                    if (!isContentMarketingTurn(current)) return prev;
                                    next[idx] = {
                                      ...current,
                                      isEditing: false,
                                      contentFinal: current.contentGenerated,
                                    };
                                    return next;
                                  });
                                }}
                                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-700/60 hover:bg-slate-700 border border-slate-600 text-slate-200 text-[11px] font-medium transition-colors"
                              >
                                {t('assistant.cancelEdit')}
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              onClick={() => {
                                setTurns((prev) => {
                                  const next = [...prev];
                                  const current = next[idx];
                                  if (!isContentMarketingTurn(current)) return prev;
                                  next[idx] = { ...current, isEditing: true };
                                  return next;
                                });
                              }}
                              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-cyan-500/10 hover:bg-cyan-500/20 border border-cyan-500/30 text-cyan-300 text-[11px] font-medium transition-colors"
                            >
                              <PencilLine className="w-3 h-3" />
                              {t('assistant.editDraft')}
                            </button>
                          )
                        )}
                        {turn.saveError && (
                          <span className="text-rose-400 text-[11px]">{turn.saveError}</span>
                        )}
                      </>
                    )}

                    {hasRole('SALES_MANAGER', 'SYSTEM_ADMIN') &&
                      turn.kind === 'qa' &&
                      turn.data?.message_id && (
                        <button
                          type="button"
                          onClick={() => setViewerMessageId(turn.data!.message_id!)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-cyan-500/10 hover:bg-cyan-500/20 border border-cyan-500/30 text-cyan-300 text-[11px] font-medium transition-colors"
                          title={t('assistant.contextTitle')}
                        >
                          <Eye className="w-3 h-3" />
                          {t('assistant.contextBtn')}
                        </button>
                      )}
                  </div>
                )}
              </div>
            </div>
          ))}
          {isRunning && (
            <div className="flex gap-3 justify-start">
              <div className="w-9 h-9 rounded-lg bg-blue-600/20 border border-blue-500/30 flex items-center justify-center text-blue-400 shrink-0">
                <Sparkles className="w-4 h-4 animate-spin" />
              </div>
              <div className="bg-slate-800/90 border border-slate-700 rounded-2xl px-4 py-3 text-xs text-slate-400">
                <span className="animate-pulse">{t('assistant.loadingThinking')}</span>
                {pendingQuery && (
                  <span className="ml-2 text-slate-500 italic line-clamp-1">{pendingQuery}</span>
                )}
              </div>
            </div>
          )}
          <div ref={messagesEndRef} />
        </div>

        {error && (
          <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300 m-3 mt-0">
            {error}
          </div>
        )}

        {clarificationData && mode === 'qa' && (
          <div className="m-3 mt-0 bg-slate-800/80 border border-amber-500/30 rounded-xl p-4 space-y-3">
            <div className="text-xs text-amber-300 font-semibold">
              {clarificationData.reason ||
                t('assistant.clarificationPrompt', 'Vui lòng chọn một tùy chọn:')}
            </div>
            <div className="flex flex-wrap gap-2">
              {clarificationData.candidates.map((c, i) => {
                const label = [
                  c.storage || '',
                  c.color || '',
                  c.price != null ? `${c.price.toLocaleString('vi-VN')}đ` : '',
                ]
                  .filter(Boolean)
                  .join(' · ');
                const disabled = c.price == null || c.price <= 0;
                return (
                  <button
                    key={i}
                    type="button"
                    disabled={disabled || isRunning}
                    onClick={() => {
                      const storagePart = c.storage ? `bản ${c.storage.replace(/\//g, '/')}` : '';
                      const pricePart =
                        c.price != null && c.price > 0
                          ? ` giá ${c.price.toLocaleString('vi-VN')}đ`
                          : '';
                      const pick = storagePart + pricePart;
                      setClarificationData(null);
                      sendQa(pick);
                    }}
                    className="px-4 py-2 bg-slate-700 hover:bg-slate-600 disabled:bg-slate-800 disabled:text-slate-500 text-slate-100 text-xs rounded-lg border border-slate-600 font-medium transition-colors disabled:cursor-not-allowed"
                  >
                    {label || `Tùy chọn ${i + 1}`}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Mode selector + advanced options — compact, sits right
            above the input bar so it never pushes the answer off
            screen. Switching modes never auto-sends and never wipes
            history (see changeMode / mode-switch effect). */}
        <div className="mx-3 mb-2 space-y-2">
          <div className="flex items-center gap-1.5 flex-wrap" role="tablist" aria-label={t('assistant.modeSelectorLabel', 'Chế độ trợ lý')}>
            {(['qa', 'content', 'marketing'] as AssistantMode[]).map((m) => {
              const isActive = mode === m;
              const Icon = m === 'qa' ? Sparkles : m === 'content' ? PencilLine : Megaphone;
              const labelKey =
                m === 'qa'
                  ? 'assistant.modeQa'
                  : m === 'content'
                    ? 'assistant.modeContent'
                    : 'assistant.modeMarketing';
              return (
                <button
                  key={m}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  onClick={() => changeMode(m)}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium transition-colors ${
                    isActive
                      ? 'bg-blue-600/20 border-blue-500/50 text-slate-100'
                      : 'bg-slate-900/60 border-slate-800 text-slate-300 hover:border-slate-700 hover:bg-slate-800/60'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5 shrink-0" />
                  <span>{t(labelKey)}</span>
                </button>
              );
            })}
          </div>

          {mode === 'content' && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <div>
                <label className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
                  {t('assistant.labelContentType')}
                </label>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {CONTENT_MODE_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setContentType(opt.value)}
                      className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${
                        contentType === opt.value
                          ? 'bg-cyan-500/20 border-cyan-500/50 text-cyan-200'
                          : 'bg-slate-900 border-slate-800 text-slate-300 hover:border-slate-700'
                      }`}
                    >
                      {t(opt.labelKey)}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <label className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
                  {t('assistant.labelTone')}
                </label>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {CONTENT_TONE_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setContentTone(opt.value)}
                      className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${
                        contentTone === opt.value
                          ? 'bg-violet-500/20 border-violet-500/50 text-violet-200'
                          : 'bg-slate-900 border-slate-800 text-slate-300 hover:border-slate-700'
                      }`}
                    >
                      {t(opt.labelKey)}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}

          {mode === 'marketing' && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <div>
                <label className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
                  {t('assistant.labelContentType')}
                </label>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {MARKETING_MODE_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setContentType(opt.value)}
                      className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${
                        contentType === opt.value
                          ? 'bg-cyan-500/20 border-cyan-500/50 text-cyan-200'
                          : 'bg-slate-900 border-slate-800 text-slate-300 hover:border-slate-700'
                      }`}
                    >
                      {t(opt.labelKey)}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <label className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
                  {t('assistant.labelTone')}
                </label>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {MARKETING_TONE_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setContentTone(opt.value)}
                      className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${
                        contentTone === opt.value
                          ? 'bg-violet-500/20 border-violet-500/50 text-violet-200'
                          : 'bg-slate-900 border-slate-800 text-slate-300 hover:border-slate-700'
                      }`}
                    >
                      {t(opt.labelKey)}
                    </button>
                  ))}
                </div>
              </div>
              <div className="sm:col-span-2">
                <label className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
                  {t('assistant.labelTargetProduct')}
                </label>
                <div className="mt-1 relative">
                  <div className="flex items-center gap-2 bg-slate-900 border border-slate-800 rounded-xl px-3 py-2">
                    <Search className="w-3.5 h-3.5 text-slate-500" />
                    <input
                      type="text"
                      value={marketingSearch}
                      onChange={(e) => setMarketingSearch(e.target.value)}
                      placeholder={t('assistant.labelProductSearchPlaceholder')}
                      className="flex-1 bg-transparent border-none outline-none text-sm text-slate-100 placeholder-slate-500"
                    />
                    {marketingSearch && (
                      <button
                        type="button"
                        onClick={() => setMarketingSearch('')}
                        className="p-1 text-slate-500 hover:text-slate-300"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                  <div className="mt-2 max-h-44 overflow-y-auto rounded-xl border border-slate-800 bg-slate-950/60 divide-y divide-slate-800">
                    {marketingProductsLoading ? (
                      <div className="px-3 py-2 text-xs text-slate-500 flex items-center gap-2">
                        <Loader2 className="w-3.5 h-3.5 animate-spin" /> {t('common.loading')}
                      </div>
                    ) : marketingProductError ? (
                      <div className="px-3 py-2 text-xs text-rose-400">{marketingProductError}</div>
                    ) : filteredMarketingProducts.length === 0 ? (
                      <div className="px-3 py-2 text-xs text-slate-500">
                        {t('assistant.noProductSelected')}
                      </div>
                    ) : (
                      filteredMarketingProducts.map((p) => (
                        <button
                          key={p.id}
                          type="button"
                          onClick={() => {
                            setMarketingProductId(p.id);
                            setMarketingSearch(
                              `${p.brand} · ${p.name}${p.variant_label ? ' · ' + p.variant_label : ''}`,
                            );
                          }}
                          className={`w-full flex items-center gap-2 px-3 py-2 text-left text-xs hover:bg-slate-800/70 ${
                            marketingProductId === p.id ? 'bg-blue-600/15' : ''
                          }`}
                        >
                          <div className="flex-1 min-w-0">
                            <div className="text-slate-200 font-medium truncate">
                              {p.brand} · {p.name}
                            </div>
                            {p.variant_label && (
                              <div className="text-[10px] text-slate-500 truncate">
                                {p.variant_label}
                              </div>
                            )}
                          </div>
                          {typeof p.list_price === 'number' && p.list_price > 0 && (
                            <div className="text-slate-400 shrink-0">
                              {p.list_price.toLocaleString('vi-VN')}đ
                            </div>
                          )}
                          {marketingProductId === p.id && (
                            <Check className="w-3.5 h-3.5 text-blue-300 shrink-0" />
                          )}
                        </button>
                      ))
                    )}
                  </div>
                  {marketingProductId && (
                    <div className="mt-1 text-[10px] text-slate-500">
                      {t('assistant.labelTargetProduct')}: {marketingProductId}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            send(input);
          }}
          className="m-3 mt-0 flex items-center gap-2 bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 shadow-lg"
        >
          <input
            type="text"
            placeholder={inputPlaceholder}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={isRunning}
            className="flex-1 bg-transparent border-none outline-none text-sm text-slate-100 placeholder-slate-500 px-2 py-1.5"
          />
          {isRunning ? (
            <button
              type="button"
              onClick={stopRunning}
              className="p-2 bg-rose-600 hover:bg-rose-500 text-white rounded-lg shadow transition-all flex items-center justify-center"
              title={t('assistant.stopTitle', 'Dừng')}
            >
              <Square className="w-4 h-4" />
            </button>
          ) : (
            <button
              type="submit"
              disabled={!input.trim()}
              className="p-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-600 text-white rounded-lg shadow transition-all flex items-center justify-center"
              title={t('assistant.sendTitle')}
            >
              <Send className="w-4 h-4" />
            </button>
          )}
        </form>
      </div>

      {viewerMessageId && (
        <ContextViewer
          messageId={viewerMessageId}
          onClose={() => setViewerMessageId(null)}
        />
      )}
    </div>
  );
};

export default Assistant;
