package main

import (
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func testConfig(t *testing.T) config {
	dir := t.TempDir()
	_ = os.MkdirAll(filepath.Join(dir, "assets"), 0o755)
	_ = os.WriteFile(filepath.Join(dir, "index.html"), []byte("<html>studio</html>"), 0o644)
	_ = os.WriteFile(filepath.Join(dir, "assets", "a.js"), []byte("1"), 0o644)
	seed := make([]byte, ed25519.SeedSize)
	return config{Root: dir, Project: "demo", Password: "secret", Kid: "k1", Key: ed25519.NewKeyFromSeed(seed)}
}

func post(h http.Handler, password string) *httptest.ResponseRecorder {
	r := httptest.NewRequest("POST", "/session", strings.NewReader(`{"password":"`+password+`"}`))
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func TestSessionSignsAVerifiableKey(t *testing.T) {
	c := testConfig(t)
	w := post(c.handler(), "secret")
	if w.Code != 200 {
		t.Fatalf("status %d: %s", w.Code, w.Body)
	}
	var out struct{ Token string }
	_ = json.Unmarshal(w.Body.Bytes(), &out)
	parts := strings.Split(out.Token, ".")
	sig, _ := base64.RawURLEncoding.DecodeString(parts[2])
	if !ed25519.Verify(c.Key.Public().(ed25519.PublicKey), []byte(parts[0]+"."+parts[1]), sig) {
		t.Fatal("signature does not verify")
	}
	body, _ := base64.RawURLEncoding.DecodeString(parts[1])
	if !strings.Contains(string(body), `"role":"service_role"`) || !strings.Contains(string(body), "@") {
		t.Fatalf("claims: %s", body)
	}
}

func TestWrongPasswordIsRefusedThenThrottled(t *testing.T) {
	h := testConfig(t).handler()
	for i := 0; i < 5; i++ {
		if w := post(h, "nope"); w.Code != 401 {
			t.Fatalf("attempt %d: %d", i, w.Code)
		}
	}
	if w := post(h, "secret"); w.Code != 429 {
		t.Fatalf("expected throttle, got %d", w.Code)
	}
}

func TestNoSeedRefusesEveryone(t *testing.T) {
	c := testConfig(t)
	c.Key = nil
	if w := post(c.handler(), "secret"); w.Code != 503 {
		t.Fatalf("got %d", w.Code)
	}
}

func TestSinglePageFallback(t *testing.T) {
	h := testConfig(t).handler()
	for path, want := range map[string]int{"/tables": 200, "/assets/a.js": 200, "/assets/missing.js": 404, "/x.png": 404} {
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest("GET", path, nil))
		if w.Code != want {
			t.Errorf("%s: %d, want %d", path, w.Code, want)
		}
	}
}
