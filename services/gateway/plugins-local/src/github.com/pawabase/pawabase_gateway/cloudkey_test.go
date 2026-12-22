package pawabase_gateway

import (
	"os"
	"strings"
	"testing"
	"time"
)

// TestKeyMadeByCloud checks a key Pawabase Cloud signed (Python) against the public key Cloud wrote into the route file.
// Set CLOUD_KEY_FILE to a file of two lines: "kid:public" then the key.
func TestKeyMadeByCloud(t *testing.T) {
	path := os.Getenv("CLOUD_KEY_FILE")
	if path == "" {
		t.Skip("CLOUD_KEY_FILE not set")
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(strings.TrimSpace(string(raw)), "\n")
	keys, err := parseKeys([]string{lines[0]})
	if err != nil {
		t.Fatal(err)
	}
	c, _, err := verify(lines[1], keys, "", time.Now())
	if err != nil {
		t.Fatal(err)
	}
	if c.Role != "service_role" || c.Sub != "admin" {
		t.Fatalf("unexpected claims %+v", c)
	}
}
