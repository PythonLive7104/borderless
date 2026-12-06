package main

import (
	"context"
	"testing"
)

// Only block/redirect can be downgraded, so every other verdict must come back
// untouched without reading the store (a nil store would panic).
func TestMonitorVerdictLeavesNonEnforcingActionsAlone(t *testing.T) {
	h := &handler{}
	for _, a := range []string{"allow", "review", "tag", ""} {
		got, redir, would := h.monitorVerdict(context.Background(), "site", a, "https://x.example")
		if got != a || redir != "https://x.example" || would != "" {
			t.Fatalf("%q: got (%q,%q,%q), want unchanged", a, got, redir, would)
		}
	}
}
