package main

import "testing"

func TestHTTPURLOnly(t *testing.T) {
	good := []string{"https://example.com/a?b=1", "http://example.com", "HTTPS://Example.com/x"}
	for _, u := range good {
		if httpURLOnly(u) != u {
			t.Errorf("%q should be allowed", u)
		}
	}
	bad := []string{"", "  ", "javascript:alert(1)", "data:text/html,<script>1</script>", "//evil.example",
		"/relative/path", "ftp://example.com/x", "file:///etc/passwd", "https://", "https://user:pw@example.com/",
		"vbscript:x", "https:evil.example"}
	for _, u := range bad {
		if httpURLOnly(u) != "" {
			t.Errorf("%q must be refused", u)
		}
	}
}
