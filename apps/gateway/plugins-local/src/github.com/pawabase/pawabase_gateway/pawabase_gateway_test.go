package pawabase_gateway

import (
	"context"
	"crypto/ed25519"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/pawabase/pawabase_gateway/keys"
)

type fixture struct {
	pub  ed25519.PublicKey
	priv ed25519.PrivateKey
	h    http.Handler
	seen *http.Request
}

func setup(t *testing.T, edit func(*Config)) *fixture {
	t.Helper()
	pub, priv, err := keys.Generate()
	if err != nil {
		t.Fatal(err)
	}
	f := &fixture{pub: pub, priv: priv}
	cfg := CreateConfig()
	cfg.PublicKeys = []string{"k1:" + keys.EncodePublic(pub)}
	cfg.AllowedOrigins = []string{"https://app.example"}
	if edit != nil {
		edit(cfg)
	}
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { f.seen = r; w.WriteHeader(200) })
	h, err := New(context.Background(), next, cfg, "test")
	if err != nil {
		t.Fatal(err)
	}
	f.h = h
	return f
}

func (f *fixture) key(t *testing.T, c keys.Claims) string {
	t.Helper()
	if c.Exp == 0 {
		c.Exp = time.Now().Add(time.Hour).Unix()
	}
	token, err := keys.Sign(f.priv, "k1", c)
	if err != nil {
		t.Fatal(err)
	}
	return token
}

func (f *fixture) do(method, path, token string, header map[string]string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, path, nil)
	if token != "" {
		req.Header.Set("apikey", token)
	}
	for k, v := range header {
		req.Header.Set(k, v)
	}
	rec := httptest.NewRecorder()
	f.h.ServeHTTP(rec, req)
	return rec
}

func TestAnonKeyPassesAndServicesAreTold(t *testing.T) {
	f := setup(t, nil)
	rec := f.do("GET", "/rest/v1/posts", f.key(t, keys.Claims{Role: "anon", Jti: "a1"}), map[string]string{"x-pb-role": "service_role"})
	if rec.Code != 200 {
		t.Fatalf("got %d", rec.Code)
	}
	if f.seen.Header.Get("x-pb-role") != "anon" || f.seen.Header.Get("x-pb-key") != "a1" {
		t.Fatalf("headers not set from the key: %v", f.seen.Header)
	}
}

func TestBadKeysAreRefused(t *testing.T) {
	f := setup(t, nil)
	good := f.key(t, keys.Claims{Role: "anon"})
	parts := strings.Split(good, ".")
	_, other, _ := keys.Generate()
	foreign, _ := keys.Sign(other, "k1", keys.Claims{Role: "service_role", Exp: time.Now().Add(time.Hour).Unix()})
	forgedHead := "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9." + parts[1] + "." + parts[2]
	noneHead := "eyJhbGciOiJub25lIn0." + parts[1] + "."
	cases := map[string]string{
		"missing":     "",
		"tampered":    parts[0] + "." + parts[1] + "x." + parts[2],
		"hs256":       forgedHead,
		"alg none":    noneHead,
		"foreign key": foreign,
		"expired":     f.key(t, keys.Claims{Role: "anon", Exp: time.Now().Add(-time.Minute).Unix()}),
		"no role":     f.key(t, keys.Claims{}),
	}
	for name, token := range cases {
		if rec := f.do("GET", "/rest/v1/posts", token, nil); rec.Code != 401 {
			t.Errorf("%s: got %d, want 401", name, rec.Code)
		}
	}
}

func TestRevokedAndManage(t *testing.T) {
	f := setup(t, func(c *Config) { c.Denied = []string{"dead"} })
	if rec := f.do("GET", "/rest/v1/x", f.key(t, keys.Claims{Role: "anon", Jti: "dead"}), nil); rec.Code != 401 {
		t.Errorf("revoked key got %d", rec.Code)
	}
	if rec := f.do("GET", "/rest/v1/manage/resources", f.key(t, keys.Claims{Role: "anon"}), nil); rec.Code != 403 {
		t.Errorf("anon on manage got %d", rec.Code)
	}
	if rec := f.do("GET", "/rest/v1/manage/resources", f.key(t, keys.Claims{Role: "service_role"}), nil); rec.Code != 200 {
		t.Errorf("service_role on manage got %d", rec.Code)
	}
}

func TestCORS(t *testing.T) {
	f := setup(t, nil)
	pre := map[string]string{"Origin": "https://app.example", "Access-Control-Request-Method": "POST"}
	rec := f.do("OPTIONS", "/rest/v1/posts", "", pre)
	if rec.Code != 204 || rec.Header().Get("Access-Control-Allow-Origin") != "https://app.example" {
		t.Fatalf("preflight: %d %v", rec.Code, rec.Header())
	}
	if f.seen != nil {
		t.Fatal("a preflight must not reach the services")
	}
	pre["Origin"] = "https://evil.example"
	if rec := f.do("OPTIONS", "/rest/v1/posts", "", pre); rec.Code != 403 {
		t.Errorf("foreign origin preflight got %d", rec.Code)
	}
	rec = f.do("GET", "/rest/v1/posts", f.key(t, keys.Claims{Role: "anon"}), map[string]string{"Origin": "https://app.example"})
	if rec.Header().Get("Access-Control-Allow-Origin") != "https://app.example" {
		t.Errorf("answer lacks the CORS header: %v", rec.Header())
	}
}

func TestRateLimit(t *testing.T) {
	f := setup(t, nil)
	token := f.key(t, keys.Claims{Role: "anon", Jti: "r1", RL: 60})
	got429 := false
	for i := 0; i < 15; i++ {
		if f.do("GET", "/rest/v1/x", token, nil).Code == 429 {
			got429 = true
		}
	}
	if !got429 {
		t.Error("never limited")
	}
	if rec := f.do("GET", "/rest/v1/x", f.key(t, keys.Claims{Role: "anon", Jti: "other", RL: 60}), nil); rec.Code != 200 {
		t.Errorf("another key was limited too: %d", rec.Code)
	}
}

func TestKeyInQueryOnlyForSocketsAndStreams(t *testing.T) {
	f := setup(t, nil)
	token := f.key(t, keys.Claims{Role: "anon"})
	if rec := f.do("GET", "/realtime/v1/socket?apikey="+token, "", nil); rec.Code != 401 {
		t.Errorf("a plain request may not send the key in the URL: %d", rec.Code)
	}
	rec := f.do("GET", "/realtime/v1/socket?apikey="+token+"&vsn=2", "", map[string]string{"Upgrade": "websocket"})
	if rec.Code != 200 || f.seen.Header.Get("apikey") != token || strings.Contains(f.seen.URL.RawQuery, "apikey") {
		t.Errorf("socket: %d, query %q", rec.Code, f.seen.URL.RawQuery)
	}
}

func TestOpenPathNeedsNoKey(t *testing.T) {
	f := setup(t, nil)
	if rec := f.do("GET", "/.well-known/jwks.json", "", nil); rec.Code != 200 {
		t.Errorf("got %d", rec.Code)
	}
}

func TestNewRefusesNoKeys(t *testing.T) {
	cfg := CreateConfig()
	if _, err := New(context.Background(), http.NotFoundHandler(), cfg, "t"); err == nil {
		t.Error("a middleware with no keys would let everyone in")
	}
}

func TestBrowserLoadAcceptsQueryKey(t *testing.T) {
	for dest, want := range map[string]bool{"image": true, "video": true, "document": true, "iframe": true, "empty": false, "script": false, "": false} {
		req, _ := http.NewRequest(http.MethodGet, "/studio/api/object/b/k.png?apikey=x", nil)
		if dest != "" {
			req.Header.Set("Sec-Fetch-Dest", dest)
		}
		if got := browserLoad(req); got != want {
			t.Errorf("Sec-Fetch-Dest %q = %v, want %v", dest, got, want)
		}
	}
	post, _ := http.NewRequest(http.MethodPost, "/x", nil)
	post.Header.Set("Sec-Fetch-Dest", "image")
	if browserLoad(post) {
		t.Error("only GET and HEAD may carry the key in the address")
	}
}
