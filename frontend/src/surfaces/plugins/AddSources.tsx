/* The sources of the Marketplace that are typed: a server's line as its README gives it (`line:<text>`, which the console pins to one version, its values
 * dropped, and never puts in the address, since an env value in it may be a secret); a package's URL with the SHA-256 the owner pins, and a GitHub repository's tag, which is a package at the
 * address GitHub serves its archive. Each button hands the Marketplace the source text `POST /plugins/install` reads (`package:<https url>#sha256=<hex>`) and
 * the address that brings the owner back to what was typed (`?source=package&url=&sha256=`, `?source=github&repo=&tag=&sha256=`). Nothing here fetches
 * the package: the console checks the one download against its pin. What is checked here is the shape the console takes, so a typed value it would refuse
 * is said in the field and not found out on the install's page. */
import { useState } from "react";
import type { FormEvent, ReactNode } from "react";

import { Field } from "../../kernel/ui/Field";
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { ADD } from "./again";
import { MAX_URL, PACKAGE_URL, SHA256 } from "./addShapes";

type Send = { start: (source: string, again: string) => void; starting: string | null };

const BAD_URL = "An address is https://<host>/<path>: a lowercase host and a path, with no port, user name, query or fragment.";
const TOO_LONG = `An address is at most ${MAX_URL} characters.`;
const urlProblem = (url: string) => !url ? null : url.length > MAX_URL ? TOO_LONG : PACKAGE_URL.test(url) ? null : BAD_URL;

function Form({ onSubmit, children }: { onSubmit: () => void; children: ReactNode }) {
  const submit = (e: FormEvent) => { e.preventDefault(); onSubmit(); };
  return <form onSubmit={submit} className="card flex max-w-[38.75rem] flex-col gap-4 p-5">{children}</form>;
}

/** `initial` is what the owner had typed when an install did not start, which Try again brings back. */
export function PackageSource({ start, starting, initial }: Send & { initial?: { url: string; sha256: string } }) {
  const [url, setUrl] = useState(initial?.url ?? "");
  const [sha, setSha] = useState(initial?.sha256 ?? "");
  const [address, pin] = [url.trim(), sha.trim()];
  const source = `package:${address}#sha256=${pin.toLowerCase()}`;
  const ready = !!address && urlProblem(address) === null && SHA256.test(pin);
  const again = `${ADD}?${new URLSearchParams({ source: "package", url: address, sha256: pin })}`;
  return (
    <Form onSubmit={() => { if (ready && !starting) start(source, again); }}>
      <Field label="Agent Plugin package URL" mono spellCheck={false} autoComplete="off" placeholder="https://"
        error={urlProblem(address)} value={url} onChange={(e) => setUrl(e.target.value)} />
      <Field label="SHA-256" mono spellCheck={false} autoComplete="off" hint="The install refuses if the download doesn't match."
        error={pin && !SHA256.test(pin) ? "A SHA-256 is 64 hex digits." : null} value={sha} onChange={(e) => setSha(e.target.value)} />
      <div>
        <Button primary type="submit" disabled={!ready} busy={starting === source} title="Type an https address and the 64 digits of its SHA-256">Check package</Button>
      </div>
    </Form>
  );
}

/** What the box takes as a server's line rather than a name: an npx, uvx or docker run command, or a JSON block. */
export const LINE = /^\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:npx|uvx|docker\s+run)\s|^\s*\{/;

/** A server's line, pasted whole. The console pins it (the version its package registry calls latest when the line names none) and says in a sentence why one
 *  cannot run; what reaches the room is shown on the card, where every tool starts at Ask and the room reaches nothing. */
export function LineSource({ start, starting, initial }: Send & { initial?: string }) {
  const [text, setText] = useState(initial ?? "");
  const source = `line:${text.trim()}`;
  return (
    <Form onSubmit={() => { if (text.trim() && !starting) start(source, `${ADD}?source=line`); }}>
      <Field as="textarea" rows={4} label="The server's line" mono spellCheck={false} autoComplete="off" placeholder="npx -y @scope/server"
        hint={LINE_HINT} value={text} onChange={(e) => setText(e.target.value)} />
      <div>
        <Button primary type="submit" disabled={!text.trim()} busy={starting === source} title="Paste the line a server's README gives">Check server</Button>
      </div>
    </Form>
  );
}
const LINE_HINT = "npx, uvx or docker run, or an mcpServers block. It is pinned to one version, and each env value is dropped: you give it on the card.";

/** A GitHub repository as the owner may type it: `owner/name`, `github.com/owner/name` or its https address, with `.git` and a trailing slash allowed. */
export const REPOSITORY = /^(?:(?:https:\/\/)?github\.com\/)?([A-Za-z0-9][A-Za-z0-9-]{0,38})\/([A-Za-z0-9._-]{1,100}?)(?:\.git)?\/?$/;
/** A release tag in the address: parts of the characters a path segment may hold, joined by `/`, none of them a dot segment. */
const TAG = /^[A-Za-z0-9._+@-]+(?:\/[A-Za-z0-9._+@-]+)*$/;
const BAD_REPOSITORY = "A repository is owner/name, or its github.com address.";
const BAD_TAG = "A tag is letters, digits and . _ - + @ only, with / between its parts.";
const UNCHECKED = "Unchecked code installs at the high tier: every tool starts at Ask and folders are read-only.";

/** The address GitHub serves a tag's archive at, which answers directly: a release asset is behind a redirect that a package fetch will not follow. */
const archiveOf = (repository: RegExpExecArray, tag: string) => `https://codeload.github.com/${repository[1]}/${repository[2]}/tar.gz/refs/tags/${tag}`;

/** A repository's tag, as the Package route takes it: the tag's archive at codeload.github.com and the SHA-256 the owner pins. It is the files at that tag, not a
 *  release asset, and the console reads at most 256 kB of it. Nothing is built from source. */
export function GithubSource({ start, starting, initial }: Send & { initial?: { repo: string; tag: string; sha256: string } }) {
  const [repo, setRepo] = useState(initial?.repo ?? "");
  const [tag, setTag] = useState(initial?.tag ?? "");
  const [sha, setSha] = useState(initial?.sha256 ?? "");
  const [named, label, pin] = [repo.trim(), tag.trim(), sha.trim()];
  const found = REPOSITORY.exec(named);
  const tagOk = TAG.test(label) && !label.split("/").some((part) => part === "." || part === "..");
  const address = found && tagOk ? archiveOf(found, label) : "";
  const tooLong = address.length > MAX_URL;
  const source = `package:${address}#sha256=${pin.toLowerCase()}`;
  const ready = !!address && !tooLong && SHA256.test(pin);
  const again = `${ADD}?${new URLSearchParams({ source: "github", repo: named, tag: label, sha256: pin })}`;
  return (
    <Form onSubmit={() => { if (ready && !starting) start(source, again); }}>
      <div role="note" className="flex items-start gap-3 rounded-m border border-line-hi bg-surface-2 px-4 py-3 text-ui text-fg">
        <Icon name="alert" size={16} className="mt-0.5 shrink-0 text-fg" /><p className="m-0 min-w-0">{UNCHECKED}</p>
      </div>
      <Field label="GitHub repository" mono spellCheck={false} autoComplete="off" placeholder="owner/name"
        error={named && !found ? BAD_REPOSITORY : null} value={repo} onChange={(e) => setRepo(e.target.value)} />
      <Field label="Release tag" mono spellCheck={false} autoComplete="off" placeholder="v1.0.0"
        hint="GitHub serves the tag's archive: the files at that tag, not a release asset, and at most 256 kB."
        error={label && !tagOk ? BAD_TAG : tooLong ? TOO_LONG : null} value={tag} onChange={(e) => setTag(e.target.value)} />
      <Field label="SHA-256" mono spellCheck={false} autoComplete="off" hint="The install refuses if the download doesn't match."
        error={pin && !SHA256.test(pin) ? "A SHA-256 is 64 hex digits." : null} value={sha} onChange={(e) => setSha(e.target.value)} />
      <div>
        <Button primary type="submit" disabled={!ready} busy={starting === source} title="Type the repository, a tag and the 64 digits of the archive's SHA-256">Check repository</Button>
      </div>
    </Form>
  );
}
