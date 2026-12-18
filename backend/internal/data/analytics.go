package data

import (
	"context"
	"strconv"
	"strings"
	"time"

	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/article"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/project"
	"github.com/redis/go-redis/v9"
)

type analyticsRepo struct {
	data    *Data
	rdb     redis.UniversalClient
	limiter rateLimiter
}

func NewAnalyticsRepo(d *Data, rdb redis.UniversalClient) biz.AnalyticsRepo {
	return &analyticsRepo{data: d, rdb: rdb, limiter: rateLimiter{rdb: rdb, attempts: 120, window: time.Minute}}
}
func (r *analyticsRepo) Allow(ctx context.Context, key string) (bool, error) {
	return r.limiter.Allow(ctx, "analytics:"+key)
}
func (r *analyticsRepo) PublicTarget(ctx context.Context, kind, slug string) (bool, error) {
	if kind == "post" {
		return r.data.db.Article.Query().Where(article.SlugEQ(slug), article.StatusEQ(biz.ArticleStatusPublished)).Exist(ctx)
	}
	return r.data.db.Project.Query().Where(project.SlugEQ(slug), project.PublishedEQ(true)).Exist(ctx)
}

func analyticsKey(day string) string { return "analytics:{" + day + "}" }

func (r *analyticsRepo) Record(ctx context.Context, day string, e biz.AnalyticsEvent) error {
	const retention = 30 * 24 * time.Hour
	key := analyticsKey(day)
	pipe := r.rdb.TxPipeline()
	switch e.Event {
	case "view":
		pipe.HIncrBy(ctx, key, "page:"+e.Target, 1)
		pipe.HIncrBy(ctx, key, "source:"+e.Source, 1)
		pipe.PFAdd(ctx, key+":uv", e.Visitor)
		pipe.Expire(ctx, key+":uv", retention)
	case "click":
		pipe.HIncrBy(ctx, key, "target:"+e.Target, 1)
	case "search":
		pipe.HIncrBy(ctx, key, "topic:"+e.Target, 1)
	}
	pipe.Expire(ctx, key, retention)
	_, err := pipe.Exec(ctx)
	return err
}

func (r *analyticsRepo) Report(ctx context.Context, dates []string) (*biz.AnalyticsReport, error) {
	pipe := r.rdb.Pipeline()
	totals := make([]*redis.MapStringStringCmd, len(dates))
	visitors := make([]*redis.IntCmd, len(dates))
	for i, day := range dates {
		key := analyticsKey(day)
		totals[i] = pipe.HGetAll(ctx, key)
		visitors[i] = pipe.PFCount(ctx, key+":uv")
	}
	if _, err := pipe.Exec(ctx); err != nil {
		return nil, err
	}
	out := &biz.AnalyticsReport{Sources: map[string]int64{}, Pages: map[string]int64{}, Targets: map[string]int64{}, Topics: map[string]int64{}}
	for i, day := range dates {
		d := biz.AnalyticsDay{Date: day, UV: visitors[i].Val()}
		for field, raw := range totals[i].Val() {
			count, err := strconv.ParseInt(raw, 10, 64)
			if err != nil {
				return nil, err
			}
			group, key, _ := strings.Cut(field, ":")
			switch group {
			case "page":
				out.Pages[key] += count
				d.PV += count
			case "source":
				out.Sources[key] += count
			case "target":
				out.Targets[key] += count
				d.Clicks += count
			case "topic":
				out.Topics[key] += count
				d.Searches += count
			}
		}
		out.Days = append(out.Days, d)
	}
	return out, nil
}
