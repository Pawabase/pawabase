package pawabase_gateway

import "testing"

func TestOpenRoutesMatching(t *testing.T) {
	o := &openRoutes{}
	o.set([]string{
		"GET /storage/v1/share/{token}",
		"GET /storage/v1/files/{bucket}/{key:path}",
		"POST /auth/v1/links/recovery",
		"GET /docs/v1",
		"GET /healthz/{service}",
		"nonsense",
	})
	cases := []struct {
		method, path string
		want         bool
	}{
		{"GET", "/storage/v1/share/abc", true},
		{"HEAD", "/storage/v1/share/abc", true},
		{"POST", "/storage/v1/share/abc", false},
		{"GET", "/storage/v1/share/abc/extra", false},
		{"GET", "/storage/v1/share", false},
		{"GET", "/storage/v1/files/b/a/b/c.png", true},
		{"GET", "/storage/v1/files/b", false},
		{"PUT", "/storage/v1/files/b/k", false},
		{"POST", "/auth/v1/links/recovery", true},
		{"GET", "/auth/v1/links/recovery", false},
		{"GET", "/docs/v1", true},
		{"GET", "/docs/v1/", true},
		{"GET", "/docs/v1x", false},
		{"GET", "/healthz/tablo", true},
		{"GET", "/auth/v1/settings", false},
	}
	for _, c := range cases {
		if got := o.matches(c.method, c.path); got != c.want {
			t.Errorf("%s %s = %v, want %v", c.method, c.path, got, c.want)
		}
	}
}

func TestOpenRoutesStartClosed(t *testing.T) {
	if (&openRoutes{}).matches("GET", "/storage/v1/share/x") {
		t.Fatal("nothing is open before the list is read")
	}
}
