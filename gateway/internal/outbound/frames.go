package outbound

import (
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
)

// A SOURCE DOWNLOAD TRAVELS AS FRAMES, NEVER AS ONE JSON BODY. A repo tarball is a hundred
// megabytes, and base64 inside a JSON reply held it whole
// in the edge, again in the sentinel and twice in the agent, each under a few hundred megabytes
// of memory. So the edge's reply to a `fetch_source` GET, and the sentinel's to the agent, is
// `SourceContentType`: a head frame (JSON: what a reply would say before its body), data frames
// of at most `FrameDataMax` bytes, as they arrive, and a tail frame (JSON: `SourceTail`). Each
// frame is one kind byte, a four-byte big-endian length and the payload. Every reader bounds the
// payload it accepts, and the whole body is bounded by the edge's `edge.source_bytes_max`, which
// both ends read from the same policy file. The agent's half is `core/security/gateway_execute.py`.

// SourceContentType names a reply sent as frames.
const SourceContentType = "application/x-openassist-source"

// The frame kinds.
const (
	FrameHead byte = 'H'
	FrameData byte = 'D'
	FrameTail byte = 'T'
)

// FrameDataMax is the most bytes one data frame carries; FrameMetaMax the most a head or tail does.
const (
	FrameDataMax = 1 << 20
	FrameMetaMax = 64 << 10
)

// SourceTail closes a framed reply: how the download ended. Total is the body's whole length
// (the host's Content-Length, else what was read, a floor when the read stopped past the
// drain allowance) and Cap the most this machine keeps, so a refusal can say both numbers.
type SourceTail struct {
	Dropped  int    `json:"dropped,omitempty"`
	TimedOut bool   `json:"timed_out,omitempty"`
	Total    int64  `json:"total,omitempty"`
	Cap      int    `json:"cap,omitempty"`
	Error    string `json:"error,omitempty"`
}

// WriteFrame writes one frame.
func WriteFrame(w io.Writer, kind byte, payload []byte) error {
	var head [5]byte
	head[0] = kind
	binary.BigEndian.PutUint32(head[1:], uint32(len(payload)))
	if _, err := w.Write(head[:]); err != nil {
		return err
	}
	_, err := w.Write(payload)
	return err
}

// WriteJSONFrame writes v as one head or tail frame.
func WriteJSONFrame(w io.Writer, kind byte, v any) error {
	raw, err := json.Marshal(v)
	if err != nil {
		return err
	}
	return WriteFrame(w, kind, raw)
}

// ReadFrame reads one frame into buf (grown as needed), refusing a payload over its kind's bound.
func ReadFrame(r io.Reader, buf []byte) (byte, []byte, error) {
	var head [5]byte
	if _, err := io.ReadFull(r, head[:]); err != nil {
		return 0, nil, err
	}
	n, most := int(binary.BigEndian.Uint32(head[1:])), FrameMetaMax
	switch head[0] {
	case FrameData:
		most = FrameDataMax
	case FrameHead, FrameTail:
	default:
		return 0, nil, fmt.Errorf("a framed reply carried a frame of unknown kind %q", head[0])
	}
	if n > most {
		return 0, nil, fmt.Errorf("a framed reply carried a %c frame of %d bytes, over its bound of %d", head[0], n, most)
	}
	if cap(buf) < n {
		buf = make([]byte, n)
	}
	buf = buf[:n]
	_, err := io.ReadFull(r, buf)
	return head[0], buf, err
}

// DataFrames is the writer a sink returns: each write goes out as data frames, flushed, so the
// reader on the other side has it as it arrives.
type DataFrames struct {
	w     io.Writer
	flush func()
}

// NewDataFrames writes data frames to w, flushing it after each write when it can.
func NewDataFrames(w io.Writer) *DataFrames {
	d := &DataFrames{w: w, flush: func() {}}
	if f, ok := w.(http.Flusher); ok {
		d.flush = f.Flush
	}
	return d
}

func (d *DataFrames) Write(p []byte) (int, error) {
	done := 0
	for len(p) > 0 {
		n := min(len(p), FrameDataMax)
		if err := WriteFrame(d.w, FrameData, p[:n]); err != nil {
			return done, err
		}
		done, p = done+n, p[n:]
	}
	d.flush()
	return done, nil
}

// errNoHead is a framed reply whose first frame was not its head.
var errNoHead = errors.New("a framed reply did not open with its head")
