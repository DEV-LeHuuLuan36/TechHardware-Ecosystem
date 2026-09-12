import React, { useState, useRef, useEffect } from 'react';
import {
  Bot,
  X,
  Send,
  Sparkles,
  Cpu,
  RotateCcw,
  AlertCircle,
  MessageSquareText,
  Mail,
  FileText,
  Megaphone,
  Copy,
  Check,
  Zap,
} from 'lucide-react';
import { aiAPI } from '../services/api';

interface AIAssistantModalProps {
  isOpen: boolean;
  onClose: () => void;
}

interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  mode?: string;
}

type CopilotMode = 'qa' | 'customer_reply' | 'sales_script' | 'marketing_content';

const MODE_CONFIGS: Record<
  CopilotMode,
  {
    label: string;
    icon: React.ElementType;
    description: string;
    quickPrompts: string[];
    placeholder: string;
    welcomeMessage: string;
  }
> = {
  qa: {
    label: 'Tư vấn Kỹ thuật & Tương thích',
    icon: MessageSquareText,
    description: 'Tra cứu thông số, đối soát socket CPU/Mainboard, chuẩn RAM và tính công suất nguồn',
    placeholder: 'Hỏi về socket CPU, RAM DDR4/DDR5, công suất nguồn PSU...',
    welcomeMessage:
      'Xin chào! Tôi là **SME Sales & Product Knowledge Copilot** chuyên gia tư vấn kỹ thuật phần cứng.\n\nTôi có thể tra cứu thông số chi tiết, kiểm tra tương thích socket AM5 / LGA1700, hỗ trợ chuẩn RAM và tính toán công suất nguồn (PSU) theo công thức chuẩn.\n\nBạn cần tra cứu thông số hoặc linh kiện nào?',
    quickPrompts: [
      'Ryzen 7 7800X3D có dùng được với RAM DDR4 không?',
      'Nguồn bao nhiêu Watt là đủ cho card ASUS TUF RTX 4080 Super?',
      'Intel Core i9-14900K chạy main Z790 có tương thích không?',
      'Chính sách bảo hành 1 đổi 1 và mã giảm giá TECH10 áp dụng ra sao?',
    ],
  },
  customer_reply: {
    label: 'Soạn phản hồi gửi khách',
    icon: Mail,
    description: 'Tự động tạo câu trả lời chuyên nghiệp, đầy đủ thông số, báo giá và cam kết bảo hành',
    placeholder: 'Nhập câu hỏi hoặc yêu cầu của khách hàng cần soạn phản hồi...',
    welcomeMessage:
      'Chế độ **Soạn câu trả lời gửi khách hàng** (Customer Reply Generator).\n\nHãy dán câu hỏi hoặc nhu cầu của khách vào khung bên dưới, AI sẽ tự động tạo thư/tin nhắn tư vấn lịch sự, chuẩn kỹ thuật, báo giá ưu đãi và cam kết bảo hành 1 đổi 1 để bạn gửi ngay cho khách hàng!',
    quickPrompts: [
      'Khách hỏi: "Tư vấn cấu hình PC chơi game 4K dùng Ryzen 7 7800X3D và RTX 4080 Super"',
      'Khách hỏi: "Tôi có nguồn 550W cũ, có gắn được card RTX 4080 Super không?"',
      'Khách hỏi: "Công ty tôi cần mua 3 bộ máy tính đồ họa, có chiết khấu gì không?"',
      'Khách hỏi: "Bảo hành màn hình ASUS ROG OLED thế nào nếu có điểm chết?"',
    ],
  },
  sales_script: {
    label: 'Kịch bản Bán hàng & Chốt Sale',
    icon: FileText,
    description: 'Khai thác nhu cầu, kỹ thuật xử lý từ chối (Objection Handling) và chiến thuật chốt deal',
    placeholder: 'Nhập tình huống bán hàng hoặc băn khoăn của khách hàng...',
    welcomeMessage:
      'Chế độ **Kịch bản Bán hàng & Xử lý từ chối** (Sales Script Generator).\n\nCung cấp các bước: Khai thác nhu cầu, Đề xuất cấu hình chuẩn, Kỹ thuật xử lý từ chối thuyết phục (VD: giải thích vì sao không nên dùng nguồn yếu) và Kỹ thuật chốt sale kèm mã giảm giá.',
    quickPrompts: [
      'Khách muốn giữ lại nguồn 550W cũ cho card RTX 4080 Super để tiết kiệm',
      'Khách phân vân giữa AMD Ryzen 7 7800X3D (chuyên game) và Intel i9-14900K',
      'Khách chê giá linh kiện cao so với ngân sách dự kiến',
      'Kịch bản chốt sale trọn bộ cấu hình 5 linh kiện nhận ưu đãi BUILD5',
    ],
  },
  marketing_content: {
    label: 'Nội dung Marketing & Khuyến mãi',
    icon: Megaphone,
    description: 'Tạo bài đăng Fanpage, Website hấp dẫn, làm nổi bật thông số độc quyền và ưu đãi',
    placeholder: 'Nhập sản phẩm hoặc chương trình khuyến mãi cần viết bài quảng cáo...',
    welcomeMessage:
      'Chế độ **Tạo nội dung Marketing & Quảng cáo** (Marketing Content Generator).\n\nTạo bài viết truyền thông mạng xã hội lôi cuốn, có tiêu đề giật tít, làm nổi bật thông số công nghệ phần cứng, gói ưu đãi giảm giá và lời kêu gọi hành động (CTA) chuyển đổi cao.',
    quickPrompts: [
      'Bài đăng Facebook giới thiệu quái vật gaming: AMD Ryzen 7 7800X3D & RTX 4080 Super',
      'Post ưu đãi mã TECH10 giảm 10% cho đơn hàng linh kiện cuối tuần',
      'Bài viết so sánh màn hình ASUS ROG Swift OLED 240Hz dành cho Esports',
      'Giới thiệu laptop ASUS ROG Zephyrus G16 cho kỹ sư và lập trình viên AI',
    ],
  },
};

export const AIAssistantModal: React.FC<AIAssistantModalProps> = ({ isOpen, onClose }) => {
  const [currentMode, setCurrentMode] = useState<CopilotMode>('qa');
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      role: 'assistant',
      content: MODE_CONFIGS.qa.welcomeMessage,
      mode: 'qa',
    },
  ]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  useEffect(() => {
    if (isOpen) {
      scrollToBottom();
    }
  }, [messages, isOpen]);

  if (!isOpen) return null;

  const handleModeChange = (mode: CopilotMode) => {
    setCurrentMode(mode);
    setMessages((prev) => [
      ...prev,
      {
        role: 'assistant',
        content: `🔄 **Đã chuyển sang chế độ: ${MODE_CONFIGS[mode].label}**\n\n${MODE_CONFIGS[mode].welcomeMessage}`,
        mode,
      },
    ]);
  };

  const handleCopy = (text: string, idx: number) => {
    navigator.clipboard.writeText(text);
    setCopiedIdx(idx);
    setTimeout(() => setCopiedIdx(null), 2000);
  };

  const handleSend = async (textToSend?: string) => {
    const query = (textToSend || input).trim();
    if (!query || loading) return;

    const newMessages: ChatMessage[] = [
      ...messages,
      { role: 'user', content: query, mode: currentMode },
    ];
    setMessages(newMessages);
    setInput('');
    setLoading(true);
    setError(null);

    try {
      let res;
      if (currentMode === 'customer_reply') {
        res = await aiAPI.generateCustomerReply({ customer_query: query });
      } else if (currentMode === 'sales_script') {
        res = await aiAPI.generateSalesScript({ scenario: query });
      } else if (currentMode === 'marketing_content') {
        res = await aiAPI.generateMarketingContent({ product_or_topic: query });
      } else {
        const historyPayload = newMessages
          .filter((m) => m.role === 'user' || m.role === 'assistant')
          .slice(-6)
          .map((m) => ({
            role: m.role,
            content: m.content,
          }));

        res = await aiAPI.chat({
          message: query,
          messages: historyPayload,
          mode: currentMode,
        });
      }

      const botReply = res.data.reply || res.data.response || 'Đã xử lý thông tin thành công.';
      setMessages((prev) => [
        ...prev,
        { role: 'assistant', content: botReply, mode: currentMode },
      ]);
    } catch (err: any) {
      console.error('AI chat error:', err);
      setError('Không thể kết nối đến AI Copilot. Vui lòng đảm bảo backend FastAPI đang hoạt động.');
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content:
            '⚠️ Có lỗi xảy ra trong quá trình xử lý tri thức. Vui lòng kiểm tra dịch vụ backend hoặc mô hình Ollama.',
          mode: currentMode,
        },
      ]);
    } finally {
      setLoading(false);
    }
  };

  const handleClear = () => {
    setMessages([
      {
        role: 'assistant',
        content: MODE_CONFIGS[currentMode].welcomeMessage,
        mode: currentMode,
      },
    ]);
    setError(null);
  };

  const activeConfig = MODE_CONFIGS[currentMode];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4 bg-slate-950/85 backdrop-blur-md animate-fadeIn">
      <div className="relative w-full max-w-3xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl flex flex-col h-[750px] max-h-[92vh] overflow-hidden">
        {/* Header */}
        <div className="px-6 py-3.5 bg-slate-950 border-b border-slate-800 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-blue-600 via-indigo-600 to-cyan-500 flex items-center justify-center text-white shadow-lg shadow-blue-500/20">
              <Bot className="w-6 h-6" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h3 className="font-bold text-slate-100 text-sm sm:text-base">
                  SME Sales & Product Knowledge Copilot
                </h3>
                <span className="text-[10px] bg-cyan-500/10 text-cyan-400 border border-cyan-500/20 px-2 py-0.5 rounded-full font-semibold flex items-center gap-1">
                  <Zap className="w-2.5 h-2.5" /> Ollama Local (Llama 3.1)
                </span>
              </div>
              <p className="text-xs text-slate-400">
                In-Context Long Knowledge: Specs, Compatibility, Pricing & Sales Automation
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={handleClear}
              type="button"
              className="p-1.5 rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800 transition-colors"
              title="Đặt lại cuộc trò chuyện"
            >
              <RotateCcw className="w-4 h-4" />
            </button>
            <button
              onClick={onClose}
              type="button"
              className="p-1.5 rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800 transition-colors"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* Mode Selector Tabs */}
        <div className="px-4 py-2 bg-slate-950/60 border-b border-slate-800/80 flex items-center gap-2 overflow-x-auto scrollbar-none">
          {(Object.keys(MODE_CONFIGS) as CopilotMode[]).map((modeKey) => {
            const cfg = MODE_CONFIGS[modeKey];
            const Icon = cfg.icon;
            const isActive = currentMode === modeKey;
            return (
              <button
                key={modeKey}
                onClick={() => handleModeChange(modeKey)}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold whitespace-nowrap transition-all cursor-pointer ${
                  isActive
                    ? 'bg-blue-600 text-white shadow-md shadow-blue-600/30 border border-blue-400/40'
                    : 'bg-slate-800/80 text-slate-400 hover:text-slate-200 hover:bg-slate-800 border border-slate-700/50'
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{cfg.label}</span>
              </button>
            );
          })}
        </div>

        {/* Chat message list */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4 bg-slate-900/60">
          {messages.map((m, idx) => (
            <div
              key={idx}
              className={`flex gap-3 ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}
            >
              {m.role === 'assistant' && (
                <div className="w-8 h-8 rounded-lg bg-blue-600/20 border border-blue-500/30 flex items-center justify-center text-blue-400 shrink-0 mt-1">
                  <Sparkles className="w-4 h-4" />
                </div>
              )}

              <div
                className={`relative group max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                  m.role === 'user'
                    ? 'bg-blue-600 text-white shadow-md'
                    : 'bg-slate-800/90 text-slate-200 border border-slate-700/80 shadow'
                }`}
              >
                <div className="whitespace-pre-line text-xs sm:text-sm">{m.content}</div>

                {m.role === 'assistant' && (
                  <button
                    onClick={() => handleCopy(m.content, idx)}
                    className="absolute top-2 right-2 p-1 rounded bg-slate-700/60 hover:bg-slate-700 text-slate-300 hover:text-white transition-opacity opacity-0 group-hover:opacity-100 cursor-pointer"
                    title="Sao chép nội dung"
                  >
                    {copiedIdx === idx ? (
                      <Check className="w-3.5 h-3.5 text-emerald-400" />
                    ) : (
                      <Copy className="w-3.5 h-3.5" />
                    )}
                  </button>
                )}
              </div>
            </div>
          ))}

          {loading && (
            <div className="flex gap-3 justify-start">
              <div className="w-8 h-8 rounded-lg bg-blue-600/20 border border-blue-500/30 flex items-center justify-center text-blue-400 shrink-0">
                <Sparkles className="w-4 h-4 animate-spin" />
              </div>
              <div className="bg-slate-800/90 border border-slate-700 rounded-2xl px-4 py-3 flex items-center gap-2 text-xs text-slate-400">
                <span className="animate-pulse">
                  Đang xử lý tri thức với Llama-3.1-8B local qua Ollama...
                </span>
              </div>
            </div>
          )}

          {error && (
            <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 flex items-center gap-2 text-xs text-rose-400">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>

        {/* Quick prompt suggestions */}
        <div className="px-5 py-2.5 bg-slate-950/80 border-t border-slate-800/80">
          <div className="text-[11px] font-semibold text-slate-400 mb-1.5 flex items-center gap-1.5">
            <Cpu className="w-3.5 h-3.5 text-cyan-400" />
            <span>Gợi ý tác vụ nhanh ({activeConfig.label}):</span>
          </div>
          <div className="flex gap-2 overflow-x-auto pb-1 scrollbar-none">
            {activeConfig.quickPrompts.map((prompt, idx) => (
              <button
                key={idx}
                onClick={() => handleSend(prompt)}
                disabled={loading}
                className="whitespace-nowrap text-[11px] bg-slate-800 hover:bg-slate-700 hover:text-cyan-300 text-slate-300 border border-slate-700 rounded-full px-3 py-1 transition-all cursor-pointer shrink-0"
              >
                {prompt}
              </button>
            ))}
          </div>
        </div>

        {/* Input box */}
        <div className="p-4 bg-slate-950 border-t border-slate-800">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleSend();
            }}
            className="flex items-center gap-2"
          >
            <input
              type="text"
              placeholder={activeConfig.placeholder}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={loading}
              className="flex-1 bg-slate-800 border border-slate-700 rounded-xl px-4 py-2.5 text-sm text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all"
            />
            <button
              type="submit"
              disabled={!input.trim() || loading}
              className="p-2.5 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-600 text-white rounded-xl shadow transition-all cursor-pointer flex items-center justify-center"
              title="Gửi câu hỏi"
            >
              <Send className="w-4 h-4" />
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
