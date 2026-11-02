import { useCallback, useEffect, useRef } from 'react';

export const TYPEWRITER_TICK_MS = 10;

let segmenter: { segment(text: string): Iterable<{ segment: string }> } | null = null;

function getSegmenter(): { segment(text: string): Iterable<{ segment: string }> } | null {
  if (segmenter) return segmenter;
  try {
    const Seg = (Intl as unknown as {
      Segmenter?: new (locale: string, opts: { granularity: string }) => {
        segment(text: string): Iterable<{ segment: string }>;
      };
    }).Segmenter;
    if (typeof Seg === 'function') {
      segmenter = new Seg('vi', { granularity: 'grapheme' });
      return segmenter;
    }
  } catch {
    // Fall through to code-point splitting below.
  }
  return null;
}

export function splitGraphemes(text: string): string[] {
  if (!text) return [];
  const seg = getSegmenter();
  if (seg) {
    const out: string[] = [];
    for (const part of seg.segment(text)) out.push(part.segment);
    return out;
  }
  return Array.from(text);
}

export function appendDeltaGraphemes(current: string[], delta: string): string[] {
  if (!delta) return current;
  if (current.length === 0) return splitGraphemes(delta);
  const tail = current[current.length - 1];
  const merged = splitGraphemes(tail + delta);
  return [...current.slice(0, -1), ...merged];
}

export function longestCommonPrefixLength(a: string, b: string): number {
  const n = Math.min(a.length, b.length);
  let i = 0;
  while (i < n && a.charCodeAt(i) === b.charCodeAt(i)) i += 1;
  return i;
}

// Adaptive chunking counted in graphemes, never UTF-16 code units.
export function chunkForPending(pending: number): number {
  if (pending < 20) return 1;
  if (pending < 100) return 3;
  return 5;
}

interface QueueState {
  key: string;
  idx: number;
  received: string;
  graphemes: string[];
  shown: number;
  networkDone: boolean;
  revealDone: boolean;
  bypass: boolean;
  stopped: boolean;
  snapshot: unknown;
}

type FlushFn = (
  idx: number,
  displayed: string,
  full: string,
  done: boolean,
  key: string,
  stopped: boolean,
) => void;

function emptyQueue(key: string, idx: number, snapshot: unknown): QueueState {
  return {
    key, idx, received: '', graphemes: [], shown: 0,
    networkDone: false, revealDone: false, bypass: false, stopped: false,
    snapshot,
  };
}

export function pendingCountOf(q: Pick<QueueState, 'graphemes' | 'shown'>): number {
  return Math.max(0, q.graphemes.length - q.shown);
}

// One 10ms timer per mounted component; reveals only the active turn.
export function useTypewriterQueue(flush: FlushFn) {
  const queues = useRef(new Map<string, QueueState>());
  const timerId = useRef<ReturnType<typeof setTimeout> | null>(null);
  const activeKey = useRef<string | null>(null);
  const flushRef = useRef(flush);
  flushRef.current = flush;

  const cancelTimer = useCallback(() => {
    if (timerId.current != null) {
      clearTimeout(timerId.current);
      timerId.current = null;
    }
  }, []);

  const finishQueue = useCallback((q: QueueState) => {
    q.revealDone = true;
    flushRef.current(q.idx, q.graphemes.slice(0, q.shown).join(''), q.received, true, q.key, q.stopped);
    if (activeKey.current === q.key) activeKey.current = null;
    if (queues.current.size === 0 || activeKey.current == null) cancelTimer();
  }, [cancelTimer]);

  const schedule = useCallback(() => {
    if (timerId.current != null) return;
    if (activeKey.current == null) return;
    timerId.current = setTimeout(() => {
      timerId.current = null;
      tickRef.current();
    }, TYPEWRITER_TICK_MS);
  }, []);

  const tick = useCallback(() => {
    const key = activeKey.current;
    if (key == null) return;
    const q = queues.current.get(key);
    if (q == null) {
      activeKey.current = null;
      return;
    }
    if (q.stopped || q.revealDone) {
      activeKey.current = null;
      return;
    }
    if (q.bypass) {
      q.shown = q.graphemes.length;
      if (q.networkDone) {
        finishQueue(q);
        return;
      }
      flushRef.current(q.idx, q.received, q.received, false, q.key, false);
      // Queue drained but network open: pause timer, a new delta restarts it.
      return;
    }
    const pending = pendingCountOf(q);
    if (pending <= 0) {
      if (q.networkDone) {
        finishQueue(q);
        return;
      }
      // Temporarily empty between deltas is not completion: pause, no Markdown.
      return;
    }
    const take = Math.min(chunkForPending(pending), pending);
    q.shown = Math.min(q.graphemes.length, q.shown + take);
    if (q.networkDone && q.shown >= q.graphemes.length) {
      finishQueue(q);
      return;
    }
    flushRef.current(q.idx, q.graphemes.slice(0, q.shown).join(''), q.received, false, q.key, false);
    schedule();
  }, [finishQueue, schedule]);

  const tickRef = useRef(tick);
  tickRef.current = tick;

  const ensureLoop = useCallback(() => {
    if (timerId.current != null) return;
    if (activeKey.current == null) return;
    const q = queues.current.get(activeKey.current);
    if (!q || q.stopped || q.revealDone) return;
    if (!q.bypass && pendingCountOf(q) <= 0 && !q.networkDone) {
      // Nothing to reveal yet; a later delta or final restarts the timer.
      return;
    }
    schedule();
  }, [schedule]);

  const beginTurn = useCallback((key: string, idx: number, snapshot: unknown) => {
    const prevKey = activeKey.current;
    if (prevKey != null && prevKey !== key) {
      const prev = queues.current.get(prevKey);
      if (prev && !prev.revealDone && !prev.stopped) {
        prev.shown = prev.graphemes.length;
        prev.networkDone = true;
        flushRef.current(prev.idx, prev.received, prev.received, true, prev.key, false);
        prev.revealDone = true;
      }
    }
    cancelTimer();
    activeKey.current = key;
    queues.current.set(key, emptyQueue(key, idx, snapshot));
  }, [cancelTimer]);

  const appendDelta = useCallback((key: string, idx: number, delta: string) => {
    if (!delta) return;
    let q = queues.current.get(key);
    if (!q) {
      q = emptyQueue(key, idx, null);
      queues.current.set(key, q);
    }
    if (q.stopped || q.revealDone) return;
    q.idx = idx;
    q.received += delta;
    q.graphemes = appendDeltaGraphemes(q.graphemes, delta);
    if (q.bypass) {
      q.shown = q.graphemes.length;
      flushRef.current(q.idx, q.received, q.received, false, q.key, false);
      if (q.networkDone) finishQueue(q);
      return;
    }
    if (activeKey.current !== key) activeKey.current = key;
    ensureLoop();
  }, [ensureLoop, finishQueue]);

  const enqueueFinalB = useCallback((key: string, idx: number, text: string) => {
    const body = text || '';
    let q = queues.current.get(key);
    if (!q) {
      q = emptyQueue(key, idx, null);
      queues.current.set(key, q);
    }
    if (q.stopped || q.revealDone) return;
    q.idx = idx;
    q.received = body;
    q.graphemes = splitGraphemes(body);
    q.shown = 0;
    q.networkDone = true;
    flushRef.current(q.idx, '', q.received, false, q.key, false);
    if (q.bypass) {
      q.shown = q.graphemes.length;
      flushRef.current(q.idx, q.received, q.received, false, q.key, false);
    }
    if (activeKey.current !== key) activeKey.current = key;
    ensureLoop();
  }, [ensureLoop]);

  const finishBranchA = useCallback((key: string, suffix: string) => {
    const q = queues.current.get(key);
    if (!q || q.stopped || q.revealDone) return;
    if (suffix) {
      q.received += suffix;
      q.graphemes = appendDeltaGraphemes(q.graphemes, suffix);
      if (q.bypass) {
        q.shown = q.graphemes.length;
        flushRef.current(q.idx, q.received, q.received, false, q.key, false);
      }
    }
    q.networkDone = true;
    if (q.bypass && q.shown >= q.graphemes.length) {
      finishQueue(q);
      return;
    }
    if (q.shown >= q.graphemes.length) {
      finishQueue(q);
      return;
    }
    if (activeKey.current !== key) activeKey.current = key;
    ensureLoop();
  }, [ensureLoop, finishQueue]);

  const showAll = useCallback((key: string) => {
    const q = queues.current.get(key);
    if (!q || q.revealDone) return;
    q.bypass = true;
    q.shown = q.graphemes.length;
    flushRef.current(q.idx, q.received, q.received, false, q.key, false);
    if (q.networkDone) finishQueue(q);
    else {
      if (activeKey.current !== key) activeKey.current = key;
      ensureLoop();
    }
  }, [ensureLoop, finishQueue]);

  const stop = useCallback((key: string) => {
    const q = queues.current.get(key);
    if (!q || q.revealDone) return;
    q.stopped = true;
    q.networkDone = true;
    flushRef.current(q.idx, q.graphemes.slice(0, q.shown).join(''), q.received, true, q.key, true);
    if (activeKey.current === key) {
      activeKey.current = null;
      cancelTimer();
    }
  }, [cancelTimer]);

  const cancelAll = useCallback(() => {
    cancelTimer();
    activeKey.current = null;
    queues.current.clear();
  }, [cancelTimer]);

  const getReceived = useCallback((key: string) => queues.current.get(key)?.received ?? '', []);
  const getPending = useCallback((key: string) => {
    const q = queues.current.get(key);
    return q ? pendingCountOf(q) : 0;
  }, []);
  const isStopped = useCallback((key: string) => {
    const q = queues.current.get(key);
    return q == null || q.stopped || q.revealDone;
  }, []);

  const dropKey = useCallback((key: string) => {
    queues.current.delete(key);
    if (activeKey.current === key) {
      activeKey.current = null;
      cancelTimer();
    }
  }, [cancelTimer]);

  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState !== 'visible') return;
      const key = activeKey.current;
      const q = key != null ? queues.current.get(key) : null;
      if (!q || q.stopped || q.revealDone || q.bypass) return;
      // Resume without catching up missed ticks: next tick reveals one chunk.
      if (pendingCountOf(q) > 0 && timerId.current == null) schedule();
    };
    document.addEventListener('visibilitychange', onVis);
    return () => {
      document.removeEventListener('visibilitychange', onVis);
      cancelTimer();
      queues.current.clear();
      activeKey.current = null;
    };
  }, [cancelTimer, schedule]);

  return { beginTurn, appendDelta, enqueueFinalB, finishBranchA, showAll, stop, cancelAll, dropKey, getReceived, getPending, isStopped };
}

export type TypewriterControls = ReturnType<typeof useTypewriterQueue>;
