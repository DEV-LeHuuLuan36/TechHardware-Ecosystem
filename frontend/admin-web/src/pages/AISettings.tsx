import React, { useEffect, useMemo, useState } from 'react';
import {
  Bot,
  Sparkles,
  CheckCircle2,
  RefreshCcw,
  Send,
  ShieldCheck,
  MessageSquareText,
  Mail,
  FileText,
  Megaphone,
  Zap,
  Square,
} from 'lucide-react';
import { aiAPI } from '../services/api';
import { useTranslation } from '../context/I18nContext';
import {
  RUN_SLOT_KEYS,
} from '../context/RunStore/store';
import {
  useRunSlot,
  useRunActions,
} from '../context/RunStore/useRunStore';

type CopilotMode = 'qa' | 'customer_reply' | 'sales_script' | 'marketing_content';

// Sample prompts are locale-aware: when the UI is in Vietnamese the
// prompts are in Vietnamese so the operator sees exactly what the
// chatbot is asked to do in its own language.
const DEFAULT_PROMPTS_VI: Record<CopilotMode, string> = {
  qa: 'Hỏi về iPhone 18 Pro 512GB: thời lượng pin có đủ dùng cả ngày không, sạc 20W có phải là nhanh?',
  customer_reply:
    'Khách hỏi: "Báo giá sỉ 30 chiếc iPhone 18 Pro 256GB; có kèm ốp lưng Apple chính hãng không?"',
  sales_script:
    'Khách muốn mua iPhone 18 Pro kèm ốp và sạc; hãy soạn kịch bản tư vấn và chốt đơn.',
  marketing_content:
    'Viết bài Facebook giới thiệu iPhone 18 Pro 256GB kèm phụ kiện Apple chính hãng.',
};

const DEFAULT_PROMPTS_EN: Record<CopilotMode, string> = {
  qa: 'Ask about iPhone 18 Pro 512GB: battery life, is 20W charging fast enough?',
  customer_reply:
    'Customer asks: "Quote for 30 x iPhone 18 Pro 256GB wholesale; do you include genuine Apple cases?"',
  sales_script:
    'Customer wants to buy iPhone 18 Pro with case and charger; draft a consultation and closing script.',
  marketing_content:
    'Write a Facebook post introducing the iPhone 18 Pro 256GB with genuine Apple accessories.',
};

export const AISettings: React.FC = () => {
  const { t, locale } = useTranslation();
  const [config, setConfig] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshSuccess, setRefreshSuccess] = useState(false);

  const [selectedMode, setSelectedMode] = useState<CopilotMode>('qa');
  const defaultPrompts = locale === 'vi' ? DEFAULT_PROMPTS_VI : DEFAULT_PROMPTS_EN;
  const [testMessage, setTestMessage] = useState(defaultPrompts.qa);

  const modeDisplayLabel = useMemo(() => {
    const tabKey: Record<CopilotMode, string> = {
      qa: 'aiSettings.modeTabQa',
      customer_reply: 'aiSettings.modeTabCustomer',
      sales_script: 'aiSettings.modeTabScript',
      marketing_content: 'aiSettings.modeTabMarketing',
    };
    return t(tabKey[selectedMode]);
  }, [selectedMode, t]);

  // Slot state for the Test Execution row. The store keeps the request
  // alive across route changes; only the explicit Stop button cancels.
  const slot = useRunSlot(RUN_SLOT_KEYS.aisettingsTest);
  const actions = useRunActions();

  // Display the user's current local draft when nothing is running so
  // the editor does not lose what they typed while a prior run is in
  // flight or after one finishes.
  const isSlotRunning = slot.inProgress;
  const liveMessage = isSlotRunning ? (slot.request?.message ?? '') : testMessage;
  const localMessage = testMessage;
  const effectiveMessage = isSlotRunning ? liveMessage : localMessage;
  const result: { reply?: string; model_used?: string; mode?: string; compatibility_assessment?: string } | null =
    isSlotRunning
      ? null
      : slot.error
        ? { reply: t('aiSettings.fallbackError') }
        : (slot.result as any);

  const fetchConfig = async () => {
    setLoading(true);
    try {
      const res = await aiAPI.getConfig();
      setConfig(res.data);
    } catch (err) {
      console.error('Failed to load AI configuration', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchConfig();
  }, []);

  const handleRefreshContext = async () => {
    setRefreshing(true);
    try {
      await aiAPI.refreshContext();
      setRefreshSuccess(true);
      setTimeout(() => setRefreshSuccess(false), 3000);
    } catch (err) {
      console.error('Failed to refresh context', err);
    } finally {
      setRefreshing(false);
    }
  };

  const handleTestPrompt = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!testMessage.trim()) return;
    const started = actions.begin(RUN_SLOT_KEYS.aisettingsTest, {
      message: testMessage,
      mode: selectedMode,
    });
    if (!started) {
      // Slot already busy — StrictMode or accidental double submit.
      return;
    }
    try {
      const res = await aiAPI.chat(
        {
          message: testMessage,
          mode: selectedMode,
        },
        { signal: started.abortController.signal },
      );
      actions.finish(RUN_SLOT_KEYS.aisettingsTest, res.data as unknown);
    } catch (err: any) {
      // Aborted calls are not errors — the slot just clears itself.
      if (err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError') {
        return;
      }
      console.error('Test prompt error', err);
      actions.fail(RUN_SLOT_KEYS.aisettingsTest, t('aiSettings.fallbackError'));
    }
  };

  const handleStopTest = () => {
    actions.cancel(RUN_SLOT_KEYS.aisettingsTest);
  };

  const handleModeChange = (mode: CopilotMode) => {
    setSelectedMode(mode);
    setTestMessage(defaultPrompts[mode]);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight flex items-center gap-2.5">
            <span>{t('aiSettings.title')}</span>
            <span className="text-[10px] bg-cyan-500/10 text-cyan-400 border border-cyan-500/20 px-2 py-0.5 rounded-full font-bold">
              {t('aiSettings.badgeOllama')}
            </span>
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('aiSettings.subtitle')}</p>
        </div>

        <button
          onClick={handleRefreshContext}
          disabled={refreshing}
          className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 rounded-xl text-xs font-bold transition-all flex items-center gap-2 cursor-pointer shadow"
        >
          <RefreshCcw className={`w-3.5 h-3.5 text-cyan-400 ${refreshing ? 'animate-spin' : ''}`} />
          <span>{refreshing ? t('aiSettings.refreshing') : t('aiSettings.refresh')}</span>
        </button>
      </div>

      {refreshSuccess && (
        <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl flex items-center gap-2 text-xs text-emerald-400">
          <CheckCircle2 className="w-4 h-4" />
          <span>{t('aiSettings.refreshSuccess')}</span>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center justify-between pb-3 border-b border-slate-800">
            <div className="flex items-center gap-2">
              <Bot className="w-5 h-5 text-cyan-400" />
              <h3 className="font-bold text-white text-sm">{t('aiSettings.providerTitle')}</h3>
            </div>
            <span className="bg-emerald-500/10 text-emerald-400 text-[10px] font-bold px-2 py-0.5 rounded border border-emerald-500/20 flex items-center gap-1">
              <CheckCircle2 className="w-3 h-3" /> {t('aiSettings.statusActive')}
            </span>
          </div>

          <div className="space-y-3 text-xs">
            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">{t('aiSettings.rowModel')}</span>
              <span className="font-mono text-cyan-400 font-bold">
                {config?.ollama_model || 'llama3.1:8b'} (Ollama)
              </span>
            </div>

            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">{t('aiSettings.rowHost')}</span>
              <span className="font-mono text-slate-300">
                {config?.ollama_base_url || 'http://127.0.0.1:11434'}
              </span>
            </div>

            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">{t('aiSettings.rowMethod')}</span>
              <span className="font-bold text-indigo-400">
                {t('aiSettings.methodValue')}
              </span>
            </div>

            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">{t('aiSettings.rowGuardrails')}</span>
              <span className="font-bold text-emerald-400 flex items-center gap-1">
                <ShieldCheck className="w-3.5 h-3.5" /> {t('aiSettings.guardrailsValue')}
              </span>
            </div>

            <div className="p-3 bg-slate-950 rounded-lg border border-slate-800 space-y-1.5">
              <span className="text-slate-400 font-semibold block">{t('aiSettings.rowModes')}</span>
              <div className="grid grid-cols-2 gap-1.5 text-[11px] text-slate-300">
                <div className="flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-cyan-400"></span> {t('aiSettings.modeQa')}
                </div>
                <div className="flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-blue-400"></span> {t('aiSettings.modeCustomer')}
                </div>
                <div className="flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-purple-400"></span> {t('aiSettings.modeScript')}
                </div>
                <div className="flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400"></span> {t('aiSettings.modeMarketing')}
                </div>
              </div>
            </div>
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl flex flex-col">
          <div className="flex items-center justify-between pb-3 border-b border-slate-800">
            <div className="flex items-center gap-2 text-cyan-400">
              <Sparkles className="w-5 h-5" />
              <h3 className="font-bold text-white text-sm">{t('aiSettings.diagTitle')}</h3>
            </div>
          </div>

          <div className="flex items-center gap-1.5 bg-slate-950 p-1 rounded-xl border border-slate-800">
            {(
              [
                { key: 'qa' as CopilotMode, label: t('aiSettings.modeTabQa'), icon: MessageSquareText },
                { key: 'customer_reply' as CopilotMode, label: t('aiSettings.modeTabCustomer'), icon: Mail },
                { key: 'sales_script' as CopilotMode, label: t('aiSettings.modeTabScript'), icon: FileText },
                { key: 'marketing_content' as CopilotMode, label: t('aiSettings.modeTabMarketing'), icon: Megaphone },
              ]
            ).map((mode) => {
              const Icon = mode.icon;
              const isActive = selectedMode === mode.key;
              return (
                <button
                  key={mode.key}
                  type="button"
                  onClick={() => handleModeChange(mode.key)}
                  className={`flex-1 py-1.5 px-2 rounded-lg text-xs font-semibold flex items-center justify-center gap-1 transition-all cursor-pointer ${
                    isActive
                      ? 'bg-blue-600 text-white shadow-md'
                      : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800'
                  }`}
                >
                  <Icon className="w-3 h-3" />
                  <span>{mode.label}</span>
                </button>
              );
            })}
          </div>

          <form onSubmit={handleTestPrompt} className="space-y-3 text-xs flex-1 flex flex-col">
            <div className="space-y-1">
              <label className="text-slate-300 font-semibold flex items-center justify-between">
                <span>{t('aiSettings.labelPrompt')}</span>
                <span className="text-[10px] text-slate-500 font-normal">
                  {t('aiSettings.modeBadge', { mode: modeDisplayLabel })}
                </span>
              </label>
              <textarea
                rows={3}
                value={effectiveMessage}
                onChange={(e) => setTestMessage(e.target.value)}
                disabled={isSlotRunning}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white text-xs resize-none focus:outline-none focus:ring-1 focus:ring-blue-500 disabled:opacity-70"
              />
            </div>

            {isSlotRunning ? (
              <button
                type="button"
                onClick={handleStopTest}
                className="w-full py-2 bg-rose-600 hover:bg-rose-500 text-white font-bold rounded-lg shadow transition-all cursor-pointer flex items-center justify-center gap-2 text-xs"
              >
                <Square className="w-3.5 h-3.5" />
                {t('aiSettings.stop', 'Dừng')}
              </button>
            ) : (
              <button
                type="submit"
                disabled={!effectiveMessage.trim()}
                className="w-full py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white font-bold rounded-lg shadow transition-all cursor-pointer flex items-center justify-center gap-2 text-xs"
              >
                <Send className="w-3.5 h-3.5" />
                {t('aiSettings.submit')}
              </button>
            )}

            {isSlotRunning && (
              <div className="p-3 bg-slate-950 border border-slate-800 rounded-xl text-xs text-slate-400 flex items-center gap-2">
                <Sparkles className="w-3.5 h-3.5 text-cyan-400 animate-pulse" />
                <span>{t('aiSettings.running', 'Đang gửi tới mô hình Ollama…')}</span>
              </div>
            )}

            {result && (
              <div className="p-3 bg-slate-950 border border-slate-800 rounded-xl space-y-2 text-xs flex-1 overflow-y-auto max-h-[220px]">
                <div className="flex items-center justify-between pb-1.5 border-b border-slate-800">
                  <span className="font-bold text-cyan-400 flex items-center gap-1">
                    <Zap className="w-3 h-3" /> {t('aiSettings.resultHeading')}
                  </span>
                  {result.model_used && (
                    <span className="text-[10px] text-slate-400 bg-slate-800 px-2 py-0.5 rounded font-mono">
                      {result.model_used}
                    </span>
                  )}
                </div>
                <div className="text-slate-300 whitespace-pre-line leading-relaxed text-[11px]">
                  {result.reply}
                </div>
              </div>
            )}
          </form>
        </div>
      </div>
    </div>
  );
};
