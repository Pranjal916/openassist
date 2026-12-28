/* A wait that resolves has also let the effects of the commit it saw run (`tests/setup.ts`). React 19 runs a commit's passive effects in a task of its own and
 * testing-library hands back after one 0 ms timer, so without the wrapper a page drawn by a promise was read, or pressed, before its effects had registered
 * a listener or settled a state. The commits here are made outside `act`, as a mocked `api` promise makes them. */
import { screen, waitFor } from "@testing-library/react";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";

const flag = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
const RUNS = 300;

function Drawn({ id, ran }: { id: number; ran: Set<number> }) {
  const [late, setLate] = useState(false);
  useEffect(() => { ran.add(id); setLate(true); }, [id, ran]);
  return <p data-testid="drawn">{`drawn ${id}${late ? " and ready" : ""}`}</p>;
}

const roots: { unmount: () => void }[] = [];
afterEach(() => { roots.splice(0).forEach((root) => root.unmount()); document.body.innerHTML = ""; });

/** A page that appears the way one does after a read: committed outside `act` (`render` of testing-library wraps one), so React schedules its effects as it does in a browser. */
function appear(id: number, ran: Set<number>): void {
  const act = flag.IS_REACT_ACT_ENVIRONMENT;
  flag.IS_REACT_ACT_ENVIRONMENT = false;
  try {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    roots.push(root);
    root.render(<Drawn id={id} ran={ran} />);
  } finally { flag.IS_REACT_ACT_ENVIRONMENT = act; }
}

describe("a wait that resolves", () => {
  it("has let the effects of what it saw run: waitFor", async () => {
    const ran = new Set<number>();
    const lagged: number[] = [];
    for (let id = 0; id < RUNS; id += 1) {
      appear(id, ran);
      await waitFor(() => expect(screen.getByTestId("drawn").textContent).toContain(`drawn ${id}`));
      if (!ran.has(id)) lagged.push(id);
      expect(screen.getByTestId("drawn").textContent, "the state an effect set is drawn too").toBe(`drawn ${id} and ready`);
      roots.splice(0).forEach((root) => root.unmount());
      document.body.innerHTML = "";
    }
    expect(lagged, "commits whose effects had not run when waitFor handed back").toEqual([]);
  });

  it("has let the effects of what it saw run: findBy", async () => {
    const ran = new Set<number>();
    const lagged: number[] = [];
    for (let id = 1000; id < 1000 + RUNS; id += 1) {
      appear(id, ran);
      await screen.findByText(new RegExp(`^drawn ${id}`));
      if (!ran.has(id)) lagged.push(id);
      roots.splice(0).forEach((root) => root.unmount());
      document.body.innerHTML = "";
    }
    expect(lagged, "commits whose effects had not run when findBy handed back").toEqual([]);
  });
});
