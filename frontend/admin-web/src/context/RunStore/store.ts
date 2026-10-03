/**
 * App-level singleton run/stream store for the Admin Portal.
 *
 * Survives route navigation so an AI request keeps running even when
 * the operator switches tabs or opens another page in the same tab.
 *
 * Each "slot" (e.g. `aisettings_test`) carries:
 *   - prompt / input captured at submit time
 *   - accumulated streaming text
 *   - finished result (if any)
 *   - error string (if any)
 *   - in-progress flag
 *   - abort controller (so a manual Stop really cancels the request)
 *
 * `useSyncExternalStore` requires `getSnapshot` to return a stable
 * reference between consecutive calls when nothing changes. Mutating
 * the slot in place keeps the same object reference, so subscribers
 * never re-render. We therefore rebuild the slot as a new object on
 * every mutation; React sees a fresh reference and re-renders.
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
  /** Monotonic counter; bumped on every mutation so React sees new refs. */
  private version = 0;

  constructor() {
    this.slots = {
      aisettings_test: emptySlot(),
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
    this.version += 1;
    for (const s of this.subs) s();
  }

  /**
   * Start a run for the given slot. If a run is already in progress we
   * refuse (return null) so remount / StrictMode never sends twice.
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

  /** Cancel any in-flight run; safe to call when nothing is running. */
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

  /** Wipe every slot (called on logout). */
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

const globalAny = globalThis as unknown as { __adminRunStore?: RunStore };

/**
 * One instance per browser tab. Survives Vite hot-reload so the state
 * doesn't get thrown away between edits.
 */
export const runStore: RunStore =
  globalAny.__adminRunStore ?? (globalAny.__adminRunStore = new RunStore());

export const RUN_SLOT_KEYS = SLOT_KEYS;