import React, { useEffect, useState } from 'react';
import {
  Bot,
  Sparkles,
  CheckCircle2,
  RefreshCcw,
  Send,
  Cpu,
  Layers,
  ShieldCheck,
  MessageSquareText,
  Mail,
  FileText,
  Megaphone,
  Zap,
} from 'lucide-react';
import { aiAPI } from '../services/api';

type CopilotMode = 'qa' | 'customer_reply' | 'sales_script' | 'marketing_content';

export const AISettings: React.FC = () => {
  const [config, setConfig] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshSuccess, setRefreshSuccess] = useState(false);

  // Diagnostic test state
  const [selectedMode, setSelectedMode] = useState<CopilotMode>('qa');
  const [testMessage, setTestMessage] = useState(
    'Nguồn Corsair 550W cũ có chạy an toàn với ASUS TUF RTX 4080 Super không?'
  );
  const [testResult, setTestResult] = useState<{
    reply: string;
    model_used?: string;
    mode?: string;
    compatibility_assessment?: string;
  } | null>(null);
  const [testing, setTesting] = useState(false);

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
    setTesting(true);
    setTestResult(null);

    try {
      const res = await aiAPI.chat({
        message: testMessage,
        mode: selectedMode,
      });
      setTestResult(res.data);
    } catch (err) {
      console.error('Test prompt error', err);
      setTestResult({
        reply: 'Lỗi kết nối tới AI backend service hoặc mô hình Ollama chưa sẵn sàng.',
      });
    } finally {
      setTesting(false);
    }
  };

  const handleModeChange = (mode: CopilotMode) => {
    setSelectedMode(mode);
    if (mode === 'qa') {
      setTestMessage(
        'Nguồn Corsair 550W cũ có chạy an toàn với ASUS TUF RTX 4080 Super không?'
      );
    } else if (mode === 'customer_reply') {
      setTestMessage(
        'Khách hỏi: "Tư vấn cấu hình PC gaming 4K Ryzen 7 7800X3D và RTX 4080 Super, có được giảm giá gì không?"'
      );
    } else if (mode === 'sales_script') {
      setTestMessage(
        'Khách muốn giữ lại nguồn 550W cũ để tiết kiệm khi mua card RTX 4080 Super. Hãy lập kịch bản xử lý từ chối và chốt nguồn RM850x.'
      );
    } else if (mode === 'marketing_content') {
      setTestMessage(
        'Viết bài đăng Facebook giới thiệu combo CPU AMD Ryzen 7 7800X3D & VGA ASUS TUF RTX 4080 Super kèm mã giảm giá TECH10.'
      );
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight flex items-center gap-2.5">
            <span>AI Copilot & LLM Configuration</span>
            <span className="text-[10px] bg-cyan-500/10 text-cyan-400 border border-cyan-500/20 px-2 py-0.5 rounded-full font-bold">
              Ollama Local
            </span>
          </h1>
          <p className="text-xs text-slate-400 mt-1">
            Hệ thống Quản lý Tri thức Phần cứng (In-Context Long Knowledge) & Trợ lý Bán hàng SME
          </p>
        </div>

        <button
          onClick={handleRefreshContext}
          disabled={refreshing}
          className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 rounded-xl text-xs font-bold transition-all flex items-center gap-2 cursor-pointer shadow"
        >
          <RefreshCcw className={`w-3.5 h-3.5 text-cyan-400 ${refreshing ? 'animate-spin' : ''}`} />
          <span>{refreshing ? 'Đang cập nhật tri thức...' : 'Làm mới Bộ nhớ Tri thức'}</span>
        </button>
      </div>

      {refreshSuccess && (
        <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl flex items-center gap-2 text-xs text-emerald-400">
          <CheckCircle2 className="w-4 h-4" />
          <span>
            Đã xóa cache bộ nhớ ngữ cảnh và nạp mới toàn bộ tài liệu tri thức (knowledge/*.md) cùng danh mục sản phẩm từ MongoDB!
          </span>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {/* Provider Status */}
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center justify-between pb-3 border-b border-slate-800">
            <div className="flex items-center gap-2">
              <Bot className="w-5 h-5 text-cyan-400" />
              <h3 className="font-bold text-white text-sm">Kiến trúc AI Runtime</h3>
            </div>
            <span className="bg-emerald-500/10 text-emerald-400 text-[10px] font-bold px-2 py-0.5 rounded border border-emerald-500/20 flex items-center gap-1">
              <CheckCircle2 className="w-3 h-3" /> HOẠT ĐỘNG
            </span>
          </div>

          <div className="space-y-3 text-xs">
            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">Mô hình AI Cục bộ:</span>
              <span className="font-mono text-cyan-400 font-bold">
                {config?.ollama_model || 'llama3.1:8b'} (Ollama)
              </span>
            </div>

            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">Ollama Host:</span>
              <span className="font-mono text-slate-300">
                {config?.ollama_base_url || 'http://127.0.0.1:11434'}
              </span>
            </div>

            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">Phương pháp Tri thức:</span>
              <span className="font-bold text-indigo-400">
                In-Context Long-Prompting (Không Vector DB)
              </span>
            </div>

            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">Cơ chế Bảo vệ Chống Bịa Đặt:</span>
              <span className="font-bold text-emerald-400 flex items-center gap-1">
                <ShieldCheck className="w-3.5 h-3.5" /> Strict Anti-Hallucination Guardrails
              </span>
            </div>

            <div className="p-3 bg-slate-950 rounded-lg border border-slate-800 space-y-1.5">
              <span className="text-slate-400 font-semibold block">4 Chế độ Copilot Hỗ trợ:</span>
              <div className="grid grid-cols-2 gap-1.5 text-[11px] text-slate-300">
                <div className="flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-cyan-400"></span> Technical Q&A
                </div>
                <div className="flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-blue-400"></span> Customer Reply
                </div>
                <div className="flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-purple-400"></span> Sales Script
                </div>
                <div className="flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400"></span> Marketing Content
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Live Diagnostics */}
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl flex flex-col">
          <div className="flex items-center justify-between pb-3 border-b border-slate-800">
            <div className="flex items-center gap-2 text-cyan-400">
              <Sparkles className="w-5 h-5" />
              <h3 className="font-bold text-white text-sm">Thử nghiệm Chẩn đoán AI Trực tiếp</h3>
            </div>
          </div>

          {/* Mode Tabs */}
          <div className="flex items-center gap-1.5 bg-slate-950 p-1 rounded-xl border border-slate-800">
            {(
              [
                { key: 'qa', label: 'Tư vấn', icon: MessageSquareText },
                { key: 'customer_reply', label: 'Gửi khách', icon: Mail },
                { key: 'sales_script', label: 'Kịch bản', icon: FileText },
                { key: 'marketing_content', label: 'Marketing', icon: Megaphone },
              ] as const
            ).map((t) => {
              const Icon = t.icon;
              const isActive = selectedMode === t.key;
              return (
                <button
                  key={t.key}
                  type="button"
                  onClick={() => handleModeChange(t.key)}
                  className={`flex-1 py-1.5 px-2 rounded-lg text-xs font-semibold flex items-center justify-center gap-1 transition-all cursor-pointer ${
                    isActive
                      ? 'bg-blue-600 text-white shadow-md'
                      : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800'
                  }`}
                >
                  <Icon className="w-3 h-3" />
                  <span>{t.label}</span>
                </button>
              );
            })}
          </div>

          <form onSubmit={handleTestPrompt} className="space-y-3 text-xs flex-1 flex flex-col">
            <div className="space-y-1">
              <label className="text-slate-300 font-semibold flex items-center justify-between">
                <span>Câu lệnh thử nghiệm:</span>
                <span className="text-[10px] text-slate-500 font-normal">
                  Chế độ: {selectedMode}
                </span>
              </label>
              <textarea
                rows={3}
                value={testMessage}
                onChange={(e) => setTestMessage(e.target.value)}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white text-xs resize-none focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
            </div>

            <button
              type="submit"
              disabled={testing}
              className="w-full py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white font-bold rounded-lg shadow transition-all cursor-pointer flex items-center justify-center gap-2 text-xs"
            >
              <Send className="w-3.5 h-3.5" />
              {testing ? 'Đang thực thi với Llama 3.1...' : 'Thực thi Kiểm tra'}
            </button>

            {testResult && (
              <div className="p-3 bg-slate-950 border border-slate-800 rounded-xl space-y-2 text-xs flex-1 overflow-y-auto max-h-[220px]">
                <div className="flex items-center justify-between pb-1.5 border-b border-slate-800">
                  <span className="font-bold text-cyan-400 flex items-center gap-1">
                    <Zap className="w-3 h-3" /> Kết quả phản hồi
                  </span>
                  {testResult.model_used && (
                    <span className="text-[10px] text-slate-400 bg-slate-800 px-2 py-0.5 rounded font-mono">
                      {testResult.model_used}
                    </span>
                  )}
                </div>
                <div className="text-slate-300 whitespace-pre-line leading-relaxed text-[11px]">
                  {testResult.reply}
                </div>
              </div>
            )}
          </form>
        </div>
      </div>
    </div>
  );
};
