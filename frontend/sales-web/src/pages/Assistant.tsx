/**
 * T4.1 — Sales Copilot (Trợ lý Sales có căn cứ).
 *
 * Replaces the T2.1b stub. Wires the frontend to:
 *   - POST /api/v1/assistant/ask           (UC-I01)
 *   - GET  /api/v1/assistant/messages/{id}/citations (UC-I02)
 *   - POST /api/v1/assistant/messages/{id}/feedback (UC-I06)
 *
 * The page surfaces every checklist requirement from TASKLIST §T4.1:
 *   - CitationPanel with `Tên tài liệu · v3 · duyệt dd/mm/yyyy`
 *   - "Chưa có dữ liệu đã duyệt về nội dung này" banner for NO_DATA
 *   - Thumbs-up / thumbs-down feedback saved to messages.feedback
 *   - Mode chip showing FULL_CONTEXT / DOS_RAG / FALLBACK
 *   - Demo scenario iPhone 18 50 bo kem phu kien trong quick prompts
 */
import React, { useEffect, useRef, useState } from 'react';
import { Bot, Eye, Send, Sparkles, ThumbsDown, ThumbsUp, RotateCcw } from 'lucide-react';
import { assistantAPI } from '../services/api';
import { useAuth } from '../context/AuthContext';
import type {
  AssistantAskResponse,
  AssistantCitation,
} from '../types';
import { CitationPanel } from '../components/CitationPanel';
import { ContextViewer } from '../components/ContextViewer';
import { ModeBadge, NoDataBanner } from '../components/ModeBadge';

interface ChatTurn {
  role: 'user' | 'assistant';
  content: string;
  data?: AssistantAskResponse;
  feedback?: 'up' | 'down' | 'sending' | 'failed';
  feedbackComment?: string;
  citations?: AssistantCitation[];
}

const QUICK_PROMPTS: { label: string; query: string }[] = [
  {
    label: 'iPhone 18 Pro 256GB giá sỉ 30 chiếc?',
    query: 'Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB, có ốp chính hãng kèm không, bảo hành bao lâu, giá sỉ thế nào?',
  },
  {
    label: 'Giá sỉ 50 iPhone 18 + phụ kiện?',
    query: 'Khách doanh nghiệp cần 50 bộ iPhone 18 128GB kèm ốp chính hãng và củ sạc 20W. Tổng cộng và bảo hành từng món?',
  },
  {
    label: 'Ốp chính hãng cho iPhone 18 Pro?',
    query: 'iPhone 18 Pro có ốp chính hãng nào tương thích, giá và bảo hành ra sao?',
  },
  {
    label: 'Củ sạc 20W cho iPhone 18 Pro?',
    query: 'Củ sạc 20W có sạc được iPhone 18 Pro không? Bộ nào chính hãng đang bán?',
  },
];

export const Assistant: React.FC = () => {
  const { hasRole } = useAuth();
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [viewerMessageId, setViewerMessageId] = useState<string | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [turns, loading]);

  const send = async (text: string) => {
    const query = text.trim();
    if (!query || loading) return;
    setError(null);
    setInput('');

    const next: ChatTurn[] = [...turns, { role: 'user', content: query }];
    setTurns(next);
    setLoading(true);
    try {
      const res = await assistantAPI.ask({ query, qty: 1, mode: 'assistant' });
      const data = res.data as AssistantAskResponse;
      // Refresh citation titles/approved_at via the dedicated endpoint.
      let enriched = data.citations || [];
      if (data.message_id) {
        try {
          const cit = await assistantAPI.getCitations(data.message_id);
          enriched = (cit.data as { citations: AssistantCitation[] }).citations || enriched;
        } catch {
          // Keep the ask-response citations as fallback.
        }
      }
      setTurns([...next, {
        role: 'assistant',
        content: data.answer,
        data,
        citations: enriched,
      }]);
    } catch (e: any) {
      const detail = e?.response?.data?.detail || e?.message || 'unknown';
      setError(`Không thể kết nối backend: ${detail}`);
      setTurns([...next, {
        role: 'assistant',
        content: '⚠️ Hệ thống tạm thời không phản hồi. Vui lòng thử lại sau ít phút.',
      }]);
    } finally {
      setLoading(false);
    }
  };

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
  };

  return (
    <div className="max-w-4xl mx-auto px-4 py-8 space-y-4">
      {/* Header */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 flex items-start gap-4">
        <div className="w-12 h-12 rounded-xl bg-gradient-to-br from-blue-600 via-indigo-600 to-cyan-500 flex items-center justify-center text-white shadow-lg shadow-blue-500/20 shrink-0">
          <Bot className="w-6 h-6" />
        </div>
        <div className="flex-1">
          <div className="flex items-center gap-2 flex-wrap">
            <h1 className="text-xl font-bold text-slate-100">Trợ lý Sales có căn cứ</h1>
            <span className="text-[10px] bg-cyan-500/10 text-cyan-400 border border-cyan-500/20 px-2 py-0.5 rounded-full font-semibold flex items-center gap-1">
              <Sparkles className="w-2.5 h-2.5" /> Ollama Local · llama3.1:8b
            </span>
          </div>
          <p className="text-sm text-slate-400 mt-1">
            Hỏi đáp sản phẩm với căn cứ từ kho tri thức đã duyệt. Mọi câu trả lời đều kèm nguồn và phiên bản
            tài liệu. Số liệu giá và chiết khấu được tính bằng Rule Engine, không phải LLM.
          </p>
        </div>
        <button
          type="button"
          onClick={handleClear}
          className="p-2 rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800 transition-colors"
          title="Bắt đầu lại cuộc trò chuyện"
        >
          <RotateCcw className="w-4 h-4" />
        </button>
      </div>

      {/* Empty state */}
      {turns.length === 0 && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/40 p-6 text-center space-y-3">
          <p className="text-sm text-slate-300">
            Bắt đầu bằng một trong các kịch bản mẫu bên dưới, hoặc nhập câu hỏi của khách vào ô phía dưới.
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            {QUICK_PROMPTS.map((p) => (
              <button
                key={p.label}
                type="button"
                onClick={() => send(p.query)}
                disabled={loading}
                className="text-xs bg-slate-800 hover:bg-slate-700 hover:text-cyan-300 text-slate-300 border border-slate-700 rounded-full px-3 py-1.5 transition-all disabled:opacity-50"
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Conversation */}
      <div className="space-y-3">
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
                      Đã sửa {turn.data.corrected_fields.length} số liệu cho khớp Rule Engine
                    </span>
                  )}
                </div>
              )}
              <div className="whitespace-pre-line text-sm">
                {turn.content || (turn.data?.outcome === 'NO_DATA' ? 'Chưa có dữ liệu đã duyệt về nội dung này.' : '')}
              </div>
              {turn.role === 'assistant' && turn.data?.outcome === 'NO_DATA' && <NoDataBanner />}

              {turn.role === 'assistant' && turn.citations && turn.citations.length > 0 && (
                <CitationPanel citations={turn.citations} />
              )}

              {turn.role === 'assistant' && turn.data && (
                <div className="mt-3 flex items-center gap-2 flex-wrap">
                  {/* Feedback */}
                  <div className="flex items-center gap-2 text-[11px] text-slate-400">
                    <span>Phản hồi này có hữu ích không?</span>
                    <button
                      type="button"
                      onClick={() => submitFeedback(idx, 'up')}
                      disabled={turn.feedback === 'sending'}
                      aria-label="Hữu ích"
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
                      aria-label="Không hữu ích"
                      className={`p-1 rounded transition-colors ${
                        turn.feedback === 'down'
                          ? 'bg-rose-500/20 text-rose-300'
                          : 'hover:bg-slate-700 text-slate-400 hover:text-rose-300'
                      } disabled:opacity-50`}
                    >
                      <ThumbsDown className="w-3.5 h-3.5" />
                    </button>
                    {turn.feedback === 'sending' && (
                      <span className="text-slate-500">đang gửi…</span>
                    )}
                    {turn.feedback === 'failed' && (
                      <span className="text-rose-400">gửi thất bại</span>
                    )}
                  </div>

                  {/* T4.4 — UC-C05: Xem ngữ cảnh (Sales Manager / System Admin only) */}
                  {hasRole('SALES_MANAGER', 'SYSTEM_ADMIN') && turn.data?.message_id && (
                    <button
                      type="button"
                      onClick={() => setViewerMessageId(turn.data!.message_id!)}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-cyan-500/10 hover:bg-cyan-500/20 border border-cyan-500/30 text-cyan-300 text-[11px] font-medium transition-colors"
                      title="Xem ngữ cảnh đã gửi cho LLM"
                    >
                      <Eye className="w-3 h-3" />
                      Ngữ cảnh
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        ))}
        {loading && (
          <div className="flex gap-3 justify-start">
            <div className="w-9 h-9 rounded-lg bg-blue-600/20 border border-blue-500/30 flex items-center justify-center text-blue-400 shrink-0">
              <Sparkles className="w-4 h-4 animate-spin" />
            </div>
            <div className="bg-slate-800/90 border border-slate-700 rounded-2xl px-4 py-3 text-xs text-slate-400">
              <span className="animate-pulse">Đang tra cứu kho tri thức và gọi Ollama…</span>
            </div>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Input */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          send(input);
        }}
        className="sticky bottom-2 flex items-center gap-2 bg-slate-900 border border-slate-800 rounded-xl px-3 py-2 shadow-lg"
      >
        <input
          type="text"
          placeholder="Nhập câu hỏi của khách…"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={loading}
          className="flex-1 bg-transparent border-none outline-none text-sm text-slate-100 placeholder-slate-500 px-2 py-1.5"
        />
        <button
          type="submit"
          disabled={!input.trim() || loading}
          className="p-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-600 text-white rounded-lg shadow transition-all flex items-center justify-center"
          title="Gửi"
        >
          <Send className="w-4 h-4" />
        </button>
      </form>

      {/* T4.4 — UC-C05 ContextViewer modal */}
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
