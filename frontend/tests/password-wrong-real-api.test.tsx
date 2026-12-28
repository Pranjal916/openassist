/* A wrong current password is said in place, and the owner stays signed in. Driven through the REAL `api.ts`
 * (only `fetch` is faked, at the browser's edge): the other password tests mock `api`, so they cannot see what the
 * client does with the status the door answers. A 401 means one thing here, an ended session, and sends a production
 * browser to the sign-in page (`_signedOut`); a wrong password is a refusal of a signed-in owner and must not. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const assign = vi.fn();

/** The door's answers: the page's reads are empty and valid; the password change is refused with `status`. */
function door(status: number, error: string) {
  return vi.fn((url: string) => {
    const path = new URL(url, "http://door").pathname.replace("/api/v1", "");
    const json = (body: unknown, code = 200) =>
      Promise.resolve(new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json" } }));
    if (path === "/password") {
      return json({ error, detail: "That is not your current password." }, status);
    }
    if (path === "/settings") return json({ settings: [] });
    if (path === "/approvals/grants") return json({ grants: [] });
    if (path === "/plugins") return json([]);
    if (path === "/connect/status") return json({ items: [], hostd_reachable: true });
    if (path === "/account") return json({ username: "robin" });
    if (path === "/agents") return json({ count: 0, principals: [], tiers: {}, door: { routes: [], decisions_today: null, chain: null } });
    return json({});
  });
}

async function changeWith(wrong: string) {
  const { default: Settings } = await import("../src/surfaces/settings/Settings");
  render(<MemoryRouter initialEntries={["/settings/security"]}><Settings /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Change" }));
  fireEvent.change(screen.getByLabelText("current"), { target: { value: wrong } });
  fireEvent.change(screen.getByLabelText("new"), { target: { value: "a-new-one" } });
  fireEvent.change(screen.getByLabelText("new again"), { target: { value: "a-new-one" } });
  fireEvent.click(screen.getByRole("button", { name: "Change" }));
}

beforeEach(() => {
  vi.resetModules();            // `leaving` in api.ts is module state: one sign-out per test
  vi.stubEnv("PROD", true);     // the shipped bundle's branch: the browser leaves for /app
  vi.stubGlobal("location", { ...window.location, assign });
  assign.mockReset();
});
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });

describe("a wrong current password, through the real api.ts", () => {
  it("is refused with a status that is not the ended-session one, says so in place, and does not leave the page", async () => {
    vi.stubGlobal("fetch", door(403, "forbidden"));
    await changeWith("not it at all");
    expect((await screen.findByRole("alert")).textContent).toContain("That is not your current password.");
    expect(assign).not.toHaveBeenCalled();
  });

  it("control: a 401 on the same call IS an ended session, and leaves for the sign-in page", async () => {
    vi.stubGlobal("fetch", door(401, "unauthorized"));
    await changeWith("anything");
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/app"));
  });
});
