package data

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/conf"
)

const (
	wechatAPIBaseURL      = "https://api.weixin.qq.com"
	wechatRequestTimeout  = 15 * time.Second
	maxWechatResponseSize = 1 << 20
	maxArticleContentSize = 1 << 20
	maxArticleImageSize   = 1 << 20
)

type officialAccountPublisher struct {
	appID               string
	appSecret           string
	siteURL             string
	defaultThumbMediaID string
	author              string
	mode                string
	allowedImages       []allowedImageSource
	baseURL             string
	httpClient          *http.Client
	imageClient         *http.Client
	now                 func() time.Time
	lookupIP            func(context.Context, string) ([]net.IP, error)

	tokenMu      sync.Mutex
	accessToken  string
	tokenExpires time.Time
}

type allowedImageSource struct {
	scheme string
	host   string
}

// NewOfficialAccountPublisher builds the official-account client. Disabled or
// absent configuration is intentionally represented by a nil publisher.
func NewOfficialAccountPublisher(c *conf.Bootstrap) (biz.WechatPublisher, error) {
	if c == nil || c.GetOfficialAccount() == nil || !c.GetOfficialAccount().GetEnabled() {
		return nil, nil
	}
	cfg := c.GetOfficialAccount()
	if len(cfg.GetDefaultThumbMediaId()) > 255 || len(cfg.GetAuthor()) > 255 {
		return nil, errors.New("official account cover ID and author must be at most 255 bytes")
	}
	if strings.TrimSpace(cfg.GetAppId()) == "" || strings.TrimSpace(cfg.GetAppSecret()) == "" {
		return nil, errors.New("official account app_id and app_secret are required")
	}
	if strings.TrimSpace(cfg.GetDefaultThumbMediaId()) == "" {
		return nil, errors.New("official account default_thumb_media_id is required")
	}
	if strings.TrimSpace(cfg.GetSiteUrl()) == "" {
		return nil, errors.New("official account site_url is required")
	}
	mode := strings.ToLower(strings.TrimSpace(cfg.GetMode()))
	if mode == "" {
		mode = "draft"
	}
	if mode != "draft" && mode != "publish" && mode != "mass" {
		return nil, errors.New("official account mode must be draft, publish, or mass")
	}

	lookup := func(ctx context.Context, host string) ([]net.IP, error) {
		return net.DefaultResolver.LookupIP(ctx, "ip", host)
	}
	allowed, siteURL, err := buildImageAllowlist(cfg.GetSiteUrl(), cfg.GetImageHosts())
	if err != nil {
		return nil, err
	}
	p := &officialAccountPublisher{
		appID:               strings.TrimSpace(cfg.GetAppId()),
		appSecret:           strings.TrimSpace(cfg.GetAppSecret()),
		siteURL:             siteURL,
		defaultThumbMediaID: strings.TrimSpace(cfg.GetDefaultThumbMediaId()),
		author:              strings.TrimSpace(cfg.GetAuthor()),
		mode:                mode,
		allowedImages:       allowed,
		baseURL:             wechatAPIBaseURL,
		httpClient:          &http.Client{Timeout: wechatRequestTimeout},
		now:                 time.Now,
		lookupIP:            lookup,
	}
	p.imageClient = newSafeImageClient(wechatRequestTimeout, lookup)
	return p, nil
}

func (p *officialAccountPublisher) CreateDraft(ctx context.Context, article biz.WechatArticle) (string, error) {
	if strings.TrimSpace(article.Title) == "" {
		return "", localRemoteError("title_required")
	}
	if utf8.RuneCountInString(article.Title) > 32 {
		return "", localRemoteError("title_too_long")
	}
	if len(article.ContentHTML) >= maxArticleContentSize {
		return "", localRemoteError("content_too_large")
	}
	thumb := strings.TrimSpace(article.ThumbMediaID)
	if thumb == "" {
		thumb = p.defaultThumbMediaID
	}
	if thumb == "" {
		return "", localRemoteError("cover_required")
	}
	content, err := p.prepareContent(ctx, article.ContentHTML)
	if err != nil {
		return "", err
	}
	if len(content) >= maxArticleContentSize {
		return "", localRemoteError("content_too_large")
	}
	author := strings.TrimSpace(article.Author)
	if author == "" {
		author = p.author
	}
	sourceURL := strings.TrimSpace(article.SourceURL)
	if sourceURL == "" {
		sourceURL = p.siteURL
	}
	payload := map[string]any{"articles": []map[string]any{{
		"article_type":          "news",
		"title":                 article.Title,
		"content":               content,
		"thumb_media_id":        thumb,
		"author":                author,
		"digest":                article.Summary,
		"content_source_url":    sourceURL,
		"need_open_comment":     0,
		"only_fans_can_comment": 0,
	}}}
	var out struct {
		wechatEnvelope
		MediaID string `json:"media_id"`
	}
	if err := p.writeJSON(ctx, "/cgi-bin/draft/add", payload, &out); err != nil {
		return "", err
	}
	if out.ErrCode != 0 {
		return "", p.apiError(out.ErrCode)
	}
	if out.MediaID == "" {
		return "", unknownWriteError()
	}
	return out.MediaID, nil
}

func (p *officialAccountPublisher) Submit(ctx context.Context, draftID, mode, clientmsgid string) (string, error) {
	draftID = strings.TrimSpace(draftID)
	if draftID == "" {
		return "", errors.New("official account draft id is required")
	}
	mode = strings.ToLower(strings.TrimSpace(mode))
	if mode == "" {
		mode = p.mode
	}
	if mode == "draft" {
		return draftID, nil
	}
	if mode == "publish" {
		var out struct {
			wechatEnvelope
			PublishID string `json:"publish_id"`
		}
		if err := p.writeJSON(ctx, "/cgi-bin/freepublish/submit", map[string]string{"media_id": draftID}, &out); err != nil {
			return "", err
		}
		if out.ErrCode != 0 {
			return "", p.apiError(out.ErrCode)
		}
		if out.PublishID == "" {
			return "", unknownWriteError()
		}
		return out.PublishID, nil
	}
	if mode != "mass" {
		return "", errors.New("official account submit mode must be draft, publish, or mass")
	}
	clientmsgid = stableClientMessageID(clientmsgid, draftID)
	payload := map[string]any{
		"filter":              map[string]bool{"is_to_all": true},
		"mpnews":              map[string]string{"media_id": draftID},
		"msgtype":             "mpnews",
		"clientmsgid":         clientmsgid,
		"send_ignore_reprint": 0,
	}
	var out struct {
		wechatEnvelope
		MessageID json.RawMessage `json:"msg_id"`
	}
	if err := p.writeJSON(ctx, "/cgi-bin/message/mass/sendall", payload, &out); err != nil {
		return "", err
	}
	messageID := rawID(out.MessageID)
	if out.ErrCode == 45065 && messageID != "" {
		return messageID, nil
	}
	if out.ErrCode != 0 {
		return "", p.apiError(out.ErrCode)
	}
	if messageID == "" {
		return "", unknownWriteError()
	}
	return messageID, nil
}

func stableClientMessageID(candidate, draftID string) string {
	candidate = strings.TrimSpace(candidate)
	if candidate != "" && len(candidate) <= 32 {
		return candidate
	}
	sum := sha256.Sum256([]byte(candidate + "\x00" + draftID))
	return hex.EncodeToString(sum[:16])
}

func rawID(raw json.RawMessage) string {
	if len(raw) == 0 || bytes.Equal(raw, []byte("null")) {
		return ""
	}
	var text string
	if json.Unmarshal(raw, &text) == nil {
		return text
	}
	var number json.Number
	if json.Unmarshal(raw, &number) == nil {
		return number.String()
	}
	return ""
}

func (p *officialAccountPublisher) Status(ctx context.Context, remoteID, mode string) (*biz.WechatPublishResult, error) {
	remoteID = strings.TrimSpace(remoteID)
	if remoteID == "" {
		return nil, errors.New("official account remote id is required")
	}
	mode = strings.ToLower(strings.TrimSpace(mode))
	if mode == "" {
		mode = p.mode
	}
	if mode == "draft" {
		return &biz.WechatPublishResult{Succeeded: true}, nil
	}
	if mode == "publish" {
		var out struct {
			wechatEnvelope
			PublishStatus *int `json:"publish_status"`
			ArticleDetail struct {
				Items []struct {
					ArticleURL string `json:"article_url"`
				} `json:"item"`
			} `json:"article_detail"`
		}
		if err := p.readAPIJSON(ctx, "/cgi-bin/freepublish/get", map[string]string{"publish_id": remoteID}, &out); err != nil {
			return nil, err
		}
		if out.ErrCode != 0 {
			return nil, p.apiError(out.ErrCode)
		}
		if out.PublishStatus == nil {
			return nil, &biz.WechatRemoteError{Code: "invalid_response"}
		}
		result := &biz.WechatPublishResult{}
		switch *out.PublishStatus {
		case 0:
			result.Succeeded = true
			if len(out.ArticleDetail.Items) > 0 {
				result.ArticleURL = out.ArticleDetail.Items[0].ArticleURL
			}
		case 1:
			result.Pending = true
		default:
			result.ErrorCode = "publish_status_" + strconv.Itoa(*out.PublishStatus)
		}
		return result, nil
	}
	if mode != "mass" {
		return nil, errors.New("official account status mode must be draft, publish, or mass")
	}
	var out struct {
		wechatEnvelope
		MessageStatus string `json:"msg_status"`
	}
	if err := p.readAPIJSON(ctx, "/cgi-bin/message/mass/get", map[string]string{"msg_id": remoteID}, &out); err != nil {
		return nil, err
	}
	if out.ErrCode != 0 {
		return nil, p.apiError(out.ErrCode)
	}
	if out.MessageStatus == "" {
		return nil, &biz.WechatRemoteError{Code: "invalid_response"}
	}
	result := &biz.WechatPublishResult{}
	switch out.MessageStatus {
	case "SEND_SUCCESS":
		result.Succeeded = true
	case "SENDING":
		result.Pending = true
	case "SEND_FAIL", "DELETE":
		result.ErrorCode = strings.ToLower(out.MessageStatus)
	default:
		result.ErrorCode = "unknown_mass_status"
	}
	return result, nil
}
