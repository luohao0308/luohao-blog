package service

import (
	"context"
	"encoding/base64"
	"encoding/json"

	"github.com/google/uuid"
	v1 "github.com/luohao0308/luohao-blog/backend/api/blog/v1"
	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"go.einride.tech/aip/pagination"
	"google.golang.org/protobuf/types/known/timestamppb"
)

type MomentService struct {
	v1.UnimplementedMomentServiceServer
	uc *biz.MomentUsecase
}

func NewMomentService(uc *biz.MomentUsecase) *MomentService { return &MomentService{uc: uc} }
func (s *MomentService) ListMoments(ctx context.Context, r *v1.ListMomentsRequest) (*v1.MomentSet, error) {
	return s.list(ctx, r, false)
}
func (s *MomentService) ListAdminMoments(ctx context.Context, r *v1.ListMomentsRequest) (*v1.MomentSet, error) {
	return s.list(ctx, r, true)
}
func (s *MomentService) list(ctx context.Context, r *v1.ListMomentsRequest, admin bool) (*v1.MomentSet, error) {
	opts := biz.MomentList{ProjectSlug: r.ProjectSlug, Admin: admin}
	var nextAdmin func() string
	if admin {
		token, err := pagination.ParsePageToken(r)
		if err != nil {
			return nil, invalidListArgument(err)
		}
		if !pageOffsetWithinWindow(token.Offset) {
			return nil, invalidListArgument(errPageOffsetOutOfRange)
		}
		opts.Offset = int(token.Offset)
		nextAdmin = func() string { return token.Next(r).String() }
	} else if r.PageToken != "" {
		if len(r.PageToken) > 512 {
			return nil, biz.ErrMomentInvalid
		}
		raw, err := base64.RawURLEncoding.DecodeString(r.PageToken)
		var cursor biz.MomentCursor
		if err != nil || json.Unmarshal(raw, &cursor) != nil || cursor.Project != r.ProjectSlug || cursor.Published.IsZero() || cursor.ID == uuid.Nil {
			return nil, biz.ErrMomentInvalid
		}
		opts.Before = &cursor
	}
	if r.PageSize <= 0 {
		r.PageSize = defaultPageSize
	}
	clampPageSize(&r.PageSize)
	opts.Limit = int(r.PageSize) + 1
	items, err := s.uc.List(ctx, opts)
	if err != nil {
		return nil, err
	}
	result := &v1.MomentSet{}
	if len(items) > int(r.PageSize) {
		items = items[:r.PageSize]
		if admin {
			result.NextPageToken = nextAdmin()
		} else {
			last := items[len(items)-1]
			if last.PublishedAt == nil {
				return nil, biz.ErrMomentInvalid
			}
			raw, err := json.Marshal(biz.MomentCursor{Published: *last.PublishedAt, ID: last.ID, Project: r.ProjectSlug})
			if err != nil {
				return nil, err
			}
			result.NextPageToken = base64.RawURLEncoding.EncodeToString(raw)
		}
	}
	for _, item := range items {
		reply := momentReply(item)
		if !admin {
			reply.Etag = ""
		}
		result.Moments = append(result.Moments, reply)
	}
	return result, nil
}
func (s *MomentService) CreateMoment(ctx context.Context, r *v1.CreateMomentRequest) (*v1.Moment, error) {
	return s.save(ctx, r.GetMoment(), uuid.Nil)
}
func (s *MomentService) UpdateMoment(ctx context.Context, r *v1.UpdateMomentRequest) (*v1.Moment, error) {
	id, err := uuid.Parse(r.GetMoment().GetId())
	if err != nil || id == uuid.Nil {
		return nil, biz.ErrMomentInvalid
	}
	return s.save(ctx, r.GetMoment(), id)
}
func (s *MomentService) save(ctx context.Context, in *v1.Moment, id uuid.UUID) (*v1.Moment, error) {
	if in == nil {
		return nil, biz.ErrMomentInvalid
	}
	item, err := s.uc.Save(ctx, &biz.Moment{ETag: in.GetEtag(), ID: id, Content: in.Content, Images: in.Images, LinkURL: in.LinkUrl, ArticleSlug: in.ArticleSlug, ProjectSlug: in.ProjectSlug, Published: in.Published})
	if err != nil {
		return nil, err
	}
	return momentReply(item), nil
}
func momentReply(m *biz.Moment) *v1.Moment {
	out := &v1.Moment{Etag: m.ETag, Id: m.ID.String(), Content: m.Content, Images: m.Images, LinkUrl: m.LinkURL, ArticleSlug: m.ArticleSlug, ProjectSlug: m.ProjectSlug, Published: m.Published, CreatedAt: timestamppb.New(m.CreatedAt), UpdatedAt: timestamppb.New(m.UpdatedAt)}
	if m.PublishedAt != nil {
		out.PublishedAt = timestamppb.New(*m.PublishedAt)
	}
	return out
}
