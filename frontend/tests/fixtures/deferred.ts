/* A promise the test settles by hand. A mocked api route returns `.promise`; the test
 * releases it inside `await act(async () => d.resolve(value))`, so React has flushed
 * everything the value feeds before the next line runs and the assertion after it can be
 * synchronous. Nothing here waits on the clock: a deferred nobody resolved leaves the
 * screen as it was, and the `getBy*` that expected the data fails at once. */
export interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason: unknown) => void;
}

export function deferred<T = unknown>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
