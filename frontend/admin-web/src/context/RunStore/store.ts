/**
 * App-level singleton run/stream store.
 *
 * Survives route navigation so an AI request keeps streaming even when
 * the operator switches tabs or opens another page in the same tab.
 *
 * Each "slot" (e.g. `aisettings.test`, `content.consult`) holds:
 *   - prompt / input captured at submit time
 *   - accumulated streaming text
 *   - finished result (if any)
 *   - error string (if any)
 *   - in-progress flag
 *   - abort controller (so a manual Stop really cancels the request)
 *
 * The store is a plain object outside the React tree; the
 * `RunStoreProvider` re-renders subscribers when state changes.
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
  aisettings_test: RunSlot<{ message: string; mode: string }, unknown>;
};

type Subscriber = () => void;

const SLOT_KEYS = {
  aisettingsTest: 'aisettings_test',
} as const;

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
      aisettings_test: emptySlot(),
    };
  }

  getSlots(): RunSlots {
    return this.slots;
  }

  getSlot<K extends keyof RunSlots>(key: K): RunSlots[K] {
    return this.slots[key];
  }

  subscribe(sub: Subscriber): () => void {
    this.subs.add(sub);
    return () => this.subs.delete(sub);
  }

  private emit(): void {
    for (const s of this.subs) s();
  }

  /**
   * Begin a run for the given slot. If a run is already in progress we
   * refuse (return false) so remount / StrictMode never sends twice.
   */
  begin<K extends keyof RunSlots>(
    key: K,
    request: RunSlots[K]['request'],
  ): { abortController: AbortController } | null {
    const slot = this.slots[key];
    if (slot.inProgress) return null;
    const ac = new AbortController();
    slot.request = request;
    slot.streamingText = '';
    slot.result = null;
    slot.error = null;
    slot.inProgress = true;
    slot.abortController = ac;
    this.emit();
    return { abortController: ac };
  }

  appendStream<K extends keyof RunSlots>(key: K, chunk: string): void {
    const slot = this.slots[key];
    if (!slot.inProgress) return;
    slot.streamingText += chunk;
    this.emit();
  }

  finish<K extends keyof RunSlots>(key: K, result: RunSlots[K]['result']): void {
    const slot = this.slots[key];
    slot.inProgress = false;
    slot.result = result;
    slot.streamingText = '';
    slot.abortController = null;
    this.emit();
  }

  fail<K extends keyof RunSlots>(key: K, error: string): void {
    const slot = this.slots[key];
    slot.inProgress = false;
    slot.error = error;
    slot.streamingText = '';
    slot.abortController = null;
    this.emit();
  }

  /** Cancel any in-flight run; safe to call when nothing is running. */
  cancel<K extends keyof RunSlots>(key: K): void {
    const slot = this.slots[key];
    if (slot.abortController) {
      try {
        slot.abortController.abort();
      } catch {
        // Already aborted — ignore.
      }
    }
    slot.inProgress = false;
    slot.request = null;
    slot.streamingText = '';
    slot.result = null;
    slot.error = null;
    slot.abortController = null;
    this.emit();
  }

  /** Wipe every slot (called on logout). */
  reset(): void {
    for (const key of Object.keys(this.slots) as (keyof RunSlots)[]) {
      const slot = this.slots[key];
      if (slot.abortController) {
        try {
          slot.abortController.abort();
        } catch {
          // Ignore.
        }
      }
      slot.request = null;
      slot.streamingText = '';
      slot.result = null;
      slot.error = null;
      slot.inProgress = false;
      slot.abortController = null;
    }
    this.emit();
  }
}

const globalAny = globalThis as unknown as { __adminRunStore?: RunStore };

/**
 * One instance per browser tab. Survives Vite hot-reload so the state
 * doesn't get thrown away between edits.
 */
export const runStore: RunStore =
  globalAny.__adminRunStore ?? (globalAny.__adminRunStore = new RunStore());

export const RUN_SLOT_KEYS = SLOT_KEYS;