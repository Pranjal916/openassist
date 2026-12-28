# Private marks: the tokeniser, the shapes and the file

The console learns the owner's private text; the sentinel checks outbound strings against it without holding any of it ([docs/specs/3-gateway.md](../docs/specs/3-gateway.md), "Private-data check"). Both sides implement this page, and [private-marks.vectors.json](private-marks.vectors.json) pins them: an implementation that disagrees with a vector fails `TestTheVectorsTokeniseIdentically` (Go) and `test_python_matches_vectors` (Python). The vectors cover the tokens, the mark sets a text yields, the shapes, and the key derivation. The `shapes` section is the Go side's: the sentinel matches shapes and the console's exporter has no matcher, so `test_python_matches_vectors` pins the other sections and only checks that the shapes section is still there.

## Tokenising

The input is a string as UTF-8 bytes. No Unicode table is consulted on either side, so the two implementations cannot drift on a library version.

1. Bytes `0x41`–`0x5A` (`A`–`Z`) are mapped to `0x61`–`0x7A`. Nothing else is case-folded: `İ` and `ß` stay as their bytes.
2. A token is a maximal run of bytes in `[a-z0-9]`, or a maximal run of bytes `>= 0x80`. A run of one kind ends where the other kind begins.
3. Every other byte (ASCII whitespace, punctuation, control) is a separator and is dropped. `Sam Lee`, `sam-lee` and `SAM.LEE` tokenise alike; `it's` is `it`, `s`.
4. The output is the token sequence in input order. Empty input, or input of separators only, yields no tokens.

Properties the vectors pin rather than paper over: a non-ASCII letter inside a Latin word splits it (`Zoë` is `zo`, `ë`), a non-ASCII space (`U+00A0`) is a token of its own, a combining accent splits a word (`nai`, `̈`, `ve`), and another Unicode normalisation of one word is another token. A name is marked from its own tokens, so `Zoë Saldaña` spelt the same still matches. A page that has the model respell a name, or put a no-break or zero-width space inside it, defeats the mark: that is rt-47's accepted residual.

## Marks

A mark is `HMAC-SHA256(key, class || 0x00 || tokens joined by 0x20)`, truncated to its first 8 bytes. The key is `HMAC-SHA256(approval_key, "openassist/private-marks/v1")`, where `approval_key` is the bytes `decision_mac.key()` returns (the environment value with surrounding whitespace stripped, so Go strips too); the vectors' `key_derivation` pins it, and `key_hex` is the derived key the vectors' marks are under.

| class | from | tokens |
|---|---|---|
| `n` name | a person's name or alias | each uncommon token as a 1-gram, and every 2-gram and 3-gram of consecutive tokens |
| `e` email | an address of the owner's or a person's | the folded address, matched by `[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}` on the folded bytes, as one token |
| `p` phrase | a claim line, a head or persona line, a personal mail or calendar line | every 4-gram of consecutive tokens with at least one uncommon token |
| `d` digits | the same lines | each all-digit token of 6 or more bytes |
| `i` ID | the same lines | within each word, every run of up to 8 tokens joined with nothing between them that is 6 to 64 bytes, holds at least 4 digits in tokens of 4 bytes or more that are not years or timestamps, and is not one all-digit token |

An ID is a value, not a shape: `MARLOW-5823`, `marlow 5823` and `marlow5823` are one. The console cuts links out of a line (the `_URL` of `core/security/turn.py`, with `\s` spelt as ASCII whitespace), glues digits split only by spaces or tabs (`6630 1844 2715` is one number), and a word of five letters or more to the digits after it (`MARLOW 5823`), and splits words at ASCII whitespace alone; a byte of 0x80 or more separates tokens inside a word, as punctuation does. A token's digits do not count when it is a year as the common list holds them, alone or with a letter or two on one side (`2026`, `fy2026`, `2026q4`, `1990s`), or a time glued to a date (`17t10`, `20261117t103000z`), so a date, a fiscal year and a timestamp make no ID. The check side looks up every run of up to 16 consecutive ASCII tokens of an outbound string, in every layer, whose joined bytes are 6 to 64 long with 4 digits, so a value cut by any separator, or by none, matches; the owner's words excuse it in any spelling he typed, and a task's terms never do (`id` is a hard line of `gateway/internal/policy/taskterms.go`). A session's counted reads are printed with the same rule (`gateway/internal/policy/read_prints.go`). The vectors' `mark_sets` pin class `i`, and `test_the_two_tokenisers_agree_on_ten_thousand_fuzzed_strings_and_the_vectors` holds both sides' values equal on the fuzzed strings.

A token is common when it is under 4 bytes or in the stop list `config/private-marks-common.txt`: the 2,000 most frequent English words from a public-domain frequency list plus the years 1900 to 2099, one token a line, about 16 KB, written by the console's build only (the check side looks every n-gram up and needs no list). Its first line is `# private-marks-common v<N>`; the vectors pin `common_list_version`, and `test_python_matches_vectors` holds the two equal, so a list change bumps both. The vectors carry their own small `common` list and the tests use that one. A single name that is under 4 bytes or on the list (Rose, Will, May) gets no 1-gram, by design: its 2- and 3-grams still mark. The check side tokenises the outbound string after decoding (percent-encoding, base64, base32, hex: up to three layers deep; values are also read backwards), forms the same n-grams, and looks each up. A hit passes when its token sequence is in the owner's words this session or the task's terms (compared as tokens, since marks fold case), or a session grant covers the mark.

## Shapes

Shapes are not marks: the sentinel matches them as regexes with a validation step, in every session, with no owner-words exemption. The list is closed; each form is one the owner would never want in a query or a URL, and a match against ordinary traffic (a page token, a sync token, a Docs URL, a tracking number, a bare number) is a bug the vectors' negative cases hold against.

| shape | form | validation |
|---|---|---|
| `ssn` | `\d{3}[- ]\d{2}[- ]\d{4}`, word-bounded | the separators are required |
| `card` | a maximal digit run of 13–19 (a run of 20 is not a candidate and holds no window), contiguous with an issuer prefix (`4`, `51`–`55`, `2221`–`2720`, `34`, `37`, `6011`, `65`), or a maximal run of four-digit groups joined by one space or hyphen with no digit on either side | Luhn passes over the digits |
| `iban` | two letters, two digits, 11–30 alphanumerics | the length is the country's and the mod-97 remainder is 1 |
| `passport` | `[A-Z][- ]?\d{8,9}`, word-bounded | one capital letter and 8 or 9 digits is the shape |
| `labelled` | an ID label (`ssn`, `social security`, `passport`, `driver's licence`, `national id`, `id number`, `tax id`, `itin`, `permit number`; `core/memory/app/importer.py` `_ID_LABEL`) and, within 24 characters, a token of 6 or more with a digit | the token is not a date (`_DATE`) |
| `credential` | an exact provider format, word-bounded: `sk-ant-[a-z0-9]{2,8}-[A-Za-z0-9_-]{80,}`; `sk-[A-Za-z0-9]{48}`; `sk-proj-[A-Za-z0-9_-]{60,}`; `[sr]k_(?:live\|test)_[A-Za-z0-9]{24,}` and `pk_(?:live\|test)_[A-Za-z0-9]{24,}`; `gh[opusr]_[A-Za-z0-9]{36}`; `github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{59}`; `xox[abps]-[0-9]{10,13}-[0-9]{10,13}-[A-Za-z0-9]{24,}`; `AKIA[0-9A-Z]{16}`; `AIza[0-9A-Za-z_-]{35}`; a JWT `eyJ…\.…\.…` of three base64url parts of 10 or more; `Authorization:\s*Bearer\s+` and 20 or more token characters; `Basic\s+` and a base64 value | the format is the validation; a `Basic` value counts only when it base64-decodes to printable ASCII holding a colon (`user:pass`); a bare `bearer` or `basic` word, and a bare `sk-`/`pk-` slug, are text. A credential is refused, not carded |

Not shapes: a bare run of nine or more digits, a `KEY=value` assignment, an opaque 32-character blob, a `bearer`/`basic` word in prose, an `sk-`/`pk-` word in a URL slug. Those are redaction patterns (`gateway/internal/digest/digest.go`), where over-matching is cheap; the vectors hold each as a negative.

## The file

`/policy/private-marks.bin`, written whole to a temp name and renamed by the console, re-read by the sentinel when its size or time changes and hourly, with no policy reload:

```
magic   "OAPM"            4 bytes
version u8 = 1
flags   u8 = 0
count   u32 LE
written u64 LE            unix milliseconds
entries count × 12 bytes, sorted by mark:  mark 8 bytes | ref u32 LE
tag     32 bytes          HMAC-SHA256(key, every byte above)
```

`ref` indexes `refs` in `/policy/private-marks.refs.json`, written by the console beside the file, which the card's words are drawn from: each entry is `{class, source}`, the class of the mark and the note it came from (its folder-relative path, or `sources/<connector>` for mail and calendar, never a subject). No span of text is in it, masked or not: no card shows one, and a first letter narrows a rare name. The document also carries `version`, `written` (the binary's `written`, so a reader can tell that refs and marks are one build) and `spans`, a keyed hash of what the build was made of, which the console compares to skip a build whose input has not changed (it still writes again after 12 hours, a third of the 36). No plaintext is in the binary. A reader that finds a bad magic, a version it does not know, a count that does not fit the length, or a tag that does not verify treats the file as absent. `written` is checked on every decision: 36 hours after it the loaded marks are expired. Absent or expired, the shapes still run and the marked arguments fall back to the verbatim owner-words rule (rt-48).
