package broker

import "strings"

// capped keeps the first limit bytes written to it and counts the rest.
//
// IT NEVER REPORTS AN ERROR AND NEVER REPORTS A SHORT WRITE, and that is the whole design.
// The obvious way to bound a child's output is to stop reading its pipe, and stopping does
// not stop the child: it blocks on its next write, forever, and a command that printed three
// megabytes comes back as a timeout with no output at all rather than as an answer with a
// note that it was cut. Reporting an error to the copier that feeds this has the same
// effect, because the copier stops.
//
// So everything written is accepted, most of it into nothing.
type capped struct {
	limit   int
	kept    strings.Builder
	dropped int
}

func (c *capped) Write(p []byte) (int, error) {
	if room := c.limit - c.kept.Len(); room > 0 {
		if len(p) <= room {
			c.kept.Write(p)
		} else {
			c.kept.Write(p[:room])
			c.dropped += len(p) - room
		}
	} else {
		c.dropped += len(p)
	}
	return len(p), nil
}

func (c *capped) text() string { return c.kept.String() }
