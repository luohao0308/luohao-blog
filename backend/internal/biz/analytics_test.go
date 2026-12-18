package biz

import (
	"context"
	"strings"
	"testing"
	"time"
)

type analyticsProbe struct {
	key   string
	day   string
	event AnalyticsEvent
}

func (p *analyticsProbe) Allow(_ context.Context, key string) (bool, error) {
	p.key = key
	return true, nil
}
func (p *analyticsProbe) PublicTarget(context.Context, string, string) (bool, error) {
	return true, nil
}
func (p *analyticsProbe) Record(_ context.Context, day string, e AnalyticsEvent) error {
	p.day = day
	p.event = e
	return nil
}
func (p *analyticsProbe) Report(_ context.Context, dates []string) (*AnalyticsReport, error) {
	r := &AnalyticsReport{}
	for _, d := range dates {
		r.Days = append(r.Days, AnalyticsDay{Date: d})
	}
	return r, nil
}
func TestAnalyticsPrivacyAndDateBoundary(t *testing.T) {
	t.Setenv("BLOG_ANALYTICS_ENABLED", "")
	ctx := context.Background()
	p := new(analyticsProbe)
	uc := NewAnalyticsUsecase(p)
	event := AnalyticsEvent{Event: "view", Target: "home", Source: "github", Visitor: strings.Repeat("a", 32)}
	const ip = "192.0.2.4"
	if err := uc.Record(ctx, event, ip); err != nil || p.key != "" || p.day != "" {
		t.Fatal("disabled collector touched storage")
	}
	if r, err := uc.Report(ctx, 7); err != nil || r.Enabled || len(r.Days) != 0 {
		t.Fatal(r, err)
	}
	t.Setenv("BLOG_ANALYTICS_ENABLED", "true")
	uc = NewAnalyticsUsecase(p)
	now := time.Date(2026, 12, 31, 15, 59, 59, 0, time.UTC)
	uc.now = func() time.Time { return now }
	if err := uc.Record(ctx, event, ip); err != nil || p.day != "2026-12-31" || p.key == "" || strings.Contains(p.key, ip) || p.event.Visitor == event.Visitor {
		t.Fatal("unexpected persisted identity or date")
	}
	prev := p.event.Visitor
	now = now.Add(time.Second)
	if err := uc.Record(ctx, event, ip); err != nil || p.day != "2027-01-01" || p.event.Visitor == prev {
		t.Fatal("daily pseudonym did not rotate")
	}
	r, err := uc.Report(ctx, 30)
	if err != nil || len(r.Days) != 30 || r.Days[0].Date != "2026-12-03" || r.Days[29].Date != p.day {
		t.Fatal(r, err)
	}
	for _, change := range []func(*AnalyticsEvent){
		func(e *AnalyticsEvent) { e.Event = "secret" },
		func(e *AnalyticsEvent) { e.Source = "https://example.org/" },
		func(e *AnalyticsEvent) { e.Target = "post:hidden?raw" },
		func(e *AnalyticsEvent) { e.Event = "search"; e.Target = "personal query" },
		func(e *AnalyticsEvent) { e.Event = "click"; e.Target = "https://example.org/" },
		func(e *AnalyticsEvent) { e.Visitor = strings.Repeat("0", 33) },
	} {
		invalid := event
		change(&invalid)
		if err := uc.Record(ctx, invalid, ip); err != errAnalyticsInvalid {
			t.Fatal("invalid event accepted")
		}
	}
}
