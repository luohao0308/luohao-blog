package data

import (
	"context"
	"errors"
	"time"

	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/conf"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/article"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/category"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/tag"

	"entgo.io/ent/dialect/sql"
	"github.com/go-kratos/aip-go/ents"
	"github.com/go-sql-driver/mysql"
	"github.com/redis/go-redis/v9"
)

// viewDedupPrefix namespaces the per-client view dedup keys; viewDedupWindow
// is how long a (slug, client) pair stays counted after its first view.
const (
	viewDedupPrefix          = "blog:view:"
	likeDedupPrefix          = "blog:like:"
	counterBurstPrefix       = "blog:ratelimit:counter:"
	viewDedupWindow          = 24 * time.Hour
	publicCounterBurstWindow = time.Minute
	publicCounterBurstLimit  = 60
)

// toBiz converts a persisted article, its tag rows and its optional category
// row into the domain representation. The status column is bound to
// biz.ArticleStatus, so it carries over as-is.
func toBiz(po *ent.Article, tagNames []string, cat *ent.Category) *biz.Article {
	if po == nil {
		return nil
	}
	out := &biz.Article{
		ID:          po.ID,
		Slug:        po.Slug,
		Title:       po.Title,
		Summary:     po.Summary,
		ContentMD:   po.ContentMd,
		ContentHTML: po.ContentHTML,
		Tags:        tagNames,
		Status:      po.Status,
		PublishedAt: po.PublishedAt,
		CreatedAt:   po.CreatedAt,
		UpdatedAt:   po.UpdatedAt,
		ViewCount:   po.ViewCount,
		LikeCount:   po.LikeCount,
		Version:     po.Version,
		CoverURL:    po.CoverURL,
		Featured:    po.Featured,
	}
	if cat != nil {
		out.CategorySlug = cat.Slug
		out.CategoryName = cat.Name
	}
	return out
}

type articleRepo struct {
	data *Data
	rdb  redis.UniversalClient
}

// NewArticleRepo creates a new ArticleRepo instance.
func NewArticleRepo(data *Data, rdb redis.UniversalClient) biz.ArticleRepo {
	return &articleRepo{data: data, rdb: rdb}
}

// NewArticlePublicationRepo exposes the atomic article + outgoing-task write
// boundary without widening ArticleRepo's existing contract.
func NewArticlePublicationRepo(data *Data, rdb redis.UniversalClient) biz.ArticlePublicationRepo {
	return &articleRepo{data: data, rdb: rdb}
}

// tagNamesOf collects the names of eagerly loaded tag rows.
func tagNamesOf(po *ent.Article) []string {
	names := make([]string, 0, len(po.Edges.Tags))
	for _, t := range po.Edges.Tags {
		names = append(names, t.Name)
	}
	return names
}

// tagNamesOfRows is the row-slice variant used by write responses: ent write
// results do not carry edges, so the names come from the ensured tag rows.
func tagNamesOfRows(tags []*ent.Tag) []string {
	names := make([]string, 0, len(tags))
	for _, t := range tags {
		names = append(names, t.Name)
	}
	return names
}

// ensureTags resolves tag names to rows in batch (eliminating N+1 queries
// inside article write transactions), deduplicating duplicates while
// preserving first-seen order.
func ensureTags(ctx context.Context, client *ent.Client, names []string) ([]*ent.Tag, error) {
	if len(names) == 0 {
		return nil, nil
	}
	unique := make([]string, 0, len(names))
	seen := make(map[string]struct{}, len(names))
	for _, name := range names {
		if _, ok := seen[name]; ok {
			continue
		}
		seen[name] = struct{}{}
		unique = append(unique, name)
	}
	existing, err := client.Tag.Query().
		Where(tag.NameIn(unique...)).
		All(ctx)
	if err != nil {
		return nil, err
	}
	byName := make(map[string]*ent.Tag, len(unique))
	for _, po := range existing {
		byName[po.Name] = po
	}
	var missing []*ent.TagCreate
	for _, name := range unique {
		if _, ok := byName[name]; !ok {
			missing = append(missing, client.Tag.Create().SetName(name))
		}
	}
	if len(missing) > 0 {
		created, bulkErr := client.Tag.CreateBulk(missing...).Save(ctx)
		if bulkErr == nil {
			for _, po := range created {
				byName[po.Name] = po
			}
		} else {
			const mysqlDuplicateKey = 1062
			var mysqlErr *mysql.MySQLError
			if !errors.As(bulkErr, &mysqlErr) || mysqlErr.Number != mysqlDuplicateKey {
				return nil, bulkErr
			}
			// A duplicate rolls back only the statement. A locking read can
			// see the winning tag even under MySQL's repeatable-read snapshot.
			for _, name := range unique {
				if _, ok := byName[name]; ok {
					continue
				}
				po, qErr := client.Tag.Query().Where(tag.NameEQ(name)).ForShare().Only(ctx)
				if ent.IsNotFound(qErr) {
					po, qErr = client.Tag.Create().SetName(name).Save(ctx)
				}
				if qErr != nil {
					return nil, qErr
				}
				byName[name] = po
			}
		}
	}
	tags := make([]*ent.Tag, 0, len(unique))
	for _, name := range unique {
		tags = append(tags, byName[name])
	}
	return tags, nil
}

// ensureCategory resolves a category slug to its row. An empty slug means
// uncategorized; an unknown slug is a client-facing NOT_FOUND so a bad
// category reference never silently drops.
func ensureCategory(ctx context.Context, client *ent.Client, slug string) (*ent.Category, error) {
	if slug == "" {
		return nil, nil
	}
	po, err := client.Category.Query().
		Where(category.SlugEQ(slug)).
		Only(ctx)
	if err != nil {
		if ent.IsNotFound(err) {
			return nil, biz.ErrCategoryNotFound
		}
		return nil, err
	}
	return po, nil
}

func (r *articleRepo) FindBySlug(ctx context.Context, slug string) (*biz.Article, error) {
	po, err := r.data.db.Article.Query().
		Where(article.SlugEQ(slug), article.StatusNEQ(biz.ArticleStatusDeleted)).
		WithTags().
		WithCategory().
		Only(ctx)
	if err != nil {
		if ent.IsNotFound(err) {
			return nil, biz.ErrArticleNotFound
		}
		return nil, err
	}
	return toBiz(po, tagNamesOf(po), po.Edges.Category), nil
}

func (r *articleRepo) ListArticles(ctx context.Context, opts ...biz.ListOption) ([]*biz.Article, error) {
	options := biz.ListOptions{Limit: 20}
	for _, opt := range opts {
		opt(&options)
	}
	if options.Offset < 0 || options.Limit <= 0 {
		return nil, biz.ErrArticleInvalidArgument
	}
	if err := validateStatusFilter(options.Filter); err != nil {
		return nil, err
	}
	if err := validateTagFilter(options.Filter); err != nil {
		return nil, err
	}
	catFilters, err := extractCategoryFilter(options.Filter)
	if err != nil {
		return nil, err
	}
	slugs := make([]string, 0, len(catFilters))
	for _, f := range catFilters {
		slugs = append(slugs, f.slug)
	}
	catIDs, err := categoryIDsBySlugs(ctx, r.data.db, slugs)
	if err != nil {
		return nil, err
	}
	// Offset pagination needs a total order, so id is always appended as the
	// last sort key; UUIDv7 ids are time-ordered, which keeps unpaged queries
	// stable.
	query := r.data.db.Article.Query().
		Where(article.StatusNEQ(biz.ArticleStatusDeleted)).
		Where(ents.ApplyFilter(options.Filter, ents.WithFilterResolver(func(sel *sql.Selector, c ents.Comparison) (*sql.Predicate, bool, error) {
			if c.Field == "tag" {
				return tagFilterPredicate(sel, c)
			}
			if c.Field == "category" {
				return categoryFilterPredicate(sel, c, catIDs)
			}
			return articleFilterResolver(sel, c)
		})))
	if options.Public {
		query = query.Where(article.StatusEQ(biz.ArticleStatusPublished))
	}
	pos, err := query.
		Order(ents.ApplyOrderBy(options.OrderBy), article.ByID()).
		Offset(options.Offset).
		Limit(options.Limit).
		WithTags().
		WithCategory().
		All(ctx)
	if err != nil {
		return nil, err
	}
	articles := make([]*biz.Article, 0, len(pos))
	for _, po := range pos {
		articles = append(articles, toBiz(po, tagNamesOf(po), po.Edges.Category))
	}
	return articles, nil
}

func (r *articleRepo) CreateArticle(ctx context.Context, a *biz.Article) (*biz.Article, error) {
	tx, e := r.data.db.Tx(ctx)
	if e != nil {
		return nil, e
	}
	out, e := createArticle(ctx, tx.Client(), a)
	if e != nil {
		_ = tx.Rollback()
		return nil, e
	}
	if e = tx.Commit(); e != nil {
		return nil, e
	}
	return out, nil
}

func createArticle(ctx context.Context, client *ent.Client, a *biz.Article) (*biz.Article, error) {
	tags, err := ensureTags(ctx, client, a.Tags)
	if err != nil {
		return nil, err
	}
	cat, err := ensureCategory(ctx, client, a.CategorySlug)
	if err != nil {
		return nil, err
	}
	creator := client.Article.Create().
		SetSlug(a.Slug).
		SetTitle(a.Title).
		SetSummary(a.Summary).
		SetContentMd(a.ContentMD).
		SetContentHTML(a.ContentHTML).
		SetCoverURL(a.CoverURL).
		SetFeatured(a.Featured).
		SetStatus(biz.ArticleStatusDraft)
	if len(tags) > 0 {
		creator = creator.AddTags(tags...)
	}
	if cat != nil {
		creator = creator.SetCategoryID(cat.ID)
	}
	po, err := creator.Save(ctx)
	if err != nil {
		if ent.IsConstraintError(err) {
			return nil, biz.ErrArticleSlugConflict
		}
		return nil, err
	}
	after, err := loadRevisionArticle(ctx, client, po.ID)
	if err != nil {
		return nil, err
	}
	if err = preserveRevision(ctx, client, nil, after, "create"); err != nil {
		return nil, err
	}
	return toBiz(po, tagNamesOfRows(tags), cat), nil
}

func (r *articleRepo) UpdateArticle(ctx context.Context, a *biz.Article) (*biz.Article, error) {
	tx, err := r.data.db.Tx(ctx)
	if err != nil {
		return nil, err
	}
	updated, err := updateArticle(ctx, tx.Client(), a)
	if err != nil {
		_ = tx.Rollback()
		return nil, err
	}
	if err = tx.Commit(); err != nil {
		return nil, err
	}
	return updated, nil
}

// updateArticle is shared by the ordinary write and the atomic publication
// boundary, ensuring they apply identical article, tag and category changes.
func updateArticle(ctx context.Context, client *ent.Client, a *biz.Article) (*biz.Article, error) {
	return updateArticleWithAction(ctx, client, a, "update")
}

func updateArticleWithAction(ctx context.Context, client *ent.Client, a *biz.Article, action string) (*biz.Article, error) {
	if a.Version == 0 {
		return nil, biz.ErrArticleVersionRequired
	}
	// status moves through this path (draft <-> published); DELETED only
	// happens through DeleteArticle, and every path hides deleted rows.
	current, err := client.Article.Query().
		Where(article.SlugEQ(a.Slug), article.StatusNEQ(biz.ArticleStatusDeleted)).
		WithTags().WithCategory().Only(ctx)
	if err != nil {
		if ent.IsNotFound(err) {
			return nil, biz.ErrArticleNotFound
		}
		return nil, err
	}
	// Ent's edge updater may expand WHERE into an ID list. Claim the row using
	// a scalar-only conditional UPDATE first; this lock lasts through the transaction.
	affected, err := client.Article.Update().Where(article.IDEQ(current.ID), article.VersionEQ(a.Version), article.StatusNEQ(biz.ArticleStatusDeleted)).AddVersion(1).Save(ctx)
	if err != nil {
		return nil, err
	}
	if affected != 1 {
		return nil, biz.ErrArticleVersionConflict
	}
	tags, err := ensureTags(ctx, client, a.Tags)
	if err != nil {
		return nil, err
	}
	cat, err := ensureCategory(ctx, client, a.CategorySlug)
	if err != nil {
		return nil, err
	}
	updater := client.Article.UpdateOneID(current.ID).
		SetTitle(a.Title).
		SetSummary(a.Summary).
		SetContentMd(a.ContentMD).
		SetContentHTML(a.ContentHTML).
		SetCoverURL(a.CoverURL).
		SetFeatured(a.Featured).
		SetStatus(a.Status).
		ClearTags()
	if a.PublishedAt != nil {
		updater = updater.SetPublishedAt(*a.PublishedAt)
	} else {
		updater = updater.ClearPublishedAt()
	}
	if len(tags) > 0 {
		updater = updater.AddTags(tags...)
	}
	// The service layer merges the field-mask patch before converting, so an
	// empty CategorySlug here genuinely means "uncategorized".
	if cat != nil {
		updater = updater.SetCategoryID(cat.ID)
	} else {
		updater = updater.ClearCategory()
	}
	po, err := updater.Save(ctx)
	if err != nil {
		return nil, err
	}
	after, err := loadRevisionArticle(ctx, client, po.ID)
	if err != nil {
		return nil, err
	}
	if err = preserveRevision(ctx, client, current, after, action); err != nil {
		return nil, err
	}
	return toBiz(po, tagNamesOfRows(tags), cat), nil
}

// UpdateArticleAndEnqueue commits the source article and its immutable WeChat
// snapshot in one database transaction. A task validation/insert failure rolls
// the article write back, so publication intent cannot be lost.
func (r *articleRepo) UpdateArticleAndEnqueue(ctx context.Context, a *biz.Article, task *biz.WechatSyncTask) (*biz.Article, error) {
	tx, err := r.data.db.Tx(ctx)
	if err != nil {
		return nil, err
	}
	updated, err := updateArticle(ctx, tx.Client(), a)
	if err != nil {
		_ = tx.Rollback()
		return nil, err
	}
	if err := enqueueWechatSyncTask(ctx, tx.Client(), task); err != nil {
		_ = tx.Rollback()
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	return updated, nil
}

// DeleteArticle soft-deletes an article by flipping its status to deleted.
// The row is kept so it stays auditable, and every read path filters it out.
func (r *articleRepo) DeleteArticle(ctx context.Context, slug string, expectedVersion uint64) error {
	if expectedVersion == 0 {
		return biz.ErrArticleVersionRequired
	}
	tx, e := r.data.db.Tx(ctx)
	if e != nil {
		return e
	}
	defer func() { _ = tx.Rollback() }()
	before, e := tx.Article.Query().Where(article.SlugEQ(slug), article.StatusNEQ(biz.ArticleStatusDeleted)).WithTags().WithCategory().Only(ctx)
	if ent.IsNotFound(e) {
		return biz.ErrArticleNotFound
	}
	if e != nil {
		return e
	}
	n, e := tx.Article.Update().Where(article.IDEQ(before.ID), article.VersionEQ(expectedVersion), article.StatusNEQ(biz.ArticleStatusDeleted)).AddVersion(1).SetStatus(biz.ArticleStatusDeleted).Save(ctx)
	if e != nil {
		return e
	}
	if n != 1 {
		return biz.ErrArticleVersionConflict
	}
	after, e := loadRevisionArticle(ctx, tx.Client(), before.ID)
	if e != nil {
		return e
	}
	if e = preserveRevision(ctx, tx.Client(), before, after, "delete"); e != nil {
		return e
	}
	if e = tx.Commit(); e != nil {
		return e
	}
	return nil
}

// Admit the request and record dedup in one operation. A rejected request
// leaves no dedup entry, and persisted quota keys without a TTL are repaired.
var admitArticleCounter = redis.NewScript(`
if redis.call('EXISTS', KEYS[1]) == 1 then
    return 0
end
if KEYS[2] then
    local count = redis.call('INCR', KEYS[2])
    if redis.call('TTL', KEYS[2]) == -1 then
        redis.call('EXPIRE', KEYS[2], ARGV[2])
    end
    if count > tonumber(ARGV[3]) then
        return 0
    end
end
redis.call('SET', KEYS[1], '1', 'EX', ARGV[1])
return 1
`)

func (r *articleRepo) counterAllowed(ctx context.Context, prefix, slug, clientKey string) bool {
	if r.rdb == nil {
		return true
	}
	keys := []string{prefix + slug + ":" + clientKey}
	if clientKey != "" {
		keys = append(keys, counterBurstPrefix+clientKey)
	}
	admitted, err := admitArticleCounter.Run(ctx, r.rdb, keys,
		int(viewDedupWindow/time.Second), int(publicCounterBurstWindow/time.Second), publicCounterBurstLimit,
	).Int()
	// Keep the counters available if Redis is temporarily unavailable.
	return err != nil || admitted == 1
}

func (r *articleRepo) readViewCount(ctx context.Context, slug string) (uint64, error) {
	po, err := r.data.db.Article.Query().
		Where(article.SlugEQ(slug)).
		Select(article.FieldViewCount).
		Only(ctx)
	if err != nil {
		return 0, err
	}
	return po.ViewCount, nil
}

func (r *articleRepo) readLikeCount(ctx context.Context, slug string) (uint64, error) {
	po, err := r.data.db.Article.Query().
		Where(article.SlugEQ(slug)).
		Select(article.FieldLikeCount).
		Only(ctx)
	if err != nil {
		return 0, err
	}
	return po.LikeCount, nil
}

// IncrementView adds one view unless clientKey already counted inside the
// dedup window or exceeded the per-client burst guard. Scalar column projection
// avoids re-hydrating content_md/content_html blobs on every view ping.
func (r *articleRepo) IncrementView(ctx context.Context, slug, clientKey string) (uint64, bool, error) {
	if !r.counterAllowed(ctx, viewDedupPrefix, slug, clientKey) {
		count, err := r.readViewCount(ctx, slug)
		if err != nil {
			return 0, false, err
		}
		return count, false, nil
	}
	affected, err := r.data.db.Article.Update().
		Where(article.SlugEQ(slug), article.StatusNEQ(biz.ArticleStatusDeleted)).
		AddViewCount(1).
		Save(ctx)
	if err != nil {
		return 0, false, err
	}
	if affected == 0 {
		return 0, false, biz.ErrArticleNotFound
	}
	count, err := r.readViewCount(ctx, slug)
	if err != nil {
		return 0, false, err
	}
	return count, true, nil
}

// IncrementLike mirrors IncrementView for the public like counter.
func (r *articleRepo) IncrementLike(ctx context.Context, slug, clientKey string) (uint64, bool, error) {
	if !r.counterAllowed(ctx, likeDedupPrefix, slug, clientKey) {
		count, err := r.readLikeCount(ctx, slug)
		if err != nil {
			return 0, false, err
		}
		return count, false, nil
	}
	affected, err := r.data.db.Article.Update().
		Where(article.SlugEQ(slug), article.StatusNEQ(biz.ArticleStatusDeleted)).
		AddLikeCount(1).
		Save(ctx)
	if err != nil {
		return 0, false, err
	}
	if affected == 0 {
		return 0, false, biz.ErrArticleNotFound
	}
	count, err := r.readLikeCount(ctx, slug)
	if err != nil {
		return 0, false, err
	}
	return count, true, nil
}

// NewSearchRateLimiter builds the public-search throttler from the auth
// config, applying the same defaults pattern as the other limiters. Search
// gets a generous budget (browsing readers never hit it) because the goal is
// bounding scripted ES hammering, not gating normal use.
func NewSearchRateLimiter(rdb redis.UniversalClient, a *conf.Auth) biz.SearchRateLimiter {
	attempts := a.GetRateLimit().GetSearchAttempts()
	if attempts <= 0 {
		attempts = biz.DefaultSearchAttempts
	}
	window := a.GetRateLimit().GetSearchWindow().AsDuration()
	if window <= 0 {
		window = biz.DefaultSearchWindow
	}
	return &rateLimiter{rdb: rdb, attempts: attempts, window: window}
}
