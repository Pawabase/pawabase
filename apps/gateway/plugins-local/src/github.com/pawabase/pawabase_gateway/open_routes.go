package pawabase_gateway

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"sync"
	"time"
)

// openRoutes is the list of routes the instance serves without a key. The instance owns it: each service marks its keyless routes, and
// the edge only asks. Until the list has been read, nothing beyond the always-open paths is let through.
type openRoutes struct {
	mu       sync.RWMutex
	patterns []routePattern
}

// routePattern is one "GET /storage/v1/share/{token}". A {name} matches one path segment; {name:path} matches the rest of the path.
type routePattern struct {
	method   string
	segments []string // "" stands for any one segment
	tail     bool     // the last segment is {name:path}: one or more segments
}

func parsePattern(spec string) (routePattern, bool) {
	method, path, found := strings.Cut(strings.TrimSpace(spec), " ")
	path = strings.TrimSpace(path)
	if !found || method == "" || !strings.HasPrefix(path, "/") {
		return routePattern{}, false
	}
	p := routePattern{method: strings.ToUpper(method)}
	trimmed := strings.Trim(path, "/")
	if trimmed == "" {
		return p, true
	}
	parts := strings.Split(trimmed, "/")
	for i, part := range parts {
		if strings.HasPrefix(part, "{") && strings.HasSuffix(part, "}") {
			name := part[1 : len(part)-1]
			if strings.HasSuffix(name, ":path") || strings.HasSuffix(name, ":.*") {
				if i != len(parts)-1 {
					return routePattern{}, false
				}
				p.tail = true
			}
			p.segments = append(p.segments, "")
			continue
		}
		p.segments = append(p.segments, part)
	}
	return p, true
}

func (p routePattern) matches(method string, segments []string) bool {
	if method == http.MethodHead {
		method = http.MethodGet
	}
	if p.method != method {
		return false
	}
	if p.tail {
		if len(segments) < len(p.segments) {
			return false
		}
	} else if len(segments) != len(p.segments) {
		return false
	}
	for i, want := range p.segments {
		if want != "" && want != segments[i] {
			return false
		}
		if want == "" && segments[i] == "" {
			return false
		}
	}
	return true
}

func (o *openRoutes) matches(method, path string) bool {
	o.mu.RLock()
	defer o.mu.RUnlock()
	if len(o.patterns) == 0 {
		return false
	}
	trimmed := strings.Trim(path, "/")
	var segments []string
	if trimmed != "" {
		segments = strings.Split(trimmed, "/")
	}
	for _, p := range o.patterns {
		if p.matches(method, segments) {
			return true
		}
	}
	return false
}

func (o *openRoutes) set(specs []string) {
	patterns := make([]routePattern, 0, len(specs))
	for _, spec := range specs {
		if p, ok := parsePattern(spec); ok {
			patterns = append(patterns, p)
		}
	}
	o.mu.Lock()
	o.patterns = patterns
	o.mu.Unlock()
}

func (o *openRoutes) load(client *http.Client, url string) error {
	reply, err := client.Get(url)
	if err != nil {
		return err
	}
	defer reply.Body.Close()
	if reply.StatusCode != http.StatusOK {
		return http.ErrNotSupported
	}
	var body struct {
		Routes []string `json:"routes"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(nil, reply.Body, 1<<20)).Decode(&body); err != nil {
		return err
	}
	o.set(body.Routes)
	return nil
}

// watch reads the list as soon as the instance answers, then again every few minutes, so a project updated to a newer image is followed
// without touching the edge. A list that cannot be read leaves the last good one in place.
func (o *openRoutes) watch(ctx context.Context, url string) {
	client := &http.Client{Timeout: 5 * time.Second}
	wait := 2 * time.Second
	for {
		if err := o.load(client, url); err == nil {
			wait = 2 * time.Minute
		} else if wait < time.Minute {
			wait *= 2
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(wait):
		}
	}
}
