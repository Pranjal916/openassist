package effects

import "testing"

func TestSplitWireNameReadsWireNameBackwards(t *testing.T) {
	for _, tc := range []struct{ server, tool string }{
		{"time", "get_current_time"}, {"my-server", "a__b"}, {"x", ""},
	} {
		server, tool, ok := SplitWireName(WireName(tc.server, tc.tool))
		if !ok || server != tc.server || tool != tc.tool {
			t.Errorf("SplitWireName(WireName(%q, %q)) = %q, %q, %v", tc.server, tc.tool, server, tool, ok)
		}
	}
	for name, want := range map[string][2]string{"mcp__time": {"time", ""}, "mcp__": {"", ""}} {
		if server, tool, ok := SplitWireName(name); !ok || server != want[0] || tool != want[1] {
			t.Errorf("SplitWireName(%q) = %q, %q, %v", name, server, tool, ok)
		}
	}
	for _, name := range []string{"web_fetch", "", "mcp_time__x", "xmcp__time__x"} {
		if _, _, ok := SplitWireName(name); ok {
			t.Errorf("%q is no MCP tool's name", name)
		}
	}
}
