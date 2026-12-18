package data

import (
	"context"
	"testing"

	v1 "github.com/luohao0308/luohao-blog/backend/api/blog/v1"
	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/service"
)

func TestPublicMomentCursorAfterUnpublish(t *testing.T) {
	ctx := context.Background()
	_, _, d := newTestRepo(t)
	s := service.NewMomentService(biz.NewMomentUsecase(NewMomentRepo(d)))
	saved := map[string]*v1.Moment{}
	for _, body := range []string{"first", "second"} {
		m, err := s.CreateMoment(ctx, &v1.CreateMomentRequest{Moment: &v1.Moment{Published: true, Content: body}})
		if err != nil {
			t.Fatal(err)
		}
		saved[m.Id] = m
	}
	page, err := s.ListMoments(ctx, &v1.ListMomentsRequest{PageSize: 1})
	if err != nil || len(page.Moments) != 1 || page.NextPageToken == "" {
		t.Fatal(page, err)
	}
	current := saved[page.Moments[0].Id]
	current.Published = false
	if _, err = s.UpdateMoment(ctx, &v1.UpdateMomentRequest{Moment: current}); err != nil {
		t.Fatal(err)
	}
	next, err := s.ListMoments(ctx, &v1.ListMomentsRequest{PageSize: 1, PageToken: page.NextPageToken})
	if err != nil || len(next.Moments) != 1 || next.Moments[0].Id == current.Id {
		t.Fatal("missing next item", next, err)
	}
	if _, err = s.ListMoments(ctx, &v1.ListMomentsRequest{ProjectSlug: "other", PageToken: page.NextPageToken}); err == nil {
		t.Fatal("cursor reused for different filter")
	}
}
