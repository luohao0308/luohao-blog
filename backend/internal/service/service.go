package service

import "github.com/google/wire"

// ProviderSet is service providers.
var ProviderSet = wire.NewSet(NewOfficialAccountService, NewArticleService, NewCategoryService, NewProjectService, NewAboutService, NewMomentService, NewAnalyticsService, NewCollectionService, NewCommentServiceWithMini, NewSubscriberService, NewAuthServiceWithEmail, NewUserService, NewMediaService, NewArticleSearchService, NewChatService)
