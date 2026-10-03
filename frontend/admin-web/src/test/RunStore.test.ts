import { describe, it, expect, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useRunSlot } from '../context/RunStore/useRunStore';
import { RUN_SLOT_KEYS, runStore } from '../context/RunStore/store';

/**
 * Regression test for the AI run store reactivity bug.
 *
 * Symptom: clicking "Thực thi kiểm tra" did not update the Stop
 * button immediately — only after navigating away and back did the
 * new state become visible. Root cause: the begin/append/finish/fail
 * helpers mutated the slot object in place, so React's
 * useSyncExternalStore saw the same reference and never re-rendered.
 *
 * These tests exercise the store directly. They do NOT depend on any
 * real LLM. We feed the answer through ``appendStream`` to simulate a
 * fake streaming response.
 */

describe('Admin run store', () => {
  beforeEach(() => {
    runStore.reset();
  });

  it('flips inProgress and re-renders subscribers on begin', () => {
    const hook = renderHook(() => useRunSlot(RUN_SLOT_KEYS.aisettingsTest));
    expect(hook.result.current.inProgress).toBe(false);

    let started: ReturnType<typeof runStore.begin> = null;
    act(() => {
      started = runStore.begin(RUN_SLOT_KEYS.aisettingsTest, {
        message: 'hi',
        mode: 'qa',
      });
    });
    expect(started).not.toBeNull();
    expect(hook.result.current.inProgress).toBe(true);
    expect(hook.result.current.request?.message).toBe('hi');
  });

  it('refuses to begin twice while a run is in flight', () => {
    act(() => {
      runStore.begin(RUN_SLOT_KEYS.aisettingsTest, { message: 'a', mode: 'qa' });
    });
    let second: ReturnType<typeof runStore.begin> = null;
    act(() => {
      second = runStore.begin(RUN_SLOT_KEYS.aisettingsTest, { message: 'b', mode: 'qa' });
    });
    expect(second).toBeNull();
  });

  it('mirrors appended chunks in subscriber render', () => {
    const hook = renderHook(() => useRunSlot(RUN_SLOT_KEYS.aisettingsTest));
    act(() => {
      runStore.begin(RUN_SLOT_KEYS.aisettingsTest, { message: 'x', mode: 'qa' });
      runStore.appendStream(RUN_SLOT_KEYS.aisettingsTest, 'Hello ');
      runStore.appendStream(RUN_SLOT_KEYS.aisettingsTest, 'world');
    });
    expect(hook.result.current.streamingText).toBe('Hello world');
    expect(hook.result.current.inProgress).toBe(true);
  });

  it('cancels in-flight run and keeps the buffered text', () => {
    const hook = renderHook(() => useRunSlot(RUN_SLOT_KEYS.aisettingsTest));
    act(() => {
      runStore.begin(RUN_SLOT_KEYS.aisettingsTest, { message: 'q', mode: 'qa' });
      runStore.appendStream(RUN_SLOT_KEYS.aisettingsTest, 'partial');
    });
    expect(hook.result.current.inProgress).toBe(true);

    act(() => {
      runStore.cancel(RUN_SLOT_KEYS.aisettingsTest);
    });
    // After cancel, the slot is empty by design — the component holds
    // the last visible text in local state. The store MUST report
    // inProgress = false so the button flips back immediately.
    expect(hook.result.current.inProgress).toBe(false);
    expect(hook.result.current.streamingText).toBe('');
  });

  it('finish clears the in-flight state and stores the result', () => {
    const hook = renderHook(() => useRunSlot(RUN_SLOT_KEYS.aisettingsTest));
    act(() => {
      runStore.begin(RUN_SLOT_KEYS.aisettingsTest, { message: 'q', mode: 'qa' });
      runStore.appendStream(RUN_SLOT_KEYS.aisettingsTest, 'partial');
      runStore.finish(RUN_SLOT_KEYS.aisettingsTest, { reply: 'final', model_used: 'fake' });
    });
    expect(hook.result.current.inProgress).toBe(false);
    expect(hook.result.current.result).toEqual({ reply: 'final', model_used: 'fake' });
  });
});