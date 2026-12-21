// Package engine implements a multi-connection HTTP Range downloader with
// work-stealing, slow-connection watchdog, hierarchical speed limiting,
// durable .part + .state.json resume, and strict post-download verification.
package engine

import (
	"context"
	"sync"
	"time"
)

// Limiter is a thread-safe token-bucket byte rate limiter supporting dynamic
// limit changes. A limit <= 0 disables throttling.
type Limiter struct {
	mu       sync.Mutex
	limit    float64 // bytes per second; 0 means unlimited
	burst    float64
	tokens   float64
	lastTime time.Time
}

// NewLimiter creates a byte-rate limiter capped at bytesPerSec (<= 0 means unlimited).
func NewLimiter(bytesPerSec int64) *Limiter {
	l := &Limiter{
		lastTime: time.Now(),
	}
	l.SetLimit(bytesPerSec)
	return l
}

// SetLimit dynamically updates the rate limit in bytes per second (<= 0 for unlimited).
func (l *Limiter) SetLimit(bytesPerSec int64) {
	if l == nil {
		return
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	now := time.Now()
	l.refillLocked(now)
	if bytesPerSec <= 0 {
		l.limit = 0
		l.burst = 0
		l.tokens = 0
		l.lastTime = now
		return
	}
	l.limit = float64(bytesPerSec)
	// Allow up to 1 second burst (minimum 32 KiB) so normal reads don't stall on small chunks.
	burst := l.limit
	if burst < 32*1024 {
		burst = 32 * 1024
	}
	l.burst = burst
	if l.tokens > l.burst {
		l.tokens = l.burst
	}
	if l.tokens == 0 {
		l.tokens = l.burst / 4
	}
	l.lastTime = now
}

// Limit returns the configured limit in bytes per second (0 = unlimited).
func (l *Limiter) Limit() int64 {
	if l == nil {
		return 0
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	return int64(l.limit)
}

func (l *Limiter) refillLocked(now time.Time) {
	if l.limit <= 0 {
		return
	}
	elapsed := now.Sub(l.lastTime).Seconds()
	if elapsed > 0 {
		l.tokens += elapsed * l.limit
		if l.tokens > l.burst {
			l.tokens = l.burst
		}
		l.lastTime = now
	}
}

// Wait blocks until n bytes are permitted or ctx is cancelled.
func (l *Limiter) Wait(ctx context.Context, n int) error {
	if l == nil || n <= 0 {
		return nil
	}
	remaining := float64(n)
	for remaining > 0 {
		l.mu.Lock()
		if l.limit <= 0 {
			l.mu.Unlock()
			return nil
		}
		now := time.Now()
		l.refillLocked(now)

		take := remaining
		if take > l.burst {
			take = l.burst
		}
		if l.tokens >= take {
			l.tokens -= take
			remaining -= take
			l.mu.Unlock()
			continue
		}
		deficit := take - l.tokens
		l.tokens = 0
		remaining -= take
		waitDur := time.Duration(deficit / l.limit * float64(time.Second))
		l.mu.Unlock()

		if waitDur <= 0 {
			continue
		}
		timer := time.NewTimer(waitDur)
		select {
		case <-ctx.Done():
			timer.Stop()
			return ctx.Err()
		case <-timer.C:
		}
	}
	return nil
}

// CompositeLimiter enforces multiple limiters (e.g., per-task and global).
type CompositeLimiter struct {
	limiters []*Limiter
}

// NewCompositeLimiter combines non-nil limiters.
func NewCompositeLimiter(limiters ...*Limiter) *CompositeLimiter {
	out := make([]*Limiter, 0, len(limiters))
	for _, l := range limiters {
		if l != nil {
			out = append(out, l)
		}
	}
	return &CompositeLimiter{limiters: out}
}

// Wait enforces every underlying limiter in order.
func (c *CompositeLimiter) Wait(ctx context.Context, n int) error {
	if c == nil || n <= 0 {
		return nil
	}
	for _, l := range c.limiters {
		if err := l.Wait(ctx, n); err != nil {
			return err
		}
	}
	return nil
}
