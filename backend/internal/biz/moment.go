package biz

import (
	"context"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/go-kratos/kratos/v3/errors"
	"github.com/google/uuid"
)

var (
	ErrMomentInvalid  = errors.BadRequest("MOMENT_INVALID_ARGUMENT", "invalid moment")
	ErrMomentNotFound = errors.NotFound("MOMENT_NOT_FOUND", "moment not found")
)

type Moment struct {
	ETag                                       string
	ID                                         uuid.UUID
	Content, LinkURL, ArticleSlug, ProjectSlug string
	Images                                     []string
	Published                                  bool
	CreatedAt, UpdatedAt                       time.Time
	PublishedAt                                *time.Time
}

type MomentCursor struct {
	Published time.Time
	ID        uuid.UUID
	Project   string
}

type MomentList struct {
	Before        *MomentCursor
	Offset, Limit int
	ProjectSlug   string
	Admin         bool
}
type MomentRepo interface {
	List(context.Context, MomentList) ([]*Moment, error)
	Save(context.Context, *Moment) (*Moment, error)
}
type MomentUsecase struct{ repo MomentRepo }

func NewMomentUsecase(repo MomentRepo) *MomentUsecase { return &MomentUsecase{repo: repo} }

func (uc *MomentUsecase) List(ctx context.Context, o MomentList) ([]*Moment, error) {
	if o.ProjectSlug != "" && !ValidSlug(o.ProjectSlug) {
		return nil, ErrMomentInvalid
	}
	return uc.repo.List(ctx, o)
}
func (uc *MomentUsecase) Save(ctx context.Context, m *Moment) (*Moment, error) {
	m.Content = strings.TrimSpace(m.Content)
	if m.Content == "" || utf8.RuneCountInString(m.Content) > 2000 || len(m.Images) > 9 ||
		(m.LinkURL != "" && (len(m.LinkURL) > maxProjectURLBytes || !validHTTPURL(m.LinkURL))) ||
		(m.ArticleSlug != "" && !ValidSlug(m.ArticleSlug)) || (m.ProjectSlug != "" && !ValidSlug(m.ProjectSlug)) {
		return nil, ErrMomentInvalid
	}
	for _, img := range m.Images {
		if img == "" || !ValidMediaURL(img) {
			return nil, ErrMomentInvalid
		}
	}
	return uc.repo.Save(ctx, m)
}
