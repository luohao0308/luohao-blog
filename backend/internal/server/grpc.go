package server

import (
	v1 "github.com/luohao0308/luohao-blog/backend/api/blog/v1"
	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/conf"
	"github.com/luohao0308/luohao-blog/backend/internal/service"

	"github.com/go-kratos/kratos/v3/middleware/recovery"
	"github.com/go-kratos/kratos/v3/transport/grpc"
)

// NewGRPCServer new an gRPC server.
func NewGRPCServer(c *conf.Server, issuer biz.TokenIssuer, authz biz.Authorizer, article *service.ArticleService, category *service.CategoryService, project *service.ProjectService, about *service.AboutService, moments *service.MomentService, analytics *service.AnalyticsService, collection *service.CollectionService, auth *service.AuthService, media *service.MediaService, comment *service.CommentService, subscriber *service.SubscriberService, search *service.ArticleSearchService, chat *service.ChatService, official *service.OfficialAccountService) *grpc.Server {
	var opts = []grpc.ServerOption{
		grpc.Middleware(
			Metrics(),
			recovery.Recovery(),
			AuthJWT(issuer),
			Authorize(authz),
		),
	}
	if c.Grpc.Network != "" {
		opts = append(opts, grpc.Network(c.Grpc.Network))
	}
	if c.Grpc.Addr != "" {
		opts = append(opts, grpc.Address(c.Grpc.Addr))
	}
	if c.Grpc.Timeout != nil {
		opts = append(opts, grpc.Timeout(c.Grpc.Timeout.AsDuration()))
	}
	srv := grpc.NewServer(opts...)
	v1.RegisterArticleServiceServer(srv, article)
	v1.RegisterCategoryServiceServer(srv, category)
	v1.RegisterProjectServiceServer(srv, project)
	v1.RegisterAboutServiceServer(srv, about)
	v1.RegisterMomentServiceServer(srv, moments)
	v1.RegisterAnalyticsServiceServer(srv, analytics)
	v1.RegisterCollectionServiceServer(srv, collection)
	v1.RegisterSubscriberServiceServer(srv, subscriber)
	v1.RegisterAuthServiceServer(srv, auth)
	v1.RegisterMediaServiceServer(srv, media)
	v1.RegisterCommentServiceServer(srv, comment)
	v1.RegisterMiniCommentServiceServer(srv, comment)
	v1.RegisterArticleSearchServiceServer(srv, search)
	v1.RegisterChatServiceServer(srv, chat)
	v1.RegisterOfficialAccountServiceServer(srv, official)
	return srv
}
