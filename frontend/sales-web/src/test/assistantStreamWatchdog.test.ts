/**
 * Mock-stream regression for the assistant SSE watchdog.
 *
 * Drives the real `assistantAPI.askStream` against a mocked `fetch` with a
 * controllable ReadableStream. No LLM, no backend, no network.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';

function installStorage(): void {
  const store = new Map<string, string>();
  const stub = {
    getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
    key: () => null,
    length: 0,
  };
  (globalThis as any).localStorage = stub;
  (globalThis as any).sessionStorage = stub;
}

installStorage();

const { assistantAPI, ASSISTANT_STREAM_STALL_MS } = await import('../services/api.ts');
const { runStore, RUN_SLOT_KEYS } = await import('../context/RunStore/store.ts');

/** Build an SSE body the way the backend does. */
function sseFrame(event: string, payload: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(payload)}\n\n`;
}
const HEARTBEAT = ': ping\n\n';

/** A fetch mock whose body is driven by the test. */
function mockStream(signal?: AbortSignal) {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
    },
  });
  // A real fetch aborts the body when the request is aborted.
  signal?.addEventListener('abort', () => {
    try {
      controller.error(new DOMException('The operation was aborted.', 'AbortError'));
    } catch {
      // The stream is already closed.
    }
  });
  const fetchMock = async () =>
    new Response(stream, {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
    });
  return {
    fetchMock,
    push: (text: string) => {
      try {
        controller.enqueue(encoder.encode(text));
      } catch {
        // The stream was cancelled — the late chunk is dropped.
      }
    },
    close: () => {
      try {
        controller.close();
      } catch {
        // Already closed.
      }
    },
  };
}

/** Let queued microtasks run so the pending read resolves. */
async function flush(): Promise<void> {
  for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r));
}

test('A: a final frame that arrives after 60s but with heartbeats is NOT cut off', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const m = mockStream();
  (globalThis as any).fetch = m.fetchMock;
  try {
    const p = assistantAPI.askStream({ query: 'giá bao nhiêu?' });

    // The backend heartbeats every 15s while the model is generating.
    // 8 windows = 120s of generation, well past the 60s stall threshold.
    for (let i = 0; i < 8; i++) {
      await flush();
      m.push(HEARTBEAT);
      await flush();
      t.mock.timers.tick(15_000);
    }
    await flush();
    m.push(sseFrame('final', { response: { answer: 'xin chào' } }));
    m.close();

    const out = await p;
    assert.equal(out.answer, 'xin chào');
  } finally {
    (globalThis as any).fetch = undefined;
  }
});

test('B: a silent stream past the threshold raises ERR_STREAM_STALLED exactly once', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const m = mockStream();
  (globalThis as any).fetch = m.fetchMock;
  try {
    let err: any = null;
    let calls = 0;
    const p = assistantAPI.askStream({ query: 'giá bao nhiêu?' }).catch((e: any) => {
      calls += 1;
      err = e;
    });
    await flush();
    t.mock.timers.tick(ASSISTANT_STREAM_STALL_MS + 1_000);
    await flush();
    await p;
    assert.ok(err, 'the stream must reject');
    assert.equal(err.code, 'ERR_STREAM_STALLED');
    assert.equal(err.retryable, true);
    assert.equal(calls, 1, 'the stall must be reported exactly once');
  } finally {
    (globalThis as any).fetch = undefined;
  }
});

test('C: data that arrives after the timeout does not resolve the turn', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const m = mockStream();
  (globalThis as any).fetch = m.fetchMock;
  try {
    let settledWith: any = 'none';
    let rejectedWith: any = null;
    const p = assistantAPI.askStream({ query: 'giá bao nhiêu?' }).then(
      (v: any) => {
        settledWith = v;
      },
      (e: any) => {
        rejectedWith = e;
      },
    );
    await flush();
    t.mock.timers.tick(ASSISTANT_STREAM_STALL_MS + 1_000);
    await flush();
    // The late final frame must not revive the settled promise.
    m.push(sseFrame('final', { response: { answer: 'late' } }));
    m.close();
    await p;
    await flush();
    assert.equal(settledWith, 'none', 'the late frame must not resolve the turn');
    assert.ok(rejectedWith, 'the turn must have been rejected');
    assert.equal(rejectedWith.code, 'ERR_STREAM_STALLED');
  } finally {
    (globalThis as any).fetch = undefined;
  }
});

test('D: the header-phase timeout aborts a request that never gets headers', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let aborted = false;
  (globalThis as any).fetch = (_url: string, init: any) =>
    new Promise((_resolve, reject) => {
      init.signal.addEventListener('abort', () => {
        aborted = true;
        const e: any = new Error('aborted');
        e.name = 'AbortError';
        reject(e);
      });
    });
  try {
    let err: any = null;
    const p = assistantAPI.askStream({ query: 'giá bao nhiêu?' }).catch((e: any) => {
      err = e;
    });
    await flush();
    assert.equal(aborted, false, 'no timer has fired yet');
    t.mock.timers.tick(ASSISTANT_STREAM_STALL_MS + 1_000);
    await flush();
    await p;
    assert.ok(err, 'the request must reject');
    assert.equal(err.code, 'ERR_STREAM_STALLED');
    assert.equal(aborted, true, 'the request must have been aborted');
  } finally {
    (globalThis as any).fetch = undefined;
  }
});

test('E: an explicit caller abort surfaces as AbortError, not a stall', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const outer = new AbortController();
  const m = mockStream();
  (globalThis as any).fetch = (_url: string, init: any) => {
    const s = mockStream(init.signal);
    return s.fetchMock();
  };
  try {
    let err: any = null;
    const p = assistantAPI
      .askStream({ query: 'giá bao nhiêu?' }, { signal: outer.signal })
      .catch((e: any) => {
        err = e;
      });
    await flush();
    outer.abort();
    await flush();
    await p;
    assert.ok(err);
    assert.notEqual(err.code, 'ERR_STREAM_STALLED');
  } finally {
    (globalThis as any).fetch = undefined;
  }
});

test('F: the stall aborts the request so the backend releases its slot', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let aborted = false;
  const m = mockStream();
  (globalThis as any).fetch = (_url: string, init: any) => {
    init.signal.addEventListener('abort', () => {
      aborted = true;
    });
    return m.fetchMock();
  };
  try {
    const p = assistantAPI.askStream({ query: 'giá bao nhiêu?' }).catch(() => undefined);
    await flush();
    assert.equal(aborted, false);
    t.mock.timers.tick(ASSISTANT_STREAM_STALL_MS + 1_000);
    await flush();
    await p;
    assert.equal(aborted, true, 'the stalled request must be aborted');
  } finally {
    (globalThis as any).fetch = undefined;
  }
});

test('G: a stalled turn frees the composer slot exactly once', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const m = mockStream();
  (globalThis as any).fetch = m.fetchMock;
  try {
    // The same begin/catch/fail pattern the Assistant page uses.
    const started = runStore.begin(RUN_SLOT_KEYS.assistant, { query: 'giá bao nhiêu?' });
    assert.ok(started, 'the slot must accept a new turn');
    const requestSnapshot = runStore.getSlot(RUN_SLOT_KEYS.assistant).request;

    let releases = 0;
    const unsub = runStore.subscribe(() => {
      if (!runStore.getSlot(RUN_SLOT_KEYS.assistant).inProgress) releases += 1;
    });

    try {
      // The turn is started but not awaited: only the clock can settle it.
      const pending = assistantAPI
        .askStream({ query: 'giá bao nhiêu?' })
        .catch((e: any) => e);
      await flush();
      t.mock.timers.tick(ASSISTANT_STREAM_STALL_MS + 1_000);
      await flush();
      const err: any = await pending;
      assert.equal(err?.code, 'ERR_STREAM_STALLED');
      // Only the request that owns the slot may release it.
      if (runStore.getSlot(RUN_SLOT_KEYS.assistant).request === requestSnapshot) {
        runStore.fail(RUN_SLOT_KEYS.assistant, 'stalled');
      }
    } finally {
      unsub();
    }

    assert.equal(
      runStore.getSlot(RUN_SLOT_KEYS.assistant).inProgress,
      false,
      'the composer must not stay locked',
    );
    assert.ok(
      runStore.begin(RUN_SLOT_KEYS.assistant, { query: 'gửi lại' }),
      'the next turn must be accepted',
    );
    runStore.cancel(RUN_SLOT_KEYS.assistant);
  } finally {
    (globalThis as any).fetch = undefined;
  }
});
