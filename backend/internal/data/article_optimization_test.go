package data

import (
	"context"
	"errors"
	"fmt"
	"reflect"
	"testing"
	"time"

	"github.com/go-sql-driver/mysql"
	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent"
)

func TestEnsureTagsBatchDeduplicatesAndPreservesOrder(t *testing.T) {
	ctx := context.Background()
	repo, _ := newTestArticleRepo(t)

	first, err := repo.CreateArticle(ctx, &biz.Article{
		Slug:      "tag-seed",
		Title:     "Seed",
		ContentMD: "body",
		Tags:      []string{"go", "kratos"},
	})
	if err != nil {
		t.Fatalf("CreateArticle(seed): %v", err)
	}
	if !reflect.DeepEqual(first.Tags, []string{"go", "kratos"}) {
		t.Fatalf("seed tags = %v, want [go kratos]", first.Tags)
	}

	second, err := repo.CreateArticle(ctx, &biz.Article{
		Slug:      "tag-batch",
		Title:     "Batch",
		ContentMD: "body",
		Tags:      []string{"nuxt", "go", "nuxt", "redis", "kratos"},
	})
	if err != nil {
		t.Fatalf("CreateArticle(batch): %v", err)
	}
	want := []string{"nuxt", "go", "redis", "kratos"}
	if !reflect.DeepEqual(second.Tags, want) {
		t.Fatalf("batch tags = %v, want %v", second.Tags, want)
	}
}

func TestArticleUpdateAbortsAfterTagBulkDeadlock(t *testing.T) {
	ctx := context.Background()
	repo, db := newTestArticleRepo(t)
	created, err := repo.CreateArticle(ctx, &biz.Article{
		Slug: "tag-batch-deadlock", Title: "Original", ContentMD: "original body",
	})
	if err != nil {
		t.Fatal(err)
	}
	revisions, err := db.ArticleRevision.Query().Count(ctx)
	if err != nil {
		t.Fatal(err)
	}

	deadlock := &mysql.MySQLError{Number: 1213, Message: "injected tag batch deadlock"}
	tagWrites := 0
	db.Tag.Use(func(next ent.Mutator) ent.Mutator {
		return ent.MutateFunc(func(ctx context.Context, mutation ent.Mutation) (ent.Value, error) {
			tagWrites++
			if tagWrites == 1 {
				return nil, deadlock
			}
			return next.Mutate(ctx, mutation)
		})
	})
	patch := *created
	patch.Title, patch.ContentMD, patch.Tags = "Replacement", "replacement body", []string{"new-tag", "another-tag"}
	if _, err := repo.UpdateArticle(ctx, &patch); !errors.Is(err, deadlock) {
		t.Fatalf("UpdateArticle = %v, want the original deadlock error", err)
	}
	if tagWrites != 1 {
		t.Errorf("tag write attempts = %d, want only the failed batch", tagWrites)
	}
	current, err := repo.FindBySlug(ctx, created.Slug)
	if err != nil {
		t.Fatal(err)
	}
	if current.Title != created.Title || current.ContentMD != created.ContentMD || current.Version != created.Version || len(current.Tags) != 0 {
		t.Errorf("article changed after failed tag batch: %+v", current)
	}
	if count, err := db.ArticleRevision.Query().Count(ctx); err != nil || count != revisions {
		t.Errorf("revisions after failed tag batch = %d, %v, want %d", count, err, revisions)
	}
}

func TestArticleRepoReadsSeeWritesWithoutRedis(t *testing.T) {
	ctx := context.Background()
	repo, db := newTestArticleRepo(t)

	created, err := repo.CreateArticle(ctx, &biz.Article{
		Slug:      "cached-post",
		Title:     "Original Title",
		Summary:   "Original Summary",
		ContentMD: "body",
		Tags:      []string{"go"},
	})
	if err != nil {
		t.Fatalf("CreateArticle: %v", err)
	}
	now := time.Now().UTC().Truncate(time.Second)
	published, err := repo.UpdateArticle(ctx, &biz.Article{
		Slug:        created.Slug,
		Version:     created.Version,
		Title:       "Published V1",
		Summary:     "Summary V1",
		ContentMD:   "body v1",
		ContentHTML: "<p>body v1</p>",
		Tags:        []string{"go"},
		Status:      biz.ArticleStatusPublished,
		PublishedAt: &now,
	})
	if err != nil {
		t.Fatalf("UpdateArticle(publish): %v", err)
	}

	// Simulate a public read before a content-release command writes without Redis.
	if _, err := repo.FindBySlug(ctx, published.Slug); err != nil {
		t.Fatal(err)
	}
	if _, err := repo.ListArticles(ctx, biz.ListPublic()); err != nil {
		t.Fatal(err)
	}

	writer := NewArticleRepo(&Data{db: db}, nil)
	published.Title = "Published V2"
	published.ContentMD = "body v2"
	updated, err := writer.UpdateArticle(ctx, published)
	if err != nil {
		t.Fatalf("update without Redis: %v", err)
	}
	detail, err := repo.FindBySlug(ctx, published.Slug)
	if err != nil || detail.Version != updated.Version || detail.ContentMD != "body v2" {
		t.Fatalf("FindBySlug(after update) = %+v, %v", detail, err)
	}
	list, err := repo.ListArticles(ctx, biz.ListPublic())
	if err != nil || len(list) != 1 || list[0].Title != "Published V2" {
		t.Fatalf("ListArticles(after update) = %+v, %v", list, err)
	}

	if err := writer.DeleteArticle(ctx, published.Slug, updated.Version); err != nil {
		t.Fatalf("delete without Redis: %v", err)
	}
	if _, err := repo.FindBySlug(ctx, published.Slug); !biz.ErrArticleNotFound.Is(err) {
		t.Fatalf("FindBySlug(after delete) = %v, want not found", err)
	}
	list, err = repo.ListArticles(ctx, biz.ListPublic())
	if err != nil || len(list) != 0 {
		t.Fatalf("ListArticles(after delete) = %+v, %v", list, err)
	}
}

func TestArticleRepoCounterBurstLimit(t *testing.T) {
	ctx := context.Background()
	repo, _ := newTestArticleRepo(t)
	now := time.Now().UTC()

	totalSlugs := publicCounterBurstLimit + 5
	for i := 0; i < totalSlugs; i++ {
		slug := fmt.Sprintf("post-%d", i)
		c, err := repo.CreateArticle(ctx, &biz.Article{Slug: slug, Title: slug, ContentMD: "body"})
		if err != nil {
			t.Fatalf("CreateArticle(%s): %v", slug, err)
		}
		if _, err := repo.UpdateArticle(ctx, &biz.Article{
			Slug: slug, Version: c.Version, Title: slug, ContentMD: "body",
			Status: biz.ArticleStatusPublished, PublishedAt: &now,
		}); err != nil {
			t.Fatalf("Publish(%s): %v", slug, err)
		}
	}

	countedTotal := 0
	for i := 0; i < totalSlugs; i++ {
		_, counted, err := repo.IncrementView(ctx, fmt.Sprintf("post-%d", i), "flood-ip")
		if err != nil {
			t.Fatalf("IncrementView(%d): %v", i, err)
		}
		if counted {
			countedTotal++
		}
	}
	if countedTotal != publicCounterBurstLimit {
		t.Fatalf("countedTotal = %d, want capped at %d", countedTotal, publicCounterBurstLimit)
	}
}

func TestArticleCounterRepairsTTLAndDoesNotDedupRejectedRequest(t *testing.T) {
	ctx := context.Background()
	articleStore, db := newTestArticleRepo(t)
	rdb, redisServer := newTestRedis(t)
	repo := NewArticleRepo(&Data{db: db}, rdb)
	created, err := articleStore.CreateArticle(ctx, &biz.Article{
		Slug: "retry-after-throttle", Title: "Retry after throttle", ContentMD: "body",
	})
	if err != nil {
		t.Fatal(err)
	}
	clientKey := "client-with-old-quota"
	burstKey := counterBurstPrefix + clientKey
	if err := rdb.Set(ctx, burstKey, publicCounterBurstLimit, 0).Err(); err != nil {
		t.Fatal(err)
	}

	_, counted, err := repo.IncrementView(ctx, created.Slug, clientKey)
	if err != nil || counted {
		t.Fatalf("IncrementView(throttled) counted = %t, err = %v", counted, err)
	}
	if ttl := redisServer.TTL(burstKey); ttl != publicCounterBurstWindow {
		t.Errorf("burst TTL = %v, want %v", ttl, publicCounterBurstWindow)
	}
	if redisServer.Exists(viewDedupPrefix + created.Slug + ":" + clientKey) {
		t.Error("throttled request reserved a dedup entry")
	}

	redisServer.FastForward(publicCounterBurstWindow)
	count, counted, err := repo.IncrementView(ctx, created.Slug, clientKey)
	if err != nil || !counted || count != 1 {
		t.Fatalf("IncrementView(after window) = %d, %t, %v, want 1, true, nil", count, counted, err)
	}
}
