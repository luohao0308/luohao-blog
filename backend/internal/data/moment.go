package data

import (
	"context"
	"entgo.io/ent/dialect"
	"entgo.io/ent/dialect/sql"
	"slices"
	"time"

	"github.com/google/uuid"
	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/article"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/moment"
	"github.com/luohao0308/luohao-blog/backend/internal/data/ent/project"
)

type momentRepo struct{ db *ent.Client }

func NewMomentRepo(d *Data) biz.MomentRepo { return &momentRepo{db: d.db} }

func toMoment(row *ent.Moment) *biz.Moment {
	return &biz.Moment{ETag: editorETag(row.ID, row.Content, row.Images, row.LinkURL, row.ArticleSlug, row.ProjectSlug, row.Published), ID: row.ID, Content: row.Content, Images: row.Images, LinkURL: row.LinkURL, ArticleSlug: row.ArticleSlug, ProjectSlug: row.ProjectSlug, Published: row.Published, CreatedAt: row.CreatedAt, UpdatedAt: row.UpdatedAt, PublishedAt: row.PublishedAt}
}

func (r *momentRepo) List(ctx context.Context, o biz.MomentList) ([]*biz.Moment, error) {
	q := r.db.Moment.Query()
	if o.ProjectSlug != "" {
		q.Where(moment.ProjectSlugEQ(o.ProjectSlug))
	}
	if !o.Admin {
		q.Where(moment.PublishedEQ(true)).Order(ent.Desc(moment.FieldPublishedAt))
		if c := o.Before; c != nil {
			q.Where(moment.Or(moment.PublishedAtLT(c.Published), moment.And(moment.PublishedAtEQ(c.Published), moment.IDLT(c.ID))))
		}
	}
	rows, err := q.Order(ent.Desc(moment.FieldID)).Offset(o.Offset).Limit(o.Limit).All(ctx)
	if err != nil {
		return nil, err
	}
	var articles, projects []string
	out := make([]*biz.Moment, 0, len(rows))
	for _, row := range rows {
		out = append(out, toMoment(row))
		if row.ArticleSlug != "" {
			articles = append(articles, row.ArticleSlug)
		}
		if row.ProjectSlug != "" {
			projects = append(projects, row.ProjectSlug)
		}
	}
	if o.Admin {
		return out, nil
	}
	if len(articles) > 0 {
		articles, err = r.db.Article.Query().Where(article.SlugIn(articles...), article.StatusEQ(biz.ArticleStatusPublished)).Select(article.FieldSlug).Strings(ctx)
		if err != nil {
			return nil, err
		}
	}
	if len(projects) > 0 {
		projects, err = r.db.Project.Query().Where(project.SlugIn(projects...), project.PublishedEQ(true)).Select(project.FieldSlug).Strings(ctx)
		if err != nil {
			return nil, err
		}
	}
	if o.ProjectSlug != "" && !slices.Contains(projects, o.ProjectSlug) {
		return nil, nil
	}
	for _, item := range out {
		if !slices.Contains(articles, item.ArticleSlug) {
			item.ArticleSlug = ""
		}
		if !slices.Contains(projects, item.ProjectSlug) {
			item.ProjectSlug = ""
		}
	}
	return out, nil
}
func (r *momentRepo) Save(ctx context.Context, m *biz.Moment) (*biz.Moment, error) {
	images := append([]string{}, m.Images...)
	if m.ID == uuid.Nil {
		create := r.db.Moment.Create().SetContent(m.Content).SetImages(images).SetLinkURL(m.LinkURL).SetArticleSlug(m.ArticleSlug).SetProjectSlug(m.ProjectSlug).SetPublished(m.Published)
		if m.Published {
			create.SetPublishedAt(time.Now().UTC())
		}
		row, err := create.Save(ctx)
		if err != nil {
			return nil, err
		}
		return toMoment(row), nil
	}
	tx, err := r.db.Tx(ctx)
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()
	current, err := tx.Moment.Query().Where(moment.IDEQ(m.ID), func(s *sql.Selector) {
		if s.Dialect() == dialect.MySQL {
			s.ForUpdate()
		}
	}).Only(ctx)
	if ent.IsNotFound(err) {
		return nil, biz.ErrMomentNotFound
	}
	if err != nil {
		return nil, err
	}
	if m.ETag != toMoment(current).ETag {
		return nil, errEditorConflict
	}
	update := tx.Moment.UpdateOneID(m.ID).SetContent(m.Content).SetImages(images).SetLinkURL(m.LinkURL).SetArticleSlug(m.ArticleSlug).SetProjectSlug(m.ProjectSlug).SetPublished(m.Published)
	if !m.Published {
		update.ClearPublishedAt()
	} else if !current.Published {
		update.SetPublishedAt(time.Now().UTC())
	}
	row, err := update.Save(ctx)
	if err != nil {
		return nil, err
	}
	return toMoment(row), tx.Commit()
}
