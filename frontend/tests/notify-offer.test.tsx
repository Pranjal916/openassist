/* The one-time offer to be told when a background task finishes while the owner is away — asked from a click and never on render — and the header of a task's
 * report row, read back off the text the server wrote (`core/subagents/delivery.report_text`), which is what the notice names. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { NotifyOffer } from "../src/surfaces/chat/NotifyOffer";
import { reportParts } from "../src/surfaces/chat/subagentwords";

let permission: NotificationPermission = "default";
const asked = vi.fn(async () => { permission = "granted"; return permission; });

beforeEach(() => {
  permission = "default";
  asked.mockClear();
  // A class, so `permission` is read when asked: `Object.assign` would copy the getter's value.
  vi.stubGlobal("Notification", class {
    static get permission() { return permission; }
    static requestPermission = asked;
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the report's header", () => {
  it("is read back off the first line, and the status is what follows the last dot", () => {
    expect(reportParts("Background · bikes · and docks · ok\n\nThe body.")).toEqual({ title: "bikes · and docks", status: "ok" });
    // The one-line "lost" row has no header.
    expect(reportParts("Background task 'bikes' was lost when the assistant restarted.")).toEqual({ title: null, status: null });
    expect(reportParts("Background · bikes")).toEqual({ title: "bikes", status: null });
  });
});

describe("the notification offer", () => {
  it("asks the browser only when pressed, and is gone once it has an answer", async () => {
    render(<NotifyOffer />);
    expect(asked).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("report-notify"));
    expect(asked).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByTestId("report-notify")).toBeNull());
  });

  it("is taken away by an answer given anywhere else, never kept from when it was drawn", async () => {
    // Two offers on screen (two threads, or a thread and its reopened copy): answering one must take both away.
    render(<><NotifyOffer /><NotifyOffer /></>);
    expect(screen.getAllByTestId("report-notify")).toHaveLength(2);
    fireEvent.click(screen.getAllByTestId("report-notify")[0]);
    await waitFor(() => expect(screen.queryAllByTestId("report-notify")).toHaveLength(0));
  });

  it("reads the browser again when it is drawn again", () => {
    const { rerender } = render(<NotifyOffer />);
    expect(screen.getByTestId("report-notify")).toBeTruthy();
    permission = "denied";           // said in the browser's own site settings, say
    rerender(<NotifyOffer />);
    expect(screen.queryByTestId("report-notify")).toBeNull();
  });

  it("is not offered once the owner has already answered", () => {
    permission = "denied";
    render(<NotifyOffer />);
    expect(screen.queryByTestId("report-notify")).toBeNull();
  });
});
