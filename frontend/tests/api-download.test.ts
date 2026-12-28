/* `download()` is `api()`'s sibling for an answer that is a file: same prefix, same credential
 * rules, the same `ApiError` for a refusal, and the file's own name from the server. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, download } from "../src/kernel/lib/api";

afterEach(() => vi.unstubAllGlobals());

describe("download", () => {
  it("POSTs under /api/v1 and returns the file with the name the server gave it", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(new Uint8Array([80, 75, 3, 4]), {
      status: 200,
      headers: { "Content-Disposition": 'attachment; filename="openassist-export-1.zip"' },
    }));
    vi.stubGlobal("fetch", fetchMock);
    const got = await download("/export");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/export");
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: "POST", credentials: "same-origin" });
    expect(got.filename).toBe("openassist-export-1.zip");
    expect(got.blob.size).toBe(4);
  });

  it("throws the server's sentence and code on a refusal, as api() does", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ error: "export_too_large", detail: "The archive would be 300.0 MB" }),
      { status: 413 })));
    const refused = await download("/export").catch((e: unknown) => e);
    expect(refused).toBeInstanceOf(ApiError);
    expect(refused).toMatchObject({ status: 413, code: "export_too_large",
      message: "The archive would be 300.0 MB" });
  });
});
