// Package pawabase_gateway is a Traefik middleware for Pawabase. It checks the signed API key on every request (no database,
// no network), answers CORS preflights, applies a per-key rate limit and tells the services behind it who is calling.
package pawabase_gateway

import (
	"context"
	"crypto/ed25519"
	"errors"
	"net/http"
	"strconv"
	"strings"
	"time"
)

// Config is the middleware's configuration, the one project this gateway sits in front of.
type Config struct {
	PublicKeys []string `json:"publicKeys,omitempty"`
	Issuer     string   `json:"issuer,omitempty"`
	OpenPaths  []string `json:"openPaths,omitempty"`
	// OpenRoutesURL is where the instance lists the routes it serves without a key, as {"routes": ["GET /share/{token}", ...]}.
	OpenRoutesURL    string   `json:"openRoutesUrl,omitempty"`
	ManageSegment    string   `json:"manageSegment,omitempty"`
	Denied           []string `json:"denied,omitempty"`
	DefaultPerMinute int      `json:"defaultPerMinute,omitempty"`
	AllowedOrigins   []string `json:"allowedOrigins,omitempty"`
	AllowedMethods   []string `json:"allowedMethods,omitempty"`
	AllowedHeaders   []string `json:"allowedHeaders,omitempty"`
	AllowCredentials bool     `json:"allowCredentials,omitempty"`
	MaxAge           int      `json:"maxAge,omitempty"`
}

// CreateConfig returns the defaults.
func CreateConfig() *Config {
	return &Config{
		// Only the signing keys are always open. The rest comes from OpenRoutesURL: each service marks its own keyless routes.
		OpenPaths:      []string{"/.well-known/"},
		ManageSegment:  "/manage/",
		AllowedMethods: []string{"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"},
		AllowedHeaders: []string{"apikey", "authorization", "content-type", "x-client-info", "prefer", "range"},
		MaxAge:         7200, // what browsers keep at most; an origin taken off the list is still refused on the request itself
	}
}

// Middleware is the plugin.
type Middleware struct {
	next    http.Handler
	name    string
	cfg     *Config
	keys    map[string]ed25519.PublicKey
	denied  map[string]bool
	limiter *limiter
	open    *openRoutes
}

// New builds the middleware.
func New(ctx context.Context, next http.Handler, cfg *Config, name string) (http.Handler, error) {
	keys, err := parseKeys(cfg.PublicKeys)
	if err != nil {
		return nil, err
	}
	if len(keys) == 0 {
		return nil, errors.New("pawabase_gateway: publicKeys needs at least one key")
	}
	denied := map[string]bool{}
	for _, id := range cfg.Denied {
		denied[id] = true
	}
	if cfg.ManageSegment == "" {
		cfg.ManageSegment = "/manage/"
	}
	m := &Middleware{next: next, name: name, cfg: cfg, keys: keys, denied: denied, limiter: newLimiter(), open: &openRoutes{}}
	if cfg.OpenRoutesURL != "" {
		go m.open.watch(ctx, cfg.OpenRoutesURL)
	}
	return m, nil
}

func (m *Middleware) ServeHTTP(rw http.ResponseWriter, req *http.Request) {
	origin := req.Header.Get("Origin")
	allowed := m.allowedOrigin(origin)

	if req.Method == http.MethodOptions && origin != "" && req.Header.Get("Access-Control-Request-Method") != "" {
		if allowed == "" {
			fail(rw, http.StatusForbidden, "cors_denied", "This origin may not call the API.")
			return
		}
		m.corsHeaders(rw, allowed)
		rw.Header().Set("Access-Control-Allow-Methods", strings.Join(m.cfg.AllowedMethods, ", "))
		rw.Header().Set("Access-Control-Allow-Headers", m.requestedHeaders(req))
		rw.Header().Set("Access-Control-Max-Age", strconv.Itoa(m.cfg.MaxAge))
		rw.WriteHeader(http.StatusNoContent)
		return
	}

	// Whatever the caller says about who they are is ignored: only this middleware sets x-pb-*.
	for name := range req.Header {
		if strings.HasPrefix(strings.ToLower(name), "x-pb-") {
			req.Header.Del(name)
		}
	}
	if allowed != "" {
		m.corsHeaders(rw, allowed)
	}

	if m.isOpen(req.Method, req.URL.Path) {
		m.next.ServeHTTP(rw, req)
		return
	}

	token := m.extractKey(req)
	if token == "" {
		fail(rw, http.StatusUnauthorized, "missing_key", "Send your API key in the apikey header.")
		return
	}
	c, _, err := verify(token, m.keys, m.cfg.Issuer, time.Now())
	if err != nil {
		message := "The API key is not valid."
		if err == errExpired {
			message = "The API key has expired."
		}
		fail(rw, http.StatusUnauthorized, err.Error(), message)
		return
	}
	if c.Jti != "" && m.denied[c.Jti] {
		fail(rw, http.StatusUnauthorized, "revoked_key", "The API key was revoked.")
		return
	}
	if c.Role != "service_role" && strings.Contains(req.URL.Path+"/", m.cfg.ManageSegment) {
		fail(rw, http.StatusForbidden, "forbidden", "This route needs a service_role key.")
		return
	}

	id := c.Jti
	if id == "" {
		id = c.Sub
	}
	limit := c.RL
	if limit == 0 {
		limit = m.cfg.DefaultPerMinute
	}
	ok, left, wait := m.limiter.allow(id+"|"+c.Role, limit, time.Now())
	if limit > 0 {
		rw.Header().Set("RateLimit-Limit", strconv.Itoa(limit))
	}
	if !ok {
		rw.Header().Set("Retry-After", strconv.Itoa(int(wait.Seconds())+1))
		rw.Header().Set("RateLimit-Remaining", "0")
		fail(rw, http.StatusTooManyRequests, "rate_limited", "Too many requests, slow down.")
		return
	}
	if left >= 0 {
		rw.Header().Set("RateLimit-Remaining", strconv.Itoa(left))
	}

	req.Header.Set("apikey", token)
	req.Header.Set("x-pb-role", c.Role)
	req.Header.Set("x-pb-key", id)
	if len(c.Scopes) > 0 {
		req.Header.Set("x-pb-scopes", strings.Join(c.Scopes, ","))
	}
	m.next.ServeHTTP(rw, req)
}

func (m *Middleware) isOpen(method, path string) bool {
	if m.open.matches(method, path) {
		return true
	}
	for _, prefix := range m.cfg.OpenPaths {
		if prefix != "" && strings.HasPrefix(path, prefix) {
			return true
		}
	}
	return false
}

// extractKey reads the apikey header. Browsers cannot set headers on WebSocket or EventSource requests, so for those
// (and for a page a browser loads for itself: an image, a video, a frame, a download) the key may come in the query; it is moved into the header and out of the URL before the services see it.
func (m *Middleware) extractKey(req *http.Request) string {
	if token := strings.TrimSpace(req.Header.Get("apikey")); token != "" {
		return token
	}
	upgrade := strings.EqualFold(req.Header.Get("Upgrade"), "websocket")
	stream := strings.Contains(req.Header.Get("Accept"), "text/event-stream")
	if !upgrade && !stream && !browserLoad(req) {
		return ""
	}
	query := req.URL.Query()
	token := strings.TrimSpace(query.Get("apikey"))
	if token != "" {
		query.Del("apikey")
		req.URL.RawQuery = query.Encode()
	}
	return token
}

func (m *Middleware) allowedOrigin(origin string) string {
	if origin == "" {
		return ""
	}
	for _, allowed := range m.cfg.AllowedOrigins {
		if allowed == "*" {
			if m.cfg.AllowCredentials {
				return origin
			}
			return "*"
		}
		if strings.EqualFold(allowed, origin) {
			return origin
		}
	}
	return ""
}

func (m *Middleware) corsHeaders(rw http.ResponseWriter, origin string) {
	h := rw.Header()
	h.Set("Access-Control-Allow-Origin", origin)
	if origin != "*" {
		h.Add("Vary", "Origin")
	}
	if m.cfg.AllowCredentials {
		h.Set("Access-Control-Allow-Credentials", "true")
	}
	h.Set("Access-Control-Expose-Headers", "RateLimit-Limit, RateLimit-Remaining, Retry-After, Content-Range")
}

func (m *Middleware) requestedHeaders(req *http.Request) string {
	if asked := req.Header.Get("Access-Control-Request-Headers"); asked != "" {
		return asked
	}
	return strings.Join(m.cfg.AllowedHeaders, ", ")
}

func fail(rw http.ResponseWriter, status int, code, message string) {
	rw.Header().Set("Content-Type", "application/json")
	rw.WriteHeader(status)
	_, _ = rw.Write([]byte(`{"error":{"code":"` + code + `","message":"` + message + `"}}`))
}

// browserLoad reports a GET the browser made on its own for an <img>, <video>, <iframe> or a link the person followed: it cannot add a
// header, so the key rides in the address. The browser sets Sec-Fetch-Dest itself and a page's script cannot change it.
func browserLoad(req *http.Request) bool {
	if req.Method != http.MethodGet && req.Method != http.MethodHead {
		return false
	}
	switch strings.ToLower(req.Header.Get("Sec-Fetch-Dest")) {
	case "image", "video", "audio", "track", "iframe", "frame", "object", "embed", "document":
		return true
	}
	return false
}
