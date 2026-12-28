/* A message of the owner's that nothing vouches for: one quiet line under the bubble. The console stores a receipt beside every message it wrote of the owner's words, and the sentinel checks
 * it (`core/security/provenance.py`); a user row with none that fits is read as text from outside, as data, and nothing it asks for is sent out without asking the owner.
 * Only a row that fails draws this. A normal row draws nothing, and so does every row where no check is possible, because a mark that cries wolf is one nobody reads.
 */
export const NOT_VERIFIED = "Not verified as yours. The assistant treats it like text from the web: it reads it, and asks you before acting on it.";

export function UnverifiedLine() {
  return (
    <p role="status" data-testid="unverified" className="m-0 mt-1 text-meta text-fg-dimmer">{NOT_VERIFIED}</p>
  );
}
