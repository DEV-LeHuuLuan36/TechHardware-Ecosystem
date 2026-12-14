/**
 * React hook for one slot of the Sales Portal run store.
 */

import { useSyncExternalStore } from 'react';
import { runStore, RunSlots } from './store';

export function useRunSlot<K extends keyof RunSlots>(key: K): RunSlots[K] {
  const subscribe = (cb: () => void) => runStore.subscribe(cb);
  const getSnapshot = () => runStore.getSlot(key);
  const getServerSnapshot = (): RunSlots[K] => ({
    request: null,
    streamingText: '',
    result: null,
    error: null,
    inProgress: false,
    abortController: null,
  }) as RunSlots[K];
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

export function useRunActions() {
  return {
    begin: runStore.begin.bind(runStore),
    appendStream: runStore.appendStream.bind(runStore),
    finish: runStore.finish.bind(runStore),
    fail: runStore.fail.bind(runStore),
    cancel: runStore.cancel.bind(runStore),
    reset: runStore.reset.bind(runStore),
  };
}