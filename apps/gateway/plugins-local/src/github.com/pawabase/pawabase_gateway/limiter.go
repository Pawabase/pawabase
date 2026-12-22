package pawabase_gateway

import (
	"sync"
	"time"
)

type bucket struct {
	tokens float64
	last   time.Time
}

// limiter is a token bucket per key, kept in memory on this node only.
type limiter struct {
	mu    sync.Mutex
	items map[string]*bucket
	purge time.Time
}

func newLimiter() *limiter {
	return &limiter{items: map[string]*bucket{}}
}

// allow takes one token. perMinute 0 means unlimited. It returns whether the request may pass, the tokens left
// and how long to wait when it may not.
func (l *limiter) allow(key string, perMinute int, now time.Time) (bool, int, time.Duration) {
	if perMinute <= 0 {
		return true, -1, 0
	}
	rate := float64(perMinute) / 60.0
	capacity := float64(perMinute) / 6.0
	if capacity < 10 {
		capacity = 10
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	if now.Sub(l.purge) > time.Minute {
		for k, b := range l.items {
			if now.Sub(b.last) > 10*time.Minute {
				delete(l.items, k)
			}
		}
		l.purge = now
	}
	b, ok := l.items[key]
	if !ok {
		b = &bucket{tokens: capacity, last: now}
		l.items[key] = b
	}
	b.tokens += now.Sub(b.last).Seconds() * rate
	if b.tokens > capacity {
		b.tokens = capacity
	}
	b.last = now
	if b.tokens < 1 {
		wait := time.Duration((1 - b.tokens) / rate * float64(time.Second))
		return false, 0, wait
	}
	b.tokens--
	return true, int(b.tokens), 0
}
