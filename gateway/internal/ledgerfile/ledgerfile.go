// Package ledgerfile is the disk handling the gateway's append-only records share: finding what a
// failed or interrupted append left at the end of a file, and replacing a file so the new one is
// on disk before the old one is gone. Each record keeps its own format and its own policy for
// what a fragment means; this package only finds it and makes the swap durable.
//
// ONE WRITER PER FILE. Callers serialise every append, trim and replacement on a file, and only one
// process per directory writes it. TrimFragment measures the end of the file and then truncates to
// that size, so a second writer's append in flight between the two would be cut off, row and all,
// after its writer was told it was synced. In the gateway the lock a caller already holds is the rule
// (the execution ledger's `mu` and executor flock, `taintMu`, `handlesMu`, `holdsMu`, `spentMu`, the
// audit writer goroutine), and one gateway runs per audit directory.
package ledgerfile

import (
	"bytes"
	"fmt"
	"os"
	"path/filepath"
)

// maxFragment bounds how far back the last newline is looked for. A fragment is part of one row;
// a file with no newline in this much of its tail is not a ledger an append can be made to.
const maxFragment = 1 << 20

// Observe is told, in order, each fsync and rename this package makes. A test seam, never set in
// production: a power cut cannot be staged, so the order of the steps is what a test can pin.
var Observe func(event, path string)

func observe(event, path string) {
	if Observe != nil {
		Observe(event, path)
	}
}

// Fragment returns the bytes after f's last newline: what an append cut short by a full disk or a
// power cut leaves, since every whole row ends in one. Empty when the file is empty or ends in a
// newline. It reads at an offset, so f's append position is untouched.
//
// An append made without looking lands on the fragment, and the two become one unreadable line
// that hides the row just written.
func Fragment(f *os.File) ([]byte, error) {
	info, err := f.Stat()
	if err != nil {
		return nil, fmt.Errorf("measuring the file: %w", err)
	}
	size := info.Size()
	if size == 0 {
		return nil, nil
	}
	// The ordinary case, on every append: one byte, and it is the newline.
	var last [1]byte
	if n, err := f.ReadAt(last[:], size-1); n < 1 {
		return nil, fmt.Errorf("reading the end of the file: %w", err)
	} else if last[0] == '\n' {
		return nil, nil
	}
	var tail []byte
	buf := make([]byte, 4096)
	for end := size; end > 0; {
		start := max(end-int64(len(buf)), 0)
		part := buf[:end-start]
		if n, err := f.ReadAt(part, start); n < len(part) {
			return nil, fmt.Errorf("reading the end of the file: %w", err)
		}
		if i := bytes.LastIndexByte(part, '\n'); i >= 0 {
			return append(append([]byte(nil), part[i+1:]...), tail...), nil
		}
		if tail = append(append([]byte(nil), part...), tail...); len(tail) > maxFragment {
			return nil, fmt.Errorf("no newline in the last %d bytes of the file", maxFragment)
		}
		end = start
	}
	return tail, nil
}

// TrimFragment cuts a fragment off the end of f. For a record whose rows are only ever read back
// whole, where a fragment kept in the file would be read as damage: the append it belonged to was
// refused or never answered, so no caller holds a promise about it. A record that must never
// forget a byte uses Fragment and starts its next row on a new line instead.
func TrimFragment(f *os.File) error {
	fragment, err := Fragment(f)
	if err != nil || len(fragment) == 0 {
		return err
	}
	info, err := f.Stat()
	if err != nil {
		return fmt.Errorf("measuring the file: %w", err)
	}
	if err := f.Truncate(info.Size() - int64(len(fragment))); err != nil {
		return fmt.Errorf("cutting a torn row off the file: %w", err)
	}
	return nil
}

// WriteFile replaces path with data through tmp: the data is synced before the rename, so a
// power cut cannot leave path pointing at a file whose contents never reached the disk, and the
// directory is synced after, so the rename itself survives one.
func WriteFile(tmp, path string, data []byte, perm os.FileMode) error {
	f, err := os.OpenFile(tmp, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, perm)
	if err != nil {
		return err
	}
	if _, err = f.Write(data); err == nil {
		err = f.Sync()
	}
	if cerr := f.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		return err
	}
	observe("sync", tmp)
	if err := os.Rename(tmp, path); err != nil {
		return err
	}
	observe("rename", tmp)
	dir := filepath.Dir(path)
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer d.Close()
	if err := d.Sync(); err != nil {
		return err
	}
	observe("syncdir", dir)
	return nil
}
