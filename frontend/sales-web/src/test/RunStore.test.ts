import { describe, it, expect, beforeEach } from 'vitest';
import {
  RUN_SLOT_KEYS,
  runStore,
  contentSlotKeyForMode,
  ContentMode,
} from '../context/RunStore/store';

/**
 * Standalone run-store test for sales-web (no @testing-library).
 *
 * We exercise the store directly. The reactivity property is also
 * covered by the admin-web suite (same store shape). The unique
 * thing here is that the four content chế độ must be independent
 * slots so navigating between them does not cancel the other run.
 */

describe('Sales run store (standalone)', () => {
  beforeEach(() => {
    runStore.reset();
  });

  it('keeps the four content modes in independent slots', () => {
    const modes: ContentMode[] = ['tuvan', 'guikhach', 'kichban', 'marketing'];
    modes.forEach((m) => {
      const key = contentSlotKeyForMode(m);
      runStore.begin(key, {
        contentType: 'x',
        sourceQuery: m,
        tone: 'friendly',
      });
    });
    for (const m of modes) {
      const key = contentSlotKeyForMode(m);
      const slot = runStore.getSlot(key);
      expect(slot.inProgress).toBe(true);
      expect(slot.request?.sourceQuery).toBe(m);
    }
  });
  it('assistant slot flips inProgress on begin', () => {
    expect(runStore.getSlot(RUN_SLOT_KEYS.assistant).inProgress).toBe(false);
    runStore.begin(RUN_SLOT_KEYS.assistant, { query: 'Báo giá iPhone' });
    const slot = runStore.getSlot(RUN_SLOT_KEYS.assistant);
    expect(slot.inProgress).toBe(true);
    expect(slot.request?.query).toBe('Báo giá iPhone');
  });

  it('refuses a second begin while a slot is busy', () => {
    runStore.begin(RUN_SLOT_KEYS.assistant, { query: 'a' });
    const second = runStore.begin(RUN_SLOT_KEYS.assistant, { query: 'b' });
    expect(second).toBeNull();
  });

  it('cancel returns the slot to idle without dropping context', () => {
    runStore.begin(RUN_SLOT_KEYS.assistant, { query: 'q' });
    runStore.appendStream(RUN_SLOT_KEYS.assistant, 'partial');
    expect(runStore.getSlot(RUN_SLOT_KEYS.assistant).inProgress).toBe(true);
    runStore.cancel(RUN_SLOT_KEYS.assistant);
    // Re-fetch because cancel() replaces the slot object with a new
    // reference (immutable update, see store.ts).
    const slot = runStore.getSlot(RUN_SLOT_KEYS.assistant);
    expect(slot.inProgress).toBe(false);
    expect(slot.streamingText).toBe('');
    expect(slot.request).toBeNull();
  });

  it('finish writes the result and clears the streaming buffer', () => {
    runStore.begin(RUN_SLOT_KEYS.assistant, { query: 'q' });
    runStore.appendStream(RUN_SLOT_KEYS.assistant, 'abc');
    runStore.finish(RUN_SLOT_KEYS.assistant, {
      answer: 'final answer',
      outcome: 'OK',
    });
    const slot = runStore.getSlot(RUN_SLOT_KEYS.assistant);
    expect(slot.inProgress).toBe(false);
    expect(slot.result?.answer).toBe('final answer');
    expect(slot.streamingText).toBe('');
  });

  it('emits a fresh slot reference on every mutation', () => {
    const key = RUN_SLOT_KEYS.assistant;
    const a = runStore.getSlot(key);
    runStore.begin(key, { query: 'q' });
    const b = runStore.getSlot(key);
    expect(b).not.toBe(a);
    runStore.appendStream(key, 'x');
    const c = runStore.getSlot(key);
    expect(c).not.toBe(b);
  });
});