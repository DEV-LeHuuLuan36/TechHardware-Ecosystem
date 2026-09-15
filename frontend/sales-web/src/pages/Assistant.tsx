import React from 'react';
import { Bot, Sparkles } from 'lucide-react';

/**
 * T2.1b — stub for the future T4.1 Trợ lý AI page.
 * Full implementation lands in T4.1 (Context Assembly + LLM Gateway).
 */
export const Assistant: React.FC = () => {
  return (
    <div className="max-w-3xl mx-auto px-4 py-16 text-center space-y-6">
      <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-cyan-500/10 border border-cyan-500/30 text-cyan-400 text-xs font-semibold">
        <Sparkles className="w-3.5 h-3.5" />
        <span>Sẽ triển khai ở T4.1</span>
      </div>
      <Bot className="w-16 h-16 text-slate-600 mx-auto" />
      <h1 className="text-3xl font-bold text-white">Trợ lý AI</h1>
      <p className="text-sm text-slate-400 leading-relaxed">
        Trợ lý tư vấn sản phẩm có căn cứ dựa trên Rule Engine và Context Assembly
        sẽ được tích hợp ở task T4.1. Trang này là khung chờ.
      </p>
    </div>
  );
};

export default Assistant;
