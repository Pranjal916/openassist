/* Settings › Security: the password row posts to /password, and the push row saves `ntfy.topic` through
 * PUT /settings and says what the test post's answer was. Channels have no backend and are not drawn. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

const mocks = vi.hoisted(() => ({ api: vi.fn(), topic: "" as string, tested: { sent: true, detail: "" } }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
}));

import { quiet } from "./fixtures/settingsWorld";
import Settings from "../src/surfaces/settings/Settings";

const topicRow = () => ({ key: "ntfy.topic", label: "ntfy topic", help: "", kind: "string", choices: [],
                         minimum: null, maximum: null, value: mocks.topic });

function answer(path: string, init?: { method?: string; body?: { values?: Record<string, string> } }): Promise<unknown> {
  if (path === "/settings" && init?.method === "PUT") {
    mocks.topic = init.body?.values?.["ntfy.topic"] ?? mocks.topic;
    return Promise.resolve({ saved: init.body?.values });
  }
  if (path === "/settings") return Promise.resolve({ settings: [topicRow()] });
  if (path === "/settings/ntfy/test") return Promise.resolve(mocks.tested);
  if (path === "/password") return Promise.resolve({ ok: true });
  return Promise.resolve(quiet(path));
}

const at = (path: string) => render(<MemoryRouter initialEntries={[path]}><Settings /></MemoryRouter>);

describe("Settings › Security", () => {
  it("the password row posts to /password", async () => {
    mocks.api.mockImplementation(answer);
    at("/settings/security");
    await screen.findByText("Password");
    expect(screen.getByText(/Signs you in on this network/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.change(screen.getByLabelText("current"), { target: { value: "old-one" } });
    fireEvent.change(screen.getByLabelText("new"), { target: { value: "new-one" } });
    fireEvent.change(screen.getByLabelText("new again"), { target: { value: "new-one" } });
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/password",
      { method: "POST", body: { current: "old-one", new: "new-one", confirm: "new-one" } }));
    expect(screen.queryByText(/Telegram|Signal|Planned/)).toBeNull();
  });

  it("asks for the new password twice: a mismatch says so and sends nothing, and an empty second box cannot be sent", async () => {
    mocks.api.mockReset();
    mocks.api.mockImplementation(answer);
    at("/settings/security");
    await screen.findByText("Password");
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.change(screen.getByLabelText("current"), { target: { value: "old-one" } });
    fireEvent.change(screen.getByLabelText("new"), { target: { value: "new-one" } });
    const change = () => screen.getByRole("button", { name: "Change" }) as HTMLButtonElement;
    expect(change().disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("new again"), { target: { value: "new-on" } });
    expect(change().disabled).toBe(false);
    fireEvent.click(change());
    expect((await screen.findByRole("alert")).textContent).toContain("The two new passwords are not the same. Nothing was changed.");
    expect(mocks.api.mock.calls.some(([path]) => path === "/password")).toBe(false);
    fireEvent.change(screen.getByLabelText("new again"), { target: { value: "new-one" } });
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(change());
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/password",
      { method: "POST", body: { current: "old-one", new: "new-one", confirm: "new-one" } }));
  });

  it("the push row saves ntfy.topic and says the test's outcome", async () => {
    mocks.topic = "";
    mocks.api.mockImplementation(answer);
    at("/settings/security");
    expect(await screen.findByText("not set up")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Send a test" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("ntfy topic"), { target: { value: " my-alerts " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/settings",
      { method: "PUT", body: { values: { "ntfy.topic": "my-alerts" } } }));
    expect(await screen.findByText("topic saved")).toBeTruthy();
    const send = screen.getByRole("button", { name: "Send a test" }) as HTMLButtonElement;
    await waitFor(() => expect(send.disabled).toBe(false));
    fireEvent.click(send);
    expect(await screen.findByText("test sent")).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith("/settings/ntfy/test", { method: "POST" });
    mocks.tested = { sent: false, detail: "refused by the sentinel: tool-not-granted" };
    fireEvent.click(send);
    expect(await screen.findByText("not sent: refused by the sentinel: tool-not-granted")).toBeTruthy();
  });

  it("a saved topic can be cleared from the box: Save turns push off, and the test button goes back to needing a topic", async () => {
    mocks.topic = "my-alerts";
    mocks.api.mockReset();
    mocks.api.mockImplementation(answer);
    at("/settings/security");
    const box = await screen.findByLabelText("ntfy topic");
    expect((box as HTMLInputElement).value).toBe("my-alerts");
    const save = () => screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save().disabled).toBe(true);
    fireEvent.change(box, { target: { value: "" } });
    expect(save().disabled).toBe(false);
    fireEvent.click(save());
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/settings",
      { method: "PUT", body: { values: { "ntfy.topic": "" } } }));
    expect(await screen.findByText("push is off")).toBeTruthy();
    await waitFor(() => expect((screen.getByRole("button", { name: "Send a test" }) as HTMLButtonElement).disabled).toBe(true));
  });

  it("an empty box with nothing saved is not a change", async () => {
    mocks.topic = "";
    mocks.api.mockReset();
    mocks.api.mockImplementation(answer);
    at("/settings/security");
    const box = await screen.findByLabelText("ntfy topic");
    fireEvent.change(box, { target: { value: "   " } });
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
