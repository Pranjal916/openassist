/* `/settings/health`: every row the server computed, its state in words and its one fix; an unknown row never reads as ok (Hermes parity G4). */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import Settings from "../src/surfaces/settings/Settings";
import { quiet } from "./fixtures/settingsWorld";

const ROWS = [
  { id: "service:vault", name: "Vault", state: "fail", sentence: "is not answering", fix: "docker compose up -d --wait vault" },
  { id: "embedder", name: "Memory search", state: "unknown", sentence: "not known until its models are listed" },
  { id: "scheduler", name: "Scheduler", state: "ok", sentence: "the scheduler checked in 3s ago" },
];

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/health/checks" ? { rows: ROWS } : quiet(path)));
});

it("lists each row with its state in words and its fix, and checks again on demand", async () => {
  render(<MemoryRouter initialEntries={["/settings/health"]}><Settings /></MemoryRouter>);
  const vault = await screen.findByTestId("health-service:vault");
  expect(within(vault).getByText("Not working")).toBeTruthy();
  expect(within(vault).getByText("Fix: docker compose up -d --wait vault")).toBeTruthy();
  expect(within(screen.getByTestId("health-embedder")).getByText("Not known")).toBeTruthy();
  expect(within(screen.getByTestId("health-scheduler")).queryByText(/^Fix:/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  expect(mocks.api.mock.calls.filter(([p]) => p === "/health/checks").length).toBe(2);
});
