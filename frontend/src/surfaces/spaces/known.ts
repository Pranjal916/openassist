/* What a space's page needs to know of the plugins its blocks read: the name each is called by (the checked list's title, else the installed plugin's) and whether it is installed, from
 * `GET /plugins/checked` and `GET /plugins`, each read once for the page. A plugin that is on neither list is called by its name and counted as not installed. `start` is one tap to
 * begin a checked plugin's install, which opens its install card and installs nothing by itself. */
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { errorText } from "../../kernel/ui/feedback";
import { installedOf, setupSentence } from "../../kernel/lib/spaces";
import type { Checked, Plugin } from "../plugins/types";

/** A plugin's name as a person says it, when no list gives its title: the words of the id in capitals, without the `mcp` the community gives most of them ("mcp-grafana" is "Grafana"). */
export function plainName(name: string): string {
  const words = name.split(/[-_.]+/).filter(Boolean);
  const rest = words.filter((w) => w.toLowerCase() !== "mcp");
  return (rest.length ? rest : words).map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ") || name;
}

export type Known = {
  title: string; installed: boolean; checked: boolean;
  /** Why it cannot be added yet, in the checked list's own sentence ("Needs setup: add your address for apps to your lab file."), or null. */
  setup: string | null;
};

export type Plugins = {
  /** How the page knows a plugin. Never throws: a name it has not heard of is itself, not installed. */
  of: (name: string) => Known;
  /** The checked list, for the sheet that adds a plugin; none until it is read. */
  checked: Checked[] | null;
  /** How many of `sources` are installed, by the one rule (`installedOf`: Today's line for a space says the same); undefined until the installed list is read. */
  countOf: (sources: readonly string[]) => number | undefined;
  /** Which of `sources` are installed. */
  installedSources: (sources: readonly string[]) => string[];
  /** Both lists have answered (a failure of either answers too: `of` then says not installed only for what it cannot see). */
  ready: boolean;
  start: (name: string) => void;
  starting: string | null;
  said: string | null;
};

export function useKnownPlugins(): Plugins {
  const checked = useResource<Checked[]>(() => api<Checked[]>("/plugins/checked"), []);
  const installed = useResource<Plugin[]>(() => api<Plugin[]>("/plugins"), []);
  const navigate = useNavigate();
  const [starting, setStarting] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const of = (name: string): Known => {
    /* The two lists are the routes' own, and a page that is handed something else draws nothing wrong: it knows only the name. */
    const listed = Array.isArray(checked.data) ? checked.data.find((e) => e.name === name) : undefined;
    const held = Array.isArray(installed.data) ? installed.data.find((p) => p.name === name && p.state !== "installing") : undefined;
    return { title: listed?.title ?? held?.title ?? plainName(name), installed: !!held || listed?.installed === true, checked: !!listed, setup: held ? null : setupSentence(listed?.blurb) };
  };
  const held = Array.isArray(installed.data) ? installed.data : null;
  const installedSources = (sources: readonly string[]): string[] => (held ? sources.filter((source) => installedOf([source], held).length > 0) : []);
  const countOf = (sources: readonly string[]): number | undefined => (held ? installedOf(sources, held).length : undefined);
  const start = (name: string) => {
    setStarting(name);
    setSaid(null);
    api<{ job: string }>("/plugins/install", { method: "POST", body: { source: `checked:${name}` } })
      .then(({ job }) => navigate(`/plugins/install/${encodeURIComponent(job)}`))
      .catch((error: unknown) => { setSaid(`Not started: ${errorText(error)}`); setStarting(null); });
  };
  return { of, countOf, installedSources, checked: Array.isArray(checked.data) ? checked.data : null, ready: !!(checked.data || checked.error) && !!(installed.data || installed.error), start, starting, said };
}
