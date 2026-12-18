package biz

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/go-kratos/kratos/v3/errors"
)

type AnalyticsEvent struct{ Event, Target, Source, Visitor string }
type AnalyticsDay struct {
	Date                     string
	PV, UV, Clicks, Searches int64
}
type AnalyticsReport struct {
	Enabled                         bool
	Days                            []AnalyticsDay
	Sources, Pages, Targets, Topics map[string]int64
}

type AnalyticsRepo interface {
	Allow(context.Context, string) (bool, error)
	PublicTarget(context.Context, string, string) (bool, error)
	Record(context.Context, string, AnalyticsEvent) error
	Report(context.Context, []string) (*AnalyticsReport, error)
}

type AnalyticsUsecase struct {
	repo    AnalyticsRepo
	enabled bool
	now     func() time.Time
	salt    [32]byte
}

var (
	analyticsZone           = time.FixedZone("Asia/Shanghai", 8*60*60)
	analyticsVisitor        = regexp.MustCompile("^[0-9a-f]{32}$")
	errAnalyticsInvalid     = errors.BadRequest("ANALYTICS_INVALID", "invalid analytics request")
	errAnalyticsBusy        = errors.New(429, "ANALYTICS_LIMIT", "too many events")
	errAnalyticsUnavailable = errors.ServiceUnavailable("ANALYTICS_UNAVAILABLE", "analytics temporarily unavailable")
)

func NewAnalyticsUsecase(repo AnalyticsRepo) *AnalyticsUsecase {
	uc := &AnalyticsUsecase{repo: repo, enabled: os.Getenv("BLOG_ANALYTICS_ENABLED") == "true", now: time.Now}
	_, _ = rand.Read(uc.salt[:])
	return uc
}

func (e AnalyticsEvent) valid() bool {
	if !analyticsVisitor.MatchString(e.Visitor) || !slices.Contains([]string{"direct", "internal", "github", "bilibili", "douyin", "wechat", "xiaohongshu", "search", "other"}, e.Source) {
		return false
	}
	switch e.Event {
	case "view":
		if kind, slug, detail := strings.Cut(e.Target, ":"); detail {
			return (kind == "post" || kind == "project") && ValidSlug(slug)
		}
		return slices.Contains([]string{"home", "posts", "projects", "about", "moments", "series", "other"}, e.Target)
	case "click":
		return slices.Contains([]string{"github", "mail", "demo", "live", "social", "other"}, e.Target)
	case "search":
		return slices.Contains([]string{"ai", "agent", "go", "python", "database", "frontend", "other"}, e.Target)
	}
	return false
}

func (uc *AnalyticsUsecase) Record(ctx context.Context, e AnalyticsEvent, ip string) error {
	if !uc.enabled {
		return nil
	}
	if !e.valid() {
		return errAnalyticsInvalid
	}
	// Only a short-lived, per-process pseudonym is used for the throttle.
	h := hmac.New(sha256.New, uc.salt[:])
	h.Write([]byte(ip))
	allowed, err := uc.repo.Allow(ctx, hex.EncodeToString(h.Sum(nil)))
	if err != nil {
		return errAnalyticsUnavailable
	}
	if !allowed {
		return errAnalyticsBusy
	}
	if kind, slug, detail := strings.Cut(e.Target, ":"); detail {
		public, err := uc.repo.PublicTarget(ctx, kind, slug)
		if err != nil {
			return errAnalyticsUnavailable
		}
		if !public {
			return nil
		}
	}
	day := uc.now().In(analyticsZone).Format(time.DateOnly)
	// No client identifier is forwarded to Redis, including command traces.
	digest := sha256.Sum256([]byte(day + ":" + e.Visitor))
	e.Visitor = hex.EncodeToString(digest[:])
	if err := uc.repo.Record(ctx, day, e); err != nil {
		return errAnalyticsUnavailable
	}
	return nil
}

func (uc *AnalyticsUsecase) Report(ctx context.Context, days int) (*AnalyticsReport, error) {
	if days == 0 {
		days = 7
	}
	if days != 7 && days != 30 {
		return nil, errAnalyticsInvalid
	}
	if !uc.enabled {
		return &AnalyticsReport{}, nil
	}
	today := uc.now().In(analyticsZone)
	dates := make([]string, days)
	for i := range dates {
		dates[i] = today.AddDate(0, 0, i-days+1).Format(time.DateOnly)
	}
	report, err := uc.repo.Report(ctx, dates)
	if err != nil {
		return nil, errAnalyticsUnavailable
	}
	report.Enabled = true
	return report, nil
}
