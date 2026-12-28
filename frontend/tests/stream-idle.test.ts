/* `readSSE`'s idle timeout. Every stream the browser holds (the live feed, a chat turn, a followed run)
 * is read through it, and a connection that dies silently (a laptop that slept, a Wi-Fi
 * roam, a NAT entry that timed out) delivers nothing and raises nothing. Before the timeout the read
 * waited until TCP gave up, minutes later, with the badge green and the spinner turning. The server
 * pings every 15 s, so STALL_MS (three pings) of nothing means the connection is gone. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { readSSE, STALL_MS, StreamStalled } from "../src/kernel/lib/api";

const enc = new TextEncoder();

/** A response whose body the test feeds by hand, and whose cancellation it can see. */
function feed() {
  let push: (text: string) => void = () => {};
  let end: () => void = () => {};
  let cancelled = false;
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      push = (text) => controller.enqueue(enc.encode(text));
      end = () => controller.close();
    },
    cancel() { cancelled = true; },
  });
  return { response: new Response(body), push: (t: string) => push(t), end: () => end(),
           wasCancelled: () => cancelled };
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe("readSSE, a connection that goes quiet", () => {
  it("gives up after STALL_MS of silence, says so, and lets the connection go", async () => {
    const source = feed();
    const frames: string[] = [];
    const reading = readSSE(source.response, (name) => frames.push(name));
    const outcome = reading.then(() => "ended", (error: unknown) => error);

    source.push("event: hello\ndata: {}\n\n");
    await vi.advanceTimersByTimeAsync(STALL_MS - 1_000);
    expect(frames).toEqual(["hello"]);

    await vi.advanceTimersByTimeAsync(2_000);
    const error = await outcome;
    expect(error).toBeInstanceOf(StreamStalled);
    expect((error as Error).message).toMatch(/no word from the server for 45 s/);
    expect(source.wasCancelled()).toBe(true);
  });

  it("keeps reading while pings keep arriving, however long the run is", async () => {
    const source = feed();
    const frames: string[] = [];
    const reading = readSSE(source.response, (name) => frames.push(name));
    const outcome = reading.then(() => "ended", (error: unknown) => error);

    for (let beat = 0; beat < 12; beat += 1) {           // three minutes of 15 s pings
      await vi.advanceTimersByTimeAsync(15_000);
      source.push('event: ping\ndata: {"ts": 1}\n\n');
    }
    source.end();
    expect(await outcome).toBe("ended");
    expect(frames).toHaveLength(12);
    expect(source.wasCancelled()).toBe(false);
  });

  it("counts any bytes as proof of life, a comment line included", async () => {
    const source = feed();
    const reading = readSSE(source.response, () => {});
    const outcome = reading.then(() => "ended", (error: unknown) => error);
    await vi.advanceTimersByTimeAsync(STALL_MS - 5_000);
    source.push(": still here\n\n");
    await vi.advanceTimersByTimeAsync(STALL_MS - 5_000);
    source.end();
    expect(await outcome).toBe("ended");
  });

  it("leaves no timer behind once the stream ends", async () => {
    const source = feed();
    const reading = readSSE(source.response, () => {});
    source.end();
    await reading;
    expect(vi.getTimerCount()).toBe(0);
  });
});
