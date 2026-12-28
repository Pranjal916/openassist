package labels_test

import (
	"fmt"
	"sync"
	"testing"

	"openassist/gateway/internal/labels"
)

func labelsEqual(a, b labels.Label) bool {
	if a.Integrity != b.Integrity || len(a.Confidentiality) != len(b.Confidentiality) {
		return false
	}
	for d := range a.Confidentiality {
		if _, ok := b.Confidentiality[d]; !ok {
			return false
		}
	}
	return true
}

func TestJoinIsCommutativeIdempotentAndAnUpperBound(t *testing.T) {
	a := labels.New(false, "a.com")
	b := labels.New(true, "b.com", "c.com")

	if !labelsEqual(labels.Join(a, b), labels.Join(b, a)) {
		t.Error("Join is not commutative")
	}
	if !labelsEqual(labels.Join(a, a), a) {
		t.Error("Join is not idempotent")
	}
	if !labels.Leq(a, labels.Join(a, b)) || !labels.Leq(b, labels.Join(a, b)) {
		t.Error("Join is not an upper bound of both operands")
	}
}

// TestLeqDirectCases exercises Leq on its own, with no Join in between: Join(a, Join(a, b))
// trivially satisfies most of the contract's Leq assertions even if Leq itself always
// returned true, because the label it is checked against was built to already dominate. These
// cases compare two independently built labels where the answer is false as often as true.
func TestLeqDirectCases(t *testing.T) {
	trusted := labels.New(false, "a.com")
	untrusted := labels.New(true, "a.com")
	cases := []struct {
		name string
		a, b labels.Label
		want bool
	}{
		{"trusted is Leq untrusted, same domains", trusted, untrusted, true},
		{"untrusted is NOT Leq trusted, same domains", untrusted, trusted, false},
		{"subset domains, same integrity, is Leq", labels.New(false, "a.com"), labels.New(false, "a.com", "b.com"), true},
		{"superset domains, same integrity, is NOT Leq the subset", labels.New(false, "a.com", "b.com"), labels.New(false, "a.com"), false},
		{"equal labels are Leq each other", labels.New(true, "a.com"), labels.New(true, "a.com"), true},
		{"disjoint domains, same integrity, is NOT Leq either way", labels.New(false, "a.com"), labels.New(false, "b.com"), false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := labels.Leq(tc.a, tc.b); got != tc.want {
				t.Errorf("Leq(%+v, %+v) = %v, want %v", tc.a, tc.b, got, tc.want)
			}
		})
	}
}

// TestLeqIsConsistentWithJoin is the definition Join and Leq must agree on: b is an upper
// bound of a exactly when joining a into b changes nothing.
func TestLeqIsConsistentWithJoin(t *testing.T) {
	cases := []struct {
		name string
		a, b labels.Label
	}{
		{"equal", labels.New(false, "a.com"), labels.New(false, "a.com")},
		{"subset", labels.New(false, "a.com"), labels.New(false, "a.com", "b.com")},
		{"superset", labels.New(false, "a.com", "b.com"), labels.New(false, "a.com")},
		{"lower integrity subset domains", labels.New(false, "a.com"), labels.New(true, "a.com", "b.com")},
		{"disjoint", labels.New(false, "a.com"), labels.New(false, "b.com")},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			want := labels.Leq(tc.a, tc.b)
			got := labelsEqual(labels.Join(tc.a, tc.b), tc.b)
			if want != got {
				t.Errorf("Leq(a,b)=%v but labelsEqual(Join(a,b), b)=%v — they must agree", want, got)
			}
		})
	}
}

// TestJoinIsTheLeastUpperBound checks the word "least": Join(a,b) must be Leq any OTHER label
// that independently covers both a and b, not merely an upper bound of them itself.
func TestJoinIsTheLeastUpperBound(t *testing.T) {
	a, b := labels.New(false, "a.com"), labels.New(true, "b.com")
	c := labels.New(true, "a.com", "b.com", "c.com")
	if !labels.Leq(a, c) || !labels.Leq(b, c) {
		t.Fatalf("test setup: c must itself be an upper bound of both a and b")
	}
	if j := labels.Join(a, b); !labels.Leq(j, c) {
		t.Errorf("Join(a,b)=%+v is not Leq the independently-chosen upper bound c=%+v", j, c)
	}
}

// testStoreContract is the contract every Store implementation must satisfy. It is run
// against MemStore below, and TestBrokenStoreFailsTheRaiseJoinsContract proves it would catch
// a store that broke the Raise-joins property.
func testStoreContract(t *testing.T, newStore func() labels.Store) {
	t.Helper()

	t.Run("get_after_raise_is_at_least_the_raised_label", func(t *testing.T) {
		s := newStore()
		l := labels.New(true, "example.com")
		if err := s.Raise("t1", l); err != nil {
			t.Fatal(err)
		}
		if got := s.Get("t1"); !labels.Leq(l, got) {
			t.Errorf("Get(t1) = %+v, want at least %+v", got, l)
		}
	})

	t.Run("raise_joins_rather_than_overwrites", func(t *testing.T) {
		s := newStore()
		first, second := labels.New(false, "a.com"), labels.New(true, "b.com")
		if err := s.Raise("t1", first); err != nil {
			t.Fatal(err)
		}
		if err := s.Raise("t1", second); err != nil {
			t.Fatal(err)
		}
		got := s.Get("t1")
		if !labels.Leq(first, got) || !labels.Leq(second, got) {
			t.Errorf("two Raises must join, not overwrite: Get(t1) = %+v", got)
		}
	})

	t.Run("inherit_gives_child_at_least_parent", func(t *testing.T) {
		s := newStore()
		if err := s.Raise("parent", labels.New(true, "a.com")); err != nil {
			t.Fatal(err)
		}
		if err := s.Inherit("parent", "child"); err != nil {
			t.Fatal(err)
		}
		if got, want := s.Get("child"), s.Get("parent"); !labels.Leq(want, got) {
			t.Errorf("Get(child) = %+v, want at least the parent's %+v", got, want)
		}
	})

	t.Run("inherit_joins_into_an_already_labelled_child_rather_than_overwriting", func(t *testing.T) {
		s := newStore()
		if err := s.Raise("child", labels.New(false, "own.com")); err != nil {
			t.Fatal(err)
		}
		if err := s.Raise("parent", labels.New(true, "parent.com")); err != nil {
			t.Fatal(err)
		}
		if err := s.Inherit("parent", "child"); err != nil {
			t.Fatal(err)
		}
		got := s.Get("child")
		if !labels.Leq(labels.New(false, "own.com"), got) {
			t.Errorf("Inherit must not drop the child's own label: Get(child) = %+v", got)
		}
		if !labels.Leq(labels.New(true, "parent.com"), got) {
			t.Errorf("Inherit must still bring in the parent's label: Get(child) = %+v", got)
		}
	})

	t.Run("inherit_refuses_an_empty_child_id", func(t *testing.T) {
		s := newStore()
		if err := s.Raise("parent", labels.New(true, "a.com")); err != nil {
			t.Fatal(err)
		}
		if err := s.Inherit("parent", ""); err == nil {
			t.Error("Inherit(parent, \"\") must be refused, not silently accepted")
		}
	})

	t.Run("inherit_refuses_an_empty_parent_id", func(t *testing.T) {
		s := newStore()
		if err := s.Inherit("", "child"); err == nil {
			t.Error("Inherit(\"\", child) must be refused, not silently accepted as an identity join")
		}
	})

	t.Run("get_returns_a_copy_not_the_live_label", func(t *testing.T) {
		s := newStore()
		if err := s.Raise("t1", labels.New(true, "a.com")); err != nil {
			t.Fatal(err)
		}
		got := s.Get("t1")
		delete(got.Confidentiality, "a.com")
		got.Integrity = labels.Trusted
		if again := s.Get("t1"); !labels.Leq(labels.New(true, "a.com"), again) {
			t.Errorf("mutating what Get returned reached into the store: second Get = %+v", again)
		}
	})

	t.Run("release_drops_the_label", func(t *testing.T) {
		s := newStore()
		if err := s.Raise("t1", labels.New(true, "a.com")); err != nil {
			t.Fatal(err)
		}
		s.Release("t1")
		if got := s.Get("t1"); !labelsEqual(got, labels.Label{}) {
			t.Errorf("Get(t1) after Release = %+v, want the zero Label", got)
		}
	})

	t.Run("raise_refuses_an_empty_trace_id", func(t *testing.T) {
		s := newStore()
		if err := s.Raise("", labels.New(true, "a.com")); err == nil {
			t.Error("Raise(\"\", ...) must be refused, not silently accepted")
		}
	})
}

func TestMemStoreConformsToTheStoreContract(t *testing.T) {
	testStoreContract(t, func() labels.Store { return labels.NewMemStore() })
}

// TestMemStoreRaiseIsSafeForConcurrentUse runs N goroutines racing Raise on the SAME trace and
// checks the result is the full join of all of them — not just that nothing panics. Run with
// `-race`: a Raise that dropped its mutex would both corrupt the map (caught here, by a wrong
// final label or a lost update) and trip the race detector.
func TestMemStoreRaiseIsSafeForConcurrentUse(t *testing.T) {
	s := labels.NewMemStore()
	const n = 50
	var wg sync.WaitGroup
	wg.Add(n)
	for i := 0; i < n; i++ {
		i := i
		go func() {
			defer wg.Done()
			if err := s.Raise("t1", labels.New(i%2 == 0, fmt.Sprintf("d%d.com", i))); err != nil {
				t.Error(err)
			}
		}()
	}
	wg.Wait()

	got := s.Get("t1")
	if got.Integrity != labels.Untrusted {
		t.Errorf("Integrity = %v, want Untrusted — at least one of the %d concurrent Raises was untrusted", got.Integrity, n)
	}
	if len(got.Confidentiality) != n {
		t.Errorf("Confidentiality has %d domains, want all %d raised concurrently — a lost "+
			"update means the join is not atomic across goroutines", len(got.Confidentiality), n)
	}
}

// brokenStore overwrites instead of joining. It is the negative control the seam contract
// calls for: a test double that would pass if the real contract check above did not actually
// exercise the Join property.
type brokenStore struct{ labels map[string]labels.Label }

func (b *brokenStore) Raise(trace string, l labels.Label) error {
	if b.labels == nil {
		b.labels = map[string]labels.Label{}
	}
	b.labels[trace] = l // OVERWRITES — the bug this test proves gets caught.
	return nil
}
func (b *brokenStore) Get(trace string) labels.Label { return b.labels[trace] }
func (b *brokenStore) Inherit(parent, child string) error {
	b.labels[child] = b.labels[parent]
	return nil
}
func (b *brokenStore) Release(traces ...string) {
	for _, t := range traces {
		delete(b.labels, t)
	}
}

var _ labels.Store = (*brokenStore)(nil)

// TestBrokenStoreFailsTheRaiseJoinsContract proves the contract above is not a fixture that
// would pass anything: a store that overwrites on a second Raise loses the first label, which
// the join-not-overwrite property above exists to catch.
func TestBrokenStoreFailsTheRaiseJoinsContract(t *testing.T) {
	s := &brokenStore{}
	first := labels.New(false, "a.com")
	_ = s.Raise("t1", first)
	_ = s.Raise("t1", labels.New(true, "b.com"))
	if got := s.Get("t1"); labels.Leq(first, got) {
		t.Fatalf("negative control did not catch the bug: brokenStore's overwrite still "+
			"satisfied Leq(first, Get) — got %+v", got)
	}
}
