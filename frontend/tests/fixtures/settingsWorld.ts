/* What every read of the Settings page answers when a test has said nothing about it: the empty, valid
 * shape of each. The page is one long page, so every section reads on mount, and a mock that answers `{}`
 * to a read it did not expect would crash a section the test was not about. */
export function quiet(path: string): unknown {
  switch (path.split("?")[0]) {
    case "/settings": return { settings: [] };
    case "/approvals/grants": return { grants: [] };
    case "/plugins": return [];
    case "/plugins/checked": return [];
    case "/spaces/presets": return [];
    case "/backup": return { folder: { ready: false, says: "No backup folder is set up." }, holds: [], left_out: [], files: [] };
    case "/backup/restore": return { staged: null };
    case "/tokens": return [];
    case "/connect/status": return { items: [], hostd_reachable: true };
    case "/channels": return { platforms: ["discord"], channels: [], drops: {} };
    case "/account": return { username: "robin" };
    case "/agents": return { count: 0, principals: [], tiers: {}, door: { routes: [], decisions_today: null, chain: null } };
    case "/runs": return { items: [], states: {} };
    default: return {};
  }
}
