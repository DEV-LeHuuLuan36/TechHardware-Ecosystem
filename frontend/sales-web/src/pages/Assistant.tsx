import React, { useEffect, useRef, useState } from 'react';
import { Bot, Eye, Send, Sparkles, ThumbsDown, ThumbsUp, RotateCcw, Square } from 'lucide-react';
import { assistantAPI, getErrorMessage } from '../services/api';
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
} from '../context/RunStore/store';
import { useRunSlot, useRunActions } from '../context/RunStore/useRunStore';

interface ChatTurn {
  role: 'user' | 'assistant';
  content: string;
  data?: AssistantAskResponse;
  feedback?: 'up' | 'down' | 'sending' | 'failed';
  feedbackComment?: string;
  citations?: AssistantCitation[];
}

export const Assistant: React.FC = () => {
  const { t } = useTranslation();
  const { hasRole } = useAuth();
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [viewerMessageId, setViewerMessageId] = useState<string | null>(null);
  const [suggestions, setSuggestions] = useState<string[] | null>(null);
  const [suggestionNonce, setSuggestionNonce] = useState(0);
  // Distinguish "API call failed" from "API succeeded with empty list"
  // so the empty-state only says "Chưa có sản phẩm" when the catalogue
  // itself is empty. ``null`` = still loading, ``true`` = failed,
  // ``false`` = succeeded.
  const [suggestionLoadFailed, setSuggestionLoadFailed] = useState<boolean>(false);
  const [catalogueProductCount, setCatalogueProductCount] = useState<number | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  // App-level slot: keeps the request alive across route navigation.
  // StrictMode-safe: a second mount will see the slot already busy and
  // skip launching another request.
  const assistantSlot = useRunSlot(RUN_SLOT_KEYS.assistant);
  const actions = useRunActions();
  const pendingQuery = assistantSlot.request?.query ?? null;
  const isSlotRunning = assistantSlot.inProgress;
  const slotResult = assistantSlot.result;
  const syncedResultKey = useRef<string | null>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [turns, isSlotRunning]);

  // Load in-context suggestions on mount and whenever ``new chat``
  // is requested (the user gets a different set each time). The
  // backend seeds the random reshuffle with the user's id + the
  // current minute so two calls in quick succession never produce
  // an identical trio.
  useEffect(() => {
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
  }, [suggestionNonce]);

  const send = async (text: string) => {
    const query = text.trim();
    if (!query) return;
    setError(null);
    setInput('');

    const started = actions.begin(RUN_SLOT_KEYS.assistant, { query });
    if (!started) {
      // Slot already busy — StrictMode or rapid double-tap.
      return;
    }
    const next: ChatTurn[] = [...turns, { role: 'user', content: query }];
    setTurns(next);
    syncedResultKey.current = null;
    try {
      const res = await assistantAPI.ask(
        { query, qty: 1, mode: 'assistant' },
        { signal: started.abortController.signal },
      );
      const data = res.data as AssistantAskResponse;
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
        return [...prev, {
          role: 'assistant',
          content: data.answer,
          data,
          citations: enriched,
        }];
      });
      syncedResultKey.current = data.message_id ?? 'ok';
    } catch (e: any) {
      if (e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError') {
        // The slot was cancelled; remove the trailing user turn so the
        // conversation does not show a phantom question.
        setTurns((prev) => prev.slice(0, -1));
        return;
      }
      const detail = getErrorMessage(e, t('errors.unknown'));
      setError(t('assistant.connectionErrorPrefix', 'Không thể kết nối backend: {detail}').replace('{detail}', detail));
      actions.fail(RUN_SLOT_KEYS.assistant, detail);
      setTurns((prev) => [...prev, { role: 'assistant', content: t('assistant.fallbackError') }]);
    }
  };

  // On a fresh mount with a slot result we have not yet shown, append
  // the assistant turn so the chat history reflects the prior run.
  useEffect(() => {
    if (!slotResult) {
      syncedResultKey.current = null;
      return;
    }
    const r = slotResult as AssistantChatResult;
    if (syncedResultKey.current === (r.message_id ?? 'ok')) return;
    setTurns((prev) => {
      // Skip if the last turn already covers this result.
      const last = prev[prev.length - 1];
      if (last && last.role === 'assistant' && last.data?.message_id === r.message_id) return prev;
      return [...prev, {
        role: 'assistant',
        content: r.answer,
        data: {
          answer: r.answer,
          outcome: r.outcome,
          message_id: r.message_id,
        } as AssistantAskResponse,
        citations: (r.citations || []) as AssistantCitation[],
      }];
    });
    syncedResultKey.current = r.message_id ?? 'ok';
  }, [slotResult]);

  const submitFeedback = async (
    turnIdx: number,
    rating: 'up' | 'down',
    comment?: string,
  ) => {
    setTurns((prev) => {
      const updated = [...prev];
      const turn = { ...updated[turnIdx], feedback: 'sending' as const };
      if (comment !== undefined) turn.feedbackComment = comment;
      updated[turnIdx] = turn;
      return updated;
    });

    const turn = turns[turnIdx];
    const messageId = turn?.data?.message_id;
    if (!messageId) {
      setTurns((prev) => {
        const updated = [...prev];
        updated[turnIdx] = { ...updated[turnIdx], feedback: 'failed' };
        return updated;
      });
      return;
    }
    try {
      await assistantAPI.sendFeedback(messageId, { rating, comment });
      setTurns((prev) => {
        const updated = [...prev];
        updated[turnIdx] = { ...updated[turnIdx], feedback: rating };
        return updated;
      });
    } catch {
      setTurns((prev) => {
        const updated = [...prev];
        updated[turnIdx] = { ...updated[turnIdx], feedback: 'failed' };
        return updated;
      });
    }
  };

  const handleClear = () => {
    setTurns([]);
    setError(null);
    setSuggestionNonce((n) => n + 1);
  };

  return (
    <div className="max-w-4xl mx-auto px-4 py-6 w-full flex flex-col flex-1 min-h-0">
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 flex items-start gap-4">
        <div className="w-12 h-12 rounded-xl bg-gradient-to-br from-blue-600 via-indigo-600 to-cyan-500 flex items-center justify-center text-white shadow-lg shadow-blue-500/20 shrink-0">
          <Bot className="w-6 h-6" />
        </div>
        <div className="flex-1">
          <div className="flex items-center gap-2 flex-wrap">
            <h1 className="text-xl font-bold text-slate-100">{t('assistant.title')}</h1>
            <span className="text-[10px] bg-cyan-500/10 text-cyan-400 border border-cyan-500/20 px-2 py-0.5 rounded-full font-semibold flex items-center gap-1">
              <Sparkles className="w-2.5 h-2.5" /> {t('assistant.ollamaBadge')}
            </span>
          </div>
        </div>
        <button
          type="button"
          onClick={handleClear}
          className="p-2 rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800 transition-colors"
          title={t('assistant.clearTitle')}
        >
          <RotateCcw className="w-4 h-4" />
        </button>
      </div>

      {turns.length === 0 && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/40 p-6 text-center space-y-3">
          <p className="text-sm text-slate-300">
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
                  onClick={() => send(s)}
                  disabled={isSlotRunning}
                  className="text-xs bg-slate-800 hover:bg-slate-700 hover:text-cyan-300 text-slate-300 border border-slate-700 rounded-full px-3 py-1.5 transition-all disabled:opacity-50"
                >
                  {s}
                </button>
              ))
            )}
          </div>
        </div>
      )}

      <div className="rounded-2xl border border-slate-800 bg-slate-900/50 flex-1 min-h-0 mt-4 flex flex-col">
        <div className="flex-1 min-h-0 overflow-y-auto pr-1 space-y-3 p-3">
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
                {turn.data && (
                  <div className="mb-2 flex items-center gap-2">
                    <ModeBadge mode={turn.data.mode} outcome={turn.data.outcome} compact />
                    {turn.data.outcome === 'CORRECTED' && turn.data.corrected_fields && turn.data.corrected_fields.length > 0 && (
                      <span className="text-[10px] text-amber-300/90">
                        {t('assistant.correctedNotice', 'Đã sửa {n} số liệu cho khớp')
                          .replace('{n}', String(turn.data.corrected_fields.length))}
                      </span>
                    )}
                  </div>
                )}
                <div className="whitespace-pre-line text-sm">
                  {turn.content || (turn.data?.outcome === 'NO_DATA' ? t('noData.title') : '')}
                </div>
                {turn.role === 'assistant' && turn.data?.outcome === 'NO_DATA' && <NoDataBanner />}

                {turn.role === 'assistant' && turn.citations && turn.citations.length > 0 && (
                  <CitationPanel citations={turn.citations} />
                )}

                {turn.role === 'assistant' && turn.data && (
                  <div className="mt-3 flex items-center gap-2 flex-wrap">
                    <div className="flex items-center gap-2 text-[11px] text-slate-400">
                      <span>{t('assistant.feedbackPrompt')}</span>
                      <button
                        type="button"
                        onClick={() => submitFeedback(idx, 'up')}
                        disabled={turn.feedback === 'sending'}
                        aria-label={t('assistant.feedbackUp')}
                        className={`p-1 rounded transition-colors ${
                          turn.feedback === 'up'
                            ? 'bg-emerald-500/20 text-emerald-300'
                            : 'hover:bg-slate-700 text-slate-400 hover:text-emerald-300'
                        } disabled:opacity-50`}
                      >
                        <ThumbsUp className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => submitFeedback(idx, 'down')}
                        disabled={turn.feedback === 'sending'}
                        aria-label={t('assistant.feedbackDown')}
                        className={`p-1 rounded transition-colors ${
                          turn.feedback === 'down'
                            ? 'bg-rose-500/20 text-rose-300'
                            : 'hover:bg-slate-700 text-slate-400 hover:text-rose-300'
                        } disabled:opacity-50`}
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

                    {hasRole('SALES_MANAGER', 'SYSTEM_ADMIN') && turn.data?.message_id && (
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
          {isSlotRunning && (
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

        <form
          onSubmit={(e) => {
            e.preventDefault();
            send(input);
          }}
          className="m-3 mt-0 flex items-center gap-2 bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 shadow-lg"
        >
          <input
            type="text"
            placeholder={t('assistant.inputPlaceholder')}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={isSlotRunning}
            className="flex-1 bg-transparent border-none outline-none text-sm text-slate-100 placeholder-slate-500 px-2 py-1.5"
          />
          {isSlotRunning ? (
            <button
              type="button"
              onClick={() => actions.cancel(RUN_SLOT_KEYS.assistant)}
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
