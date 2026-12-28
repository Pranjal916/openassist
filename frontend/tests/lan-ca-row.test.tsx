/* A LAN row that names the CA that issued its host's certificate (`tls.ca`) shows that CA's fingerprint, worked out from the PEM the card carries: the sha256 of its DER, as `openssl x509 -fingerprint -sha256` gives it.
 * The certificate is the example lab file's own (a throwaway CA made for the example, kept as a fixture), not a real one. */
import { createHash } from "node:crypto";

import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { LanEntry } from "../src/contract/wire";
import { LanRows, fingerprint } from "../src/surfaces/plugins/Lan";
import { EXAMPLE_CA } from "./fixtures/lanCa";

const ca = EXAMPLE_CA;
const der = Buffer.from(ca.replace(/-----[A-Z ]+-----|\s+/g, ""), "base64");
const expected = fingerprint(createHash("sha256").update(der).digest("hex"));
const row: LanEntry = { host: "finance.home.arpa", address: "10.123.0.14", port: 443, scheme: "https", tls: { ca } };

describe("a LAN row that names a CA", () => {
  it("says the host's certificate must be issued by the CA with this fingerprint, and shows it", async () => {
    render(<LanRows entries={[row]} />);
    await waitFor(() => expect(screen.getByText((text) => text.includes(`must be issued by the CA with this fingerprint: ${expected}`))).toBeTruthy());
  });

  it("still says a leaf pin as it did", () => {
    render(<LanRows entries={[{ ...row, tls: { pin: "sha256:" + "ab".repeat(32) } }]} />);
    expect(screen.getByText(/must have this fingerprint/)).toBeTruthy();
  });
});
