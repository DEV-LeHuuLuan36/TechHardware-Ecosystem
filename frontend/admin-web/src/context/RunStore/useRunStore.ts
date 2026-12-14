/**
 * React hook for reading one slot of the run store. Components call
 * `useRunSlot('aisettings_test')` and re-render when the slot changes.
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