// The instance's Studio service: serves the built Studio and, for a self-hosted instance, signs the operator's session.
//
//	GET  /config.json   what Studio needs to open itself (mode, project, the API's address)
//	POST /session       {"password": ADMIN_TOKEN} -> a ten-minute service-role key signed with the instance's own key pair
//	GET  /healthz       liveness
//	everything else     the static build, with index.html for any address that is not a file (single-page app)
//
// The signing seed lives only in this optional service, never in the others. Without a seed or an operator password, /session
// refuses everyone and Studio can only be reached through Pawabase Cloud.
package main

import (
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/subtle"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"
)

const sessionSeconds = 600

type config struct {
	Root, Addr, Project, APIURL, Password, Kid string
	Key                                        ed25519.PrivateKey
}

func env(name, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(name)); v != "" {
		return v
	}
	return fallback
}

func load() config {
	c := config{
		Root:     env("STUDIO_ROOT", "/www"),
		Addr:     ":" + env("STUDIO_PORT", "43519"),
		Project:  env("STUDIO_PROJECT", "local"),
		APIURL:   strings.TrimRight(env("STUDIO_API_URL", ""), "/"),
		Password: env("STUDIO_ADMIN_TOKEN", ""),
		Kid:      env("STUDIO_EDGE_KID", ""),
	}
	if c.Kid == "" { // EDGE_PUBLIC_KEYS is "kid:key,kid:key": the first kid signs
		first := strings.Split(env("STUDIO_EDGE_PUBLIC_KEYS", ""), ",")[0]
		if i := strings.LastIndex(first, ":"); i > 0 {
			c.Kid = first[:i]
		}
	}
	if seed := env("STUDIO_EDGE_SEED", ""); seed != "" {
		raw, err := base64.RawURLEncoding.DecodeString(strings.TrimRight(seed, "="))
		if err != nil || len(raw) != ed25519.SeedSize {
			log.Fatal("STUDIO_EDGE_SEED is not a 32-byte base64url seed")
		}
		c.Key = ed25519.NewKeyFromSeed(raw)
	}
	return c
}

func b64(raw []byte) string { return base64.RawURLEncoding.EncodeToString(raw) }

func (c config) sign(now time.Time) (string, error) {
	head, _ := json.Marshal(map[string]string{"alg": "EdDSA", "typ": "JWT", "kid": c.Kid})
	id := make([]byte, 8)
	if _, err := rand.Read(id); err != nil {
		return "", err
	}
	body, _ := json.Marshal(map[string]any{
		"sub": "operator@self-hosted", "jti": hex.EncodeToString(id), "role": "service_role",
		"exp": now.Unix() + sessionSeconds, "nbf": now.Unix() - 5,
	})
	signing := b64(head) + "." + b64(body)
	return signing + "." + b64(ed25519.Sign(c.Key, []byte(signing))), nil
}

// failures slows down guessing: five wrong passwords from one address and it waits a minute.
type failures struct {
	mu   sync.Mutex
	seen map[string][]time.Time
}

func (f *failures) blocked(ip string, now time.Time) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	recent := f.seen[ip][:0]
	for _, t := range f.seen[ip] {
		if now.Sub(t) < time.Minute {
			recent = append(recent, t)
		}
	}
	f.seen[ip] = recent
	return len(recent) >= 5
}

func (f *failures) add(ip string, now time.Time) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.seen[ip] = append(f.seen[ip], now)
}

func clientIP(r *http.Request) string {
	if v := r.Header.Get("X-Forwarded-For"); v != "" {
		return strings.TrimSpace(strings.Split(v, ",")[0])
	}
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		return r.RemoteAddr
	}
	return host
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func (c config) apiURL(r *http.Request) string {
	if c.APIURL != "" {
		return c.APIURL
	}
	scheme := "http"
	if r.TLS != nil || r.Header.Get("X-Forwarded-Proto") == "https" {
		scheme = "https"
	}
	return scheme + "://" + r.Host
}

func (c config) handler() http.Handler {
	mux := http.NewServeMux()
	bad := &failures{seen: map[string][]time.Time{}}

	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, 200, map[string]string{"status": "ok", "service": "studio"})
	})
	mux.HandleFunc("GET /config.json", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, 200, map[string]any{"mode": "self-hosted", "project": c.Project, "apiUrl": c.apiURL(r)})
	})
	mux.HandleFunc("POST /session", func(w http.ResponseWriter, r *http.Request) {
		if c.Key == nil || c.Password == "" || c.Kid == "" {
			writeJSON(w, 503, map[string]string{"error": "not_configured", "message": "This instance has no operator sign-in (STUDIO_EDGE_SEED and STUDIO_ADMIN_TOKEN)."})
			return
		}
		now, ip := time.Now(), clientIP(r)
		if bad.blocked(ip, now) {
			w.Header().Set("Retry-After", "60")
			writeJSON(w, 429, map[string]string{"error": "slow_down", "message": "Too many attempts. Wait a minute."})
			return
		}
		var in struct {
			Password string `json:"password"`
		}
		if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096)).Decode(&in); err != nil || subtle.ConstantTimeCompare([]byte(in.Password), []byte(c.Password)) != 1 {
			bad.add(ip, now)
			writeJSON(w, 401, map[string]string{"error": "wrong_password", "message": "That password is not right."})
			return
		}
		token, err := c.sign(now)
		if err != nil {
			writeJSON(w, 500, map[string]string{"error": "sign_failed", "message": "Could not sign a session."})
			return
		}
		writeJSON(w, 200, map[string]any{"token": token, "expires_in": sessionSeconds, "api_url": c.apiURL(r), "project": map[string]string{"name": c.Project}})
	})
	mux.Handle("/", c.static())
	return secure(mux)
}

// static serves the build. Hashed files under /assets are cached for a year; index.html never is. A pre-compressed .gz next to a file
// (made at build time) is sent to clients that accept it. An address that is not a file gets index.html.
func (c config) static() http.Handler {
	root := http.Dir(c.Root)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
			return
		}
		name := filepath.Clean("/" + r.URL.Path)
		file := name
		if info, err := os.Stat(filepath.Join(c.Root, file)); err != nil || info.IsDir() {
			if strings.HasPrefix(name, "/assets/") || filepath.Ext(name) != "" {
				http.NotFound(w, r)
				return
			}
			file = "/index.html"
		}
		if file == "/index.html" {
			w.Header().Set("Cache-Control", "no-cache")
		} else if strings.HasPrefix(file, "/assets/") {
			w.Header().Set("Cache-Control", "public, max-age=31536000, immutable")
		} else {
			w.Header().Set("Cache-Control", "public, max-age=3600")
		}
		if strings.Contains(r.Header.Get("Accept-Encoding"), "gzip") {
			if gz, err := root.Open(file + ".gz"); err == nil {
				defer gz.Close()
				if info, err := gz.Stat(); err == nil {
					w.Header().Set("Content-Encoding", "gzip")
					w.Header().Add("Vary", "Accept-Encoding")
					w.Header().Set("Content-Type", contentType(file))
					http.ServeContent(w, r, file, info.ModTime(), gz)
					return
				}
			}
		}
		f, err := root.Open(file)
		if err != nil {
			http.NotFound(w, r)
			return
		}
		defer f.Close()
		info, _ := f.Stat()
		w.Header().Set("Content-Type", contentType(file))
		http.ServeContent(w, r, file, info.ModTime(), f)
	})
}

func contentType(file string) string {
	switch filepath.Ext(file) {
	case ".html":
		return "text/html; charset=utf-8"
	case ".js", ".mjs":
		return "text/javascript; charset=utf-8"
	case ".css":
		return "text/css; charset=utf-8"
	case ".json":
		return "application/json"
	case ".svg":
		return "image/svg+xml"
	case ".woff2":
		return "font/woff2"
	case ".woff":
		return "font/woff"
	case ".png":
		return "image/png"
	case ".ico":
		return "image/x-icon"
	}
	return "application/octet-stream"
}

func secure(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := w.Header()
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("X-Frame-Options", "DENY")
		h.Set("Referrer-Policy", "same-origin")
		h.Set("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
		next.ServeHTTP(w, r)
	})
}

// healthcheck is what the container's HEALTHCHECK runs (the image has no shell or wget): `studio -healthcheck`.
func healthcheck(addr string) int {
	client := http.Client{Timeout: 2 * time.Second}
	resp, err := client.Get("http://127.0.0.1" + addr + "/healthz")
	if err != nil || resp.StatusCode != 200 {
		return 1
	}
	return 0
}

func main() {
	c := load()
	if len(os.Args) > 1 && os.Args[1] == "-healthcheck" {
		os.Exit(healthcheck(c.Addr))
	}
	server := &http.Server{
		Addr: c.Addr, Handler: c.handler(),
		ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 30 * time.Second, WriteTimeout: 60 * time.Second, IdleTimeout: 120 * time.Second,
	}
	done := make(chan os.Signal, 1)
	signal.Notify(done, syscall.SIGINT, syscall.SIGTERM)
	go func() {
		<-done
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = server.Shutdown(ctx)
	}()
	log.Printf("studio on %s (project %s, operator sign-in %v)", c.Addr, c.Project, c.Key != nil && c.Password != "")
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
}
