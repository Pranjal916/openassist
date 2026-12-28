/* A plugin by the name its page gives it. A list, a card and a step name a plugin by the slug the server carries
 * (`google-workspace`); the owner knows it by its title ("Google Workspace"). Every surface that draws a plugin's name
 * asks here, so the slug never shows where the plugins read has the title. A slug with no row (the list not read yet,
 * or a plugin since removed) is drawn as it is. */
export type Named = { name: string; title?: string | null };

export const pluginName = (slug: string, plugins: readonly Named[]): string =>
  plugins.find((p) => p.name === slug)?.title || slug;

/** A plugin by its page's title, or its slug titled ("Filesystem", "Google Workspace") where the list has no row: what a card's sentence names. */
export const pluginTitle = (slug: string, plugins: readonly Named[]): string =>
  plugins.find((p) => p.name === slug)?.title || titleOf(slug);

/** The plugin a tool belongs to: `mcp__<plugin>__<tool>`, or null for a built-in tool. */
export function pluginOf(tool: string | undefined): string | null {
  const [head, ...rest] = (tool || "").replace(/^mcp__/, "").split("__");
  return tool?.startsWith("mcp__") && head && rest.length ? head : null;
}

/** A tool by the name its plugin's page gives it. The wire name is `mcp__<plugin>__<tool>`, and where the plugin is named beside it the
 *  prefix is noise: `draft_gmail_message`, not `mcp__google-workspace__draft_gmail_message`. Only the prefix of the plugin the row names
 *  is taken off, so a built-in tool (`web_fetch`), a row with no plugin, a name with nothing after the prefix and a remainder that itself starts with `mcp__` (a
 *  server's tool called `mcp__github__create_issue`, which must not pass as another plugin's whole name) are drawn as they are. */
export const shortTool = (tool: string, plugin?: string | null): string => {
  const prefix = plugin ? `mcp__${plugin}__` : null;
  const rest = prefix && tool.startsWith(prefix) ? tool.slice(prefix.length) : "";
  return rest && !rest.startsWith("mcp__") ? rest : tool;
};

/** A name spelt as its maker spells it, where capitalising its first letter is wrong (the server's `core/types.py::_PLUGIN_BRANDS`). */
const BRANDS: Record<string, string> = { github: "GitHub", gitlab: "GitLab", openai: "OpenAI", mcp: "MCP", sqlite: "SQLite", postgresql: "PostgreSQL", youtube: "YouTube" };

/** A plugin slug as its title reads where the plugins list has no row for it: `github` is "GitHub", `google-workspace` is "Google Workspace". */
export const titleOf = (name: string): string => name.split("-").map((w) => BRANDS[w.toLowerCase()] ?? w.charAt(0).toUpperCase() + w.slice(1)).join(" ");
