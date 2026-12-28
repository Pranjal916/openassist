package labels

import (
	"errors"
	"sync"
)

// MemStore is Store kept in memory for the life of this process. Durability — a trace's
// label surviving a restart — is a later lane's; this package only has to get the lattice
// right. See README.md.
type MemStore struct {
	mu     sync.Mutex
	labels map[string]Label
}

// NewMemStore is the one place a caller gets a production Store today — the composition root
// this seam's eventual durable implementation will sit beside.
func NewMemStore() *MemStore {
	return &MemStore{labels: map[string]Label{}}
}

func (s *MemStore) Raise(trace string, l Label) error {
	if trace == "" {
		return errors.New("labels: a trace with no id cannot be raised")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.labels[trace] = Join(s.labels[trace], l)
	return nil
}

// Get returns a COPY of trace's current label. The store's own map must never be handed out:
// `Join(Label{}, ...)` always allocates a fresh Confidentiality map when the label carries any
// domains (see labels.go), so a caller that mutates what Get returned — deletes a domain,
// lowers Integrity by hand — cannot reach back into this store and lower a label nothing
// Raised it down to.
func (s *MemStore) Get(trace string) Label {
	s.mu.Lock()
	defer s.mu.Unlock()
	return Join(Label{}, s.labels[trace])
}

func (s *MemStore) Inherit(parent, child string) error {
	if parent == "" || child == "" {
		return errors.New("labels: a trace with no id cannot inherit")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.labels[child] = Join(s.labels[child], s.labels[parent])
	return nil
}

func (s *MemStore) Release(traces ...string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, t := range traces {
		delete(s.labels, t)
	}
}

var _ Store = (*MemStore)(nil)
