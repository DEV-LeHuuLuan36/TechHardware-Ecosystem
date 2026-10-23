/**
 * App-level singleton run/stream store for the Sales Portal.
 *
 * The store is a plain object outside the React tree so it survives
 * route navigation. Each slot holds one in-flight AI request.
 *
 * Slots:
 *   - assistant.chat        : Trợ lý AI (single user query)
 *   - content.consult      : Content Studio → 4 chế độ riêng
 *                              (tuvan / guikhach / kichban / marketing)
 *   - marketing.consult    : Marketing Studio
 *
 * When a slot is "in progress" the corresponding page can navigate
 * away and come back without losing state. Only the explicit Stop
 * button cancels the request.
 *
 * `useSyncExternalStore` requires `getSnapshot` to return a stable
 * reference when nothing changed. We rebuild each slot as a new
 * object on every mutation so React subscribers re-render.
 */

export type ContentMode = 'tuvan' | 'guikhach' | 'kichban' | 'marketing';

export interface AssistantChatRequest {
  query: string;
}
export interface AssistantChatResult {
  answer: string;
  citations?: unknown[];
  message_id?: string;
  outcome?: string;
}

export interface ContentConsultRequest {
  contentType: string;
  sourceQuery: string;
  tone: string;
  productId?: string;
  topic?: string;
  /** Final text of the draft being revised ("rút gọn", "đổi giọng"), so
   *  the server edits that article instead of writing a fresh one. */
  previousContent?: string;
  extra?: Record<string, unknown>;
}
export interface ContentConsultResult {
  id: string;
  /** Validator-approved text. Preferred over `content_generated`. */
  content?: string;
  content_generated: string;
  outcome?: string;
}

export interface MarketingConsultRequest {
  contentType: string;
  productId: string;
  topic?: string;
  tone: string;
  /** Article from the previous turn, so a revision edits it instead of rewriting. */
  previousContent?: string;
}
export interface MarketingConsultResult {
  id: string;
  /** Validator-approved text. Preferred over `content_generated`. */
  content?: string;
  content_generated: string;
  outcome?: string;
  spec_warnings?: string[];
}

/**
 * Per-mode content slots — each chế độ (Tư vấn, Gửi khách, Kịch
 * bản, Marketing) has its own slot so navigating or remounting does
 * not confuse the active run with another mode's.
 */
export interface RunSlot<TRequest, TResult> {
  request: TRequest | null;
  streamingText: string;
  result: TResult | null;
  error: string | null;
  inProgress: boolean;
  abortController: AbortController | null;
}

export type RunSlots = {
  assistant_chat: RunSlot<AssistantChatRequest, AssistantChatResult>;
  content_tuvan: RunSlot<ContentConsultRequest, ContentConsultResult>;
  content_guikhach: RunSlot<ContentConsultRequest, ContentConsultResult>;
  content_kichban: RunSlot<ContentConsultRequest, ContentConsultResult>;
  marketing_consult: RunSlot<MarketingConsultRequest, MarketingConsultResult>;
};

type Subscriber = () => void;

function emptySlot<TReq, TResult>(): RunSlot<TReq, TResult> {
  return {
    request: null,
    streamingText: '',
    result: null,
    error: null,
    inProgress: false,
    abortController: null,
  };
}

class RunStore {
  private slots: RunSlots;
  private subs = new Set<Subscriber>();

  constructor() {
    this.slots = {
      assistant_chat: emptySlot(),
      content_tuvan: emptySlot(),
      content_guikhach: emptySlot(),
      content_kichban: emptySlot(),
      marketing_consult: emptySlot(),
    };
  }

  getSlot<K extends keyof RunSlots>(key: K): RunSlots[K] {
    return this.slots[key];
  }

  subscribe(sub: Subscriber): () => void {
    this.subs.add(sub);
    return () => {
      this.subs.delete(sub);
    };
  }

  private emit(): void {
    for (const s of this.subs) s();
  }

  /**
   * Start a run; refuse if the slot is already busy so remount /
   * StrictMode never sends the same request twice.
   */
  begin<K extends keyof RunSlots>(
    key: K,
    request: RunSlots[K]['request'],
  ): { abortController: AbortController } | null {
    const prev = this.slots[key];
    if (prev.inProgress) return null;
    const ac = new AbortController();
    this.slots[key] = {
      ...prev,
      request,
      streamingText: '',
      result: null,
      error: null,
      inProgress: true,
      abortController: ac,
    };
    this.emit();
    return { abortController: ac };
  }

  appendStream<K extends keyof RunSlots>(key: K, chunk: string): void {
    const prev = this.slots[key];
    if (!prev.inProgress) return;
    this.slots[key] = {
      ...prev,
      streamingText: prev.streamingText + chunk,
    };
    this.emit();
  }

  finish<K extends keyof RunSlots>(key: K, result: RunSlots[K]['result']): void {
    const prev = this.slots[key];
    this.slots[key] = {
      ...prev,
      inProgress: false,
      result,
      streamingText: '',
      abortController: null,
    };
    this.emit();
  }

  fail<K extends keyof RunSlots>(key: K, error: string): void {
    const prev = this.slots[key];
    this.slots[key] = {
      ...prev,
      inProgress: false,
      error,
      streamingText: '',
      abortController: null,
    };
    this.emit();
  }

  cancel<K extends keyof RunSlots>(key: K): void {
    const prev = this.slots[key];
    if (prev.abortController) {
      try {
        prev.abortController.abort();
      } catch {
        // Already aborted — ignore.
      }
    }
    this.slots[key] = {
      ...prev,
      inProgress: false,
      request: null,
      streamingText: '',
      result: null,
      error: null,
      abortController: null,
    };
    this.emit();
  }

  reset(): void {
    for (const key of Object.keys(this.slots) as (keyof RunSlots)[]) {
      const prev = this.slots[key];
      if (prev.abortController) {
        try {
          prev.abortController.abort();
        } catch {
          // Ignore.
        }
      }
      this.slots[key] = emptySlot();
    }
    this.emit();
  }
}

const globalAny = globalThis as unknown as { __salesRunStore?: RunStore };

export const runStore: RunStore =
  globalAny.__salesRunStore ?? (globalAny.__salesRunStore = new RunStore());

export const RUN_SLOT_KEYS = {
  assistant: 'assistant_chat',
  marketing: 'marketing_consult',
} as const;

/**
 * Map a UI mode label (Tư vấn, Gửi khách, Kịch bản, Marketing) to
 * its dedicated slot. The four chế độ are independent slots so
 * switching modes does not cancel the other mode's run.
 */
export function contentSlotKeyForMode(mode: ContentMode): keyof RunSlots {
  switch (mode) {
    case 'tuvan': return 'content_tuvan';
    case 'guikhach': return 'content_guikhach';
    case 'kichban': return 'content_kichban';
    case 'marketing': return 'marketing_consult';
    default: return 'content_tuvan';
  }
}