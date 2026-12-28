// Package mcpname is the one home of the alphabet a plugin's name is admitted under. The sentinel's room start and its plugin
// store each hold a name to it; neither may import the other's package for it, so it is a leaf of its own.
package mcpname

import "regexp"

// RE is one plain path component, [a-z0-9][a-z0-9-]{0,63}. It keeps "<name>-<tree hash>" unambiguous (the tree
// hash is 64 hex digits after the last hyphen).
var RE = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,63}$`)
