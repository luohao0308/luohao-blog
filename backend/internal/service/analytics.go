package service

import (
	"context"
	"sort"

	v1 "github.com/luohao0308/luohao-blog/backend/api/blog/v1"
	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"google.golang.org/protobuf/types/known/emptypb"
)

type AnalyticsService struct {
	v1.UnimplementedAnalyticsServiceServer
	uc *biz.AnalyticsUsecase
}

func NewAnalyticsService(uc *biz.AnalyticsUsecase) *AnalyticsService {
	return &AnalyticsService{uc: uc}
}
func (s *AnalyticsService) RecordEvent(ctx context.Context, req *v1.AnalyticsEvent) (*emptypb.Empty, error) {
	event := biz.AnalyticsEvent{Event: req.GetEvent(), Target: req.GetTarget(), Source: req.GetSource(), Visitor: req.GetVisitor()}
	if err := s.uc.Record(ctx, event, clientIP(ctx)); err != nil {
		return nil, err
	}
	return &emptypb.Empty{}, nil
}
func analyticsRanking(counts map[string]int64) []*v1.AnalyticsCount {
	out := make([]*v1.AnalyticsCount, 0, len(counts))
	for key, count := range counts {
		out = append(out, &v1.AnalyticsCount{Key: key, Count: count})
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Count == out[j].Count {
			return out[i].Key < out[j].Key
		}
		return out[i].Count > out[j].Count
	})
	return out
}
func (s *AnalyticsService) GetAnalytics(ctx context.Context, req *v1.AnalyticsRequest) (*v1.AnalyticsReport, error) {
	report, err := s.uc.Report(ctx, int(req.GetDays()))
	if err != nil {
		return nil, err
	}
	out := &v1.AnalyticsReport{Enabled: report.Enabled, Sources: analyticsRanking(report.Sources), Pages: analyticsRanking(report.Pages), Targets: analyticsRanking(report.Targets), Topics: analyticsRanking(report.Topics)}
	for _, d := range report.Days {
		out.Days = append(out.Days, &v1.AnalyticsDay{Date: d.Date, Pv: d.PV, Uv: d.UV, Clicks: d.Clicks, Searches: d.Searches})
	}
	return out, nil
}
