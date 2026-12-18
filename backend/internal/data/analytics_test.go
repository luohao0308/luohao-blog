package data

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/luohao0308/luohao-blog/backend/internal/biz"
)

func TestAnalyticsDedupRateLimitAndExpiry(t *testing.T) {
	t.Setenv("BLOG_ANALYTICS_ENABLED", "true")
	ctx := context.Background()
	rdb, mr := newTestRedis(t)
	repo := NewAnalyticsRepo(nil, rdb)
	uc := biz.NewAnalyticsUsecase(repo)
	visitor := strings.Repeat("b", 32)
	const ip = "192.0.2.1"
	e := biz.AnalyticsEvent{Visitor: visitor, Event: "view", Source: "direct", Target: "home"}
	for i := 0; i < 120; i++ {
		if err := uc.Record(ctx, e, ip); err != nil {
			t.Fatal(err)
		}
	}
	if err := uc.Record(ctx, e, ip); err == nil {
		t.Fatal("rate limit")
	}
	e.Visitor = strings.Repeat("f", 32)
	if err := uc.Record(ctx, e, "192.0.2.2"); err != nil {
		t.Fatal(err)
	}
	report, err := uc.Report(ctx, 7)
	if err != nil || report.Days[6].PV != 121 || report.Days[6].UV != 2 {
		t.Fatal(report, err)
	}
	for _, key := range mr.Keys() {
		if strings.Contains(key, ip) || strings.Contains(key, visitor) || mr.TTL(key) <= 0 {
			t.Fatal("privacy or expiration error")
		}
	}
	mr.FastForward(30*24*time.Hour + time.Second)
	if len(mr.Keys()) != 0 {
		t.Fatal("expired analytics retained")
	}
}
