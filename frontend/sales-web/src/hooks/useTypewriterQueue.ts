import { useCallback, useEffect, useRef } from 'react';

export const TYPEWRITER_INTERVAL_MS = 25;
export const TYPEWRITER_MAX_PER_FRAME = 12;
export const TYPEWRITER_MAX_ELAPSED_MS = 120;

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

interface QueueState {
  key: string;
  idx: number;
  received: string;
  graphemes: string[];
  shown: number;
  accMs: number;
  networkDone: boolean;
  revealDone: boolean;
  bypass: boolean;
  stopped: boolean;
  snapshot: unknown;
  lastTs: number;
}

type FlushFn = (idx: number, displayed: string, full: string, done: boolean, key: string) => void;

function emptyQueue(key: string, idx: number, snapshot: unknown): QueueState {
  return {
    key, idx, received: '', graphemes: [], shown: 0, accMs: 0,
    networkDone: false, revealDone: false, bypass: false, stopped: false,
    snapshot, lastTs: 0,
  };
}

export function useTypewriterQueue(flush: FlushFn) {
  const queues = useRef(new Map<string, QueueState>());
  const rafId = useRef<number | null>(null);
  const activeKey = useRef<string | null>(null);
  const flushRef = useRef(flush);
  flushRef.current = flush;

  const cancelRaf = useCallback(() => {
    if (rafId.current != null) {
      cancelAnimationFrame(rafId.current);
      rafId.current = null;
    }
  }, []);

  const finishQueue = useCallback((q: QueueState) => {
    q.revealDone = true;
    flushRef.current(q.idx, q.graphemes.slice(0, q.shown).join(''), q.received, true, q.key);
    if (activeKey.current === q.key) activeKey.current = null;
    if (queues.current.size === 0 || activeKey.current == null) cancelRaf();
  }, [cancelRaf]);

  const tick = useCallback((ts: number) => {
    rafId.current = null;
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
    if (q.lastTs === 0) q.lastTs = ts;
    let elapsed = ts - q.lastTs;
    if (!Number.isFinite(elapsed) || elapsed < 0) elapsed = 0;
    elapsed = Math.min(elapsed, TYPEWRITER_MAX_ELAPSED_MS);
    q.lastTs = ts;
    if (q.bypass) {
      q.shown = q.graphemes.length;
      q.accMs = 0;
      flushRef.current(q.idx, q.received, q.received, false, q.key);
      if (q.networkDone) {
        finishQueue(q);
        return;
      }
      rafId.current = requestAnimationFrame(tick);
      return;
    }
    q.accMs += elapsed;
    const budget = Math.floor(q.accMs / TYPEWRITER_INTERVAL_MS);
    const step = Math.min(budget, TYPEWRITER_MAX_PER_FRAME);
    if (step > 0) q.accMs -= step * TYPEWRITER_INTERVAL_MS;
    else q.accMs = Math.min(q.accMs, TYPEWRITER_INTERVAL_MS * 2);
    if (step > 0 && q.shown < q.graphemes.length) {
      q.shown = Math.min(q.graphemes.length, q.shown + step);
      const done = q.networkDone && q.shown >= q.graphemes.length;
      flushRef.current(q.idx, q.graphemes.slice(0, q.shown).join(''), q.received, done, q.key);
      if (done) {
        finishQueue(q);
        return;
      }
    } else if (q.networkDone && q.shown >= q.graphemes.length) {
      finishQueue(q);
      return;
    }
    rafId.current = requestAnimationFrame(tick);
  }, [finishQueue]);

  const ensureLoop = useCallback(() => {
    if (rafId.current == null && activeKey.current != null) {
      const q = queues.current.get(activeKey.current);
      if (q) q.lastTs = 0;
      rafId.current = requestAnimationFrame(tick);
    }
  }, [tick]);

  const beginTurn = useCallback((key: string, idx: number, snapshot: unknown) => {
    const prevKey = activeKey.current;
    if (prevKey != null && prevKey !== key) {
      const prev = queues.current.get(prevKey);
      if (prev && !prev.revealDone && !prev.stopped) {
        prev.shown = prev.graphemes.length;
        prev.networkDone = true;
        flushRef.current(prev.idx, prev.received, prev.received, true, prev.key);
        prev.revealDone = true;
      }
    }
    cancelRaf();
    activeKey.current = key;
    queues.current.set(key, emptyQueue(key, idx, snapshot));
  }, [cancelRaf]);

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
      flushRef.current(q.idx, q.received, q.received, false, q.key);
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
    q.accMs = 0;
    q.networkDone = true;
    flushRef.current(q.idx, '', q.received, false, q.key);
    if (q.bypass) {
      q.shown = q.graphemes.length;
      flushRef.current(q.idx, q.received, q.received, false, q.key);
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
        flushRef.current(q.idx, q.received, q.received, false, q.key);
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
    flushRef.current(q.idx, q.received, q.received, false, q.key);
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
    flushRef.current(q.idx, q.graphemes.slice(0, q.shown).join(''), q.received, true, q.key);
    if (activeKey.current === key) {
      activeKey.current = null;
      cancelRaf();
    }
  }, [cancelRaf]);

  const cancelAll = useCallback(() => {
    cancelRaf();
    activeKey.current = null;
    queues.current.clear();
  }, [cancelRaf]);

  const getReceived = useCallback((key: string) => queues.current.get(key)?.received ?? '', []);
  const isStopped = useCallback((key: string) => {
    const q = queues.current.get(key);
    return q == null || q.stopped || q.revealDone;
  }, []);

  const dropKey = useCallback((key: string) => {
    queues.current.delete(key);
    if (activeKey.current === key) {
      activeKey.current = null;
      cancelRaf();
    }
  }, [cancelRaf]);

  useEffect(() => {
    const onVis = () => {
      const key = activeKey.current;
      const q = key != null ? queues.current.get(key) : null;
      if (q) q.lastTs = 0;
    };
    document.addEventListener('visibilitychange', onVis);
    return () => {
      document.removeEventListener('visibilitychange', onVis);
      cancelRaf();
      queues.current.clear();
      activeKey.current = null;
    };
  }, [cancelRaf]);

  return { beginTurn, appendDelta, enqueueFinalB, finishBranchA, showAll, stop, cancelAll, dropKey, getReceived, isStopped };
}

export type TypewriterControls = ReturnType<typeof useTypewriterQueue>;
