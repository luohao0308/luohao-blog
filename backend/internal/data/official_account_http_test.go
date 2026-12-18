package data

import (
	"bytes"
	"context"
	"encoding/json"
	"github.com/luohao0308/luohao-blog/backend/internal/biz"
	"github.com/luohao0308/luohao-blog/backend/internal/conf"
	blogserver "github.com/luohao0308/luohao-blog/backend/internal/server"
	"github.com/luohao0308/luohao-blog/backend/internal/service"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"
)

// Real HTTP auth + SQLite outbox + worker + local fake WeChat API.
func TestOfficialAccountHTTPLifecycle(t *testing.T) {
	t.Setenv("BLOG_ANALYTICS_ENABLED", "true")
	ctx := context.Background()
	repo, db := newTestArticleRepo(t)
	d := &Data{db: db}
	rdb, _ := newTestRedis(t)
	users := biz.NewUserUsecase(NewUserRepo(d))
	if _, err := users.CreateAuthor(ctx, "author@example.com", "longenough1", "测试站长"); err != nil {
		t.Fatal(err)
	}
	if _, err := users.CreateAccount(ctx, "reader@example.com", "longenough1", "测试读者", biz.UserRoleReader); err != nil {
		t.Fatal(err)
	}
	apiCalls := map[string]int{}
	remote := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		apiCalls[r.URL.Path]++
		var response string
		switch r.URL.Path {
		case "/cgi-bin/stable_token":
			response = `{"access_token":"fixture-token","expires_in":7200}`
		case "/cgi-bin/draft/add":
			response = `{"media_id":"fixture-draft"}`
		case "/cgi-bin/freepublish/submit":
			response = `{"publish_id":"fixture-publish","errcode":0}`
		case "/cgi-bin/freepublish/get":
			response = `{"publish_status":0,"article_detail":{"item":[{"article_url":"https://mp.weixin.qq.com/s/fixture"}]}}`
		default:
			t.Errorf("unexpected fake remote path %s", r.URL.Path)
			w.WriteHeader(404)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, response)
	}))
	defer remote.Close()
	settings := biz.WechatSyncSettings{Enabled: true, Configured: true, Mode: "publish", SiteURL: "https://blog.example.com", ThumbMediaID: "cover", AccountID: "makerhao1", AccountFingerprint: "fixture-account", AccountName: "makerhao"}
	syncUC := biz.NewWechatSyncUsecase(NewWechatSyncRepo(d), repo, testOfficialAccountPublisher(remote), settings)
	articles := biz.NewArticleUsecaseWithWechat(repo, nil, syncUC, nil)
	projectUC := biz.NewProjectUsecase(NewProjectRepo(d))
	for _, p := range []*biz.Project{
		{Slug: "luohao-blog", Name: "luohao-blog", Summary: "本站：Go + Kratos 后端、Nuxt 4 SSR 前端的全栈个人站", Description: "单体仓库全栈项目", Stack: []string{"Go", "Kratos", "Nuxt 4"}, Role: "独立设计与开发", RepoURL: "https://github.com/luohao0308/luohao-blog", Emoji: "🛠️", Year: "2026", Featured: true, Published: true, Sort: 10},
		{Slug: "dev-workflow", Name: "dev-workflow", Summary: "可分发的 AI 协作开发流程", Description: "项目画像、契约治理与交付门禁", Stack: []string{"Bash", "Python"}, Role: "作者与维护者", RepoURL: "https://github.com/luohao0308/dev-workflow", Emoji: "⚙️", Year: "2026", Featured: true, Published: true, Sort: 20},
		{Slug: "job-application-workbench", Name: "job-application-workbench", Summary: "求职投递工作台", Description: "岗位聚合、匹配度排序与投递状态管理", Stack: []string{"Vue 3", "Node.js"}, Role: "独立开发", Emoji: "📋", Year: "2025", Published: true, Sort: 30},
	} {
		if _, err := projectUC.Create(ctx, p); err != nil {
			t.Fatal(err)
		}
	}
	aboutSeed := &biz.About{
		Headline: "全栈工程师 · Go / Vue 双栈 · AI Agent 工程实践者。", Intro: "相信工程治理和自动化流程是个人开发者的杠杆。",
		Skills:              []biz.AboutSkillGroup{{Group: "后端", Items: []string{"Go", "Kratos"}}, {Group: "前端", Items: []string{"Vue 3", "Nuxt 4"}}},
		Timeline:            []biz.AboutTimelineEntry{{Year: "2026", Text: "搭建 luohao-blog：全栈个人站 + AI 交付治理实践场，所有迭代过程写成文章。"}},
		Contacts:            []biz.AboutContact{{Label: "GitHub", Href: "https://github.com/luohao0308", Text: "github.com/luohao0308"}, {Label: "邮箱", Href: "mailto:2429260713@qq.com", Text: "2429260713@qq.com"}},
		RepresentativeLinks: []biz.AboutLink{{Label: "luohao-blog", Href: "https://github.com/luohao0308/luohao-blog"}},
	}
	aboutUC := biz.NewAboutUsecase(NewAboutRepo(d))
	if _, err := aboutUC.Update(ctx, aboutSeed); err != nil {
		t.Fatal(err)
	}
	config := jwtTestConfig("wechat-fixture-only-signing-key", time.Hour)
	issuer, err := NewTokenIssuer(config)
	if err != nil {
		t.Fatal(err)
	}
	authz, err := NewAuthorizer()
	if err != nil {
		t.Fatal(err)
	}
	auth := biz.NewAuthUsecase(users, NewSessionRepo(rdb), issuer, NewRateLimiter(rdb, config), NewRegisterRateLimiter(rdb, config), time.Hour)
	commentUC := biz.NewCommentUsecase(NewCommentRepo(d), articles, users, NewCommentRateLimiter(rdb, config), NewCommentModerationPolicy(config))
	uploadsDir := t.TempDir()
	mediaStore, err := NewMediaStore(&conf.Data{UploadsDir: uploadsDir})
	if err != nil {
		t.Fatal(err)
	}
	srv, err := blogserver.NewHTTPServer(&conf.Server{Http: &conf.Server_HTTP{}}, issuer, authz,
		service.NewArticleService(articles), service.NewCategoryService(biz.NewCategoryUsecase(NewCategoryRepo(d))),
		service.NewProjectService(projectUC), service.NewAboutService(aboutUC), service.NewMomentService(biz.NewMomentUsecase(NewMomentRepo(d))), service.NewAnalyticsService(biz.NewAnalyticsUsecase(NewAnalyticsRepo(d, rdb))),
		service.NewCollectionService(biz.NewCollectionUsecase(NewCollectionRepo(d))),
		service.NewAuthService(auth, nil, config), service.NewUserService(users, nil), service.NewMediaService(biz.NewMediaUsecase(mediaStore)), service.NewCommentService(commentUC),
		service.NewSubscriberService(nil), service.NewArticleSearchService(articles, nil), service.NewChatService(biz.NewChatUsecase(nil, creatorTestLLM{}, nil)), service.NewOfficialAccountService(syncUC))
	if err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(srv)
	defer server.Close()
	request := func(method, path, token string, body any, want int) map[string]any {
		t.Helper()
		var data []byte
		if body != nil {
			data, err = json.Marshal(body)
			if err != nil {
				t.Fatal(err)
			}
		}
		req, e := http.NewRequest(method, server.URL+path, bytes.NewReader(data))
		if e != nil {
			t.Fatal(e)
		}
		req.Header.Set("Content-Type", "application/json")
		if token != "" {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		res, e := server.Client().Do(req)
		if e != nil {
			t.Fatal(e)
		}
		defer func() { _ = res.Body.Close() }()
		raw, e := io.ReadAll(res.Body)
		if e != nil {
			t.Fatal(e)
		}
		if res.StatusCode != want {
			t.Fatalf("%s %s: %d want %d: %s", method, path, res.StatusCode, want, raw)
		}
		out := map[string]any{}
		if e = json.Unmarshal(raw, &out); e != nil {
			t.Fatal(e)
		}
		return out
	}
	login := func(email string) string {
		reply := request("POST", "/v1/auth/login", "", map[string]string{"email": email, "password": "longenough1"}, 200)
		return reply["access_token"].(string)
	}
	admin, reader := login("author@example.com"), login("reader@example.com")
	t.Run("creator draft", func(t *testing.T) {
		const path = "/v1/admin/creator/draft"
		input := map[string]string{"title": "并发", "notes": "测试", "platform": "B站"}
		request("POST", path, "", input, 401)
		request("POST", path, reader, input, 403)
		if reply := request("POST", path, admin, input, 200); reply["draft"] != "示例草稿" {
			t.Fatal("unexpected reply")
		}
		request("POST", path, admin, map[string]string{"title": "a", "notes": " ", "platform": "b"}, 400)
	})
	t.Run("analytics", func(t *testing.T) {
		const dashboard = "/v1/admin/analytics"
		request("GET", dashboard, "", nil, 401)
		request("GET", dashboard, reader, nil, 403)
		request("GET", dashboard+"?days=1", admin, nil, 400)
		record := func(event, target string) {
			request("POST", "/v1/analytics/events", "", map[string]string{"event": event, "source": "github", "target": target, "visitor": "0123456789abcdef0123456789abcdef"}, 200)
		}
		record("view", "project:luohao-blog")
		record("view", "project:missing")
		record("view", "post:missing")
		record("click", "demo")
		record("search", "agent")
		report := request("GET", dashboard+"?days=7", admin, nil, 200)
		days := report["days"].([]any)
		if report["enabled"] != true || len(days) != 7 {
			t.Fatal(report)
		}
		for _, field := range []string{"pv", "uv", "clicks", "searches"} {
			if days[6].(map[string]any)[field] != "1" {
				t.Fatal(report)
			}
		}
		for group, key := range map[string]string{"sources": "github", "pages": "project:luohao-blog", "targets": "demo", "topics": "agent"} {
			rows := report[group].([]any)
			if len(rows) != 1 || rows[0].(map[string]any)["key"] != key {
				t.Fatal(report)
			}
		}
	})
	mediaDir := filepath.Join(uploadsDir, mediaDirName)
	mediaFiles := func() int {
		files, readErr := os.ReadDir(mediaDir)
		if readErr != nil {
			t.Fatal(readErr)
		}
		return len(files)
	}
	png := []byte{0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n', 0, 0, 0, 0}
	request("POST", "/v1/admin/media/images", "", map[string]any{"data": png}, http.StatusUnauthorized)
	request("POST", "/v1/admin/media/images", reader, map[string]any{"data": png}, http.StatusForbidden)
	if got := mediaFiles(); got != 0 {
		t.Fatalf("unauthorized media uploads wrote %d file(s)", got)
	}
	uploaded := request("POST", "/v1/admin/media/images", admin, map[string]any{"data": png}, http.StatusOK)
	mediaURL, ok := uploaded["url"].(string)
	if !ok || !biz.ValidMediaURL(mediaURL) || mediaFiles() != 1 {
		t.Fatalf("media upload reply = %#v, files = %d", uploaded, mediaFiles())
	}
	t.Run("moments publication and visibility", func(t *testing.T) {
		const adminList = "/v1/admin/moments/list"
		const publicList = "/v1/moments/list"
		const create = "/v1/admin/moments"
		request("GET", adminList, "", nil, 401)
		request("GET", adminList, reader, nil, 403)
		request("POST", create, reader, map[string]any{"content": "test"}, 403)
		request("POST", create, admin, map[string]any{"content": "test", "images": []string{"https://example.org/test.png"}}, 400)
		request("POST", create, admin, map[string]any{"content": "test", "link_url": "javascript:bad()"}, 400)
		request("GET", publicList+"?page_token=bad", "", nil, 400)
		body := map[string]any{"content": "first", "images": []string{mediaURL}, "project_slug": "luohao-blog", "article_slug": "private-article", "link_url": "https://example.org"}
		created := request("POST", create, admin, body, 200)
		id := created["id"].(string)
		path := create + "/" + id
		request("PUT", path, admin, body, 409)
		body["etag"] = created["etag"]
		body["content"] = "updated draft"
		draft := request("PUT", path, admin, body, 200)
		body["content"] = "first"
		body["published"] = true
		request("PUT", path, admin, body, 409)
		body["etag"] = draft["etag"]
		body["content"] = "updated draft"
		if got := request("GET", publicList, "", nil, 200)["moments"].([]any); len(got) != 0 {
			t.Fatal("draft leaked")
		}
		if len(request("GET", adminList, admin, nil, 200)["moments"].([]any)) != 1 {
			t.Fatal("admin missing draft")
		}
		body["published"] = true
		request("PUT", path, reader, body, 403)
		published := request("PUT", path, admin, body, 200)
		when := published["published_at"]
		body["etag"] = published["etag"]
		body["content"] = "edited"
		edited := request("PUT", path, admin, body, 200)
		if got := edited["published_at"]; when == nil || got != when {
			t.Fatal("publication time changed")
		}
		first := request("GET", publicList+"?project_slug=luohao-blog", "", nil, 200)["moments"].([]any)[0].(map[string]any)
		if first["content"] != "edited" || first["article_slug"] != "" || first["project_slug"] != "luohao-blog" {
			t.Fatal(first)
		}
		body["project_slug"] = "nonpublic"
		second := request("POST", create, admin, body, 200)
		page := request("GET", publicList+"?page_size=1", "", nil, 200)
		next := request("GET", publicList+"?page_size=1&page_token="+page["next_page_token"].(string), "", nil, 200)
		a, b := page["moments"].([]any)[0].(map[string]any), next["moments"].([]any)[0].(map[string]any)
		if a["id"] != second["id"] || b["id"] != id || a["project_slug"] != "" || next["next_page_token"] != "" {
			t.Fatal(page, next)
		}
		if len(request("GET", publicList+"?project_slug=nonpublic", "", nil, 200)["moments"].([]any)) != 0 {
			t.Fatal("private filter leak")
		}
		body["published"] = false
		request("PUT", path, admin, body, 409)
		body["etag"] = edited["etag"]
		body["project_slug"] = "luohao-blog"
		request("PUT", path, admin, body, 200)
		if len(request("GET", publicList, "", nil, 200)["moments"].([]any)) != 1 {
			t.Fatal("unpublished leaked")
		}
	})
	mediaResponse, err := server.Client().Get(server.URL + mediaURL)
	if err != nil {
		t.Fatal(err)
	}
	mediaBytes, readErr := io.ReadAll(mediaResponse.Body)
	_ = mediaResponse.Body.Close()
	if readErr != nil {
		t.Fatal(readErr)
	}
	if mediaResponse.StatusCode != http.StatusOK || mediaResponse.Header.Get("Content-Type") != "image/png" || !bytes.Equal(mediaBytes, png) {
		t.Fatalf("anonymous media GET = status %d type %q bytes %x", mediaResponse.StatusCode, mediaResponse.Header.Get("Content-Type"), mediaBytes)
	}
	if cache := mediaResponse.Header.Get("Cache-Control"); cache != "public, max-age=31536000, immutable" {
		t.Fatalf("media Cache-Control = %q", cache)
	}
	publicProjects := request("GET", "/v1/projects/list", "", nil, http.StatusOK)
	if projects, ok := publicProjects["projects"].([]any); !ok || len(projects) != 3 {
		t.Fatalf("public projects = %#v", publicProjects)
	}
	request("POST", "/v1/admin/projects", reader, map[string]any{"slug": "fixture-draft", "name": "Fixture"}, http.StatusForbidden)
	request("POST", "/v1/admin/projects", admin, map[string]any{"slug": "fixture-draft", "name": "Fixture", "cover_url": mediaURL, "screenshots": []string{mediaURL}}, http.StatusOK)
	request("GET", "/v1/projects/fixture-draft", "", nil, http.StatusNotFound)
	request("GET", "/v1/projects/fixture-draft", admin, nil, http.StatusOK)
	request("PUT", "/v1/admin/projects/fixture-draft?update_mask=published", admin, map[string]any{"slug": "fixture-draft", "name": "Fixture", "published": true}, http.StatusOK)
	showcasePath := "/v1/admin/projects/fixture-draft?update_mask=kind,stage,demo_url"
	request("PUT", showcasePath, admin, map[string]any{"name": "Fixture", "kind": "product", "stage": "active", "demo_url": "https://example.org/demo"}, 200)
	request("PUT", "/v1/admin/projects/fixture-draft?update_mask=name", admin, map[string]any{"name": "updated"}, 200)
	visible := request("GET", "/v1/projects/fixture-draft", "", nil, http.StatusOK)
	if visible["kind"] != "product" || visible["stage"] != "active" || visible["demo_url"] != "https://example.org/demo" {
		t.Fatal(visible)
	}
	cleared := request("PUT", showcasePath, admin, map[string]any{"name": "Fixture", "kind": "", "stage": "", "demo_url": ""}, 200)
	if cleared["kind"] != "" || cleared["stage"] != "" || cleared["demo_url"] != "" {
		t.Fatal(cleared)
	}
	request("DELETE", "/v1/admin/projects/fixture-draft", admin, nil, http.StatusOK)
	request("GET", "/v1/projects/fixture-draft", "", nil, http.StatusNotFound)
	aboutReply := request("GET", "/v1/about", "", nil, http.StatusOK)
	if aboutReply["headline"] != aboutSeed.Headline {
		t.Fatalf("public about = %#v", aboutReply)
	}
	request("PUT", "/v1/admin/about", reader, map[string]any{"headline": "forbidden"}, http.StatusForbidden)
	currentAbout := request("GET", "/v1/admin/about", admin, nil, 200)
	edit := map[string]any{"headline": aboutSeed.Headline, "intro": "temporary", "skills": aboutSeed.Skills, "timeline": aboutSeed.Timeline, "contacts": aboutSeed.Contacts, "representative_links": aboutSeed.RepresentativeLinks}
	request("PUT", "/v1/admin/about", admin, edit, 409)
	edit["etag"] = currentAbout["etag"]
	freshAbout := request("PUT", "/v1/admin/about", admin, edit, 200)
	edit["intro"] = aboutSeed.Intro
	request("PUT", "/v1/admin/about", admin, edit, 409)
	edit["etag"] = freshAbout["etag"]
	request("PUT", "/v1/admin/about", admin, edit, 200)
	t.Run("admin contact visibility", func(t *testing.T) {
		request("GET", "/v1/admin/about", "", nil, http.StatusUnauthorized)
		request("GET", "/v1/admin/about", reader, nil, http.StatusForbidden)
		qr := "/v1/assets/media/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.png"
		payload := map[string]any{"contacts": []map[string]any{
			{"label": "private", "text": "secret", "href": "https://example.org", "hidden": true},
			{"label": "public", "text": "scan", "qr_code": qr},
		}}
		payload["etag"] = request("GET", "/v1/admin/about", admin, nil, 200)["etag"]
		saved := request("PUT", "/v1/admin/about?replace_contacts=true", admin, payload, http.StatusOK)
		request("PUT", "/v1/admin/about?replace_contacts=true", admin, map[string]any{"contacts": aboutSeed.Contacts, "etag": payload["etag"]}, 409)
		request("PUT", "/v1/admin/about", admin, map[string]any{"headline": "legacy"}, http.StatusConflict)
		public := request("GET", "/v1/about", "", nil, http.StatusOK)["contacts"].([]any)
		if len(public) != 1 || public[0].(map[string]any)["qr_code"] != qr {
			t.Fatalf("public contacts %v", public)
		}
		all := request("GET", "/v1/admin/about", admin, nil, http.StatusOK)["contacts"].([]any)
		if len(all) != 2 || all[0].(map[string]any)["hidden"] != true {
			t.Fatalf("admin contacts %v", all)
		}
		request("PUT", "/v1/admin/about?replace_contacts=true", admin, map[string]any{"etag": saved["etag"], "headline": aboutSeed.Headline, "intro": aboutSeed.Intro, "skills": aboutSeed.Skills, "timeline": aboutSeed.Timeline, "contacts": aboutSeed.Contacts, "representative_links": aboutSeed.RepresentativeLinks}, http.StatusOK)
	})

	for _, path := range []string{"/v1/admin/wechat-sync/settings", "/v1/admin/wechat-sync/tasks"} {
		request("GET", path, "", nil, 401)
		request("GET", path, reader, nil, 403)
	}
	request("POST", "/v1/admin/wechat-sync/articles/fixture", reader, map[string]any{}, 403)
	request("POST", "/v1/admin/wechat-sync/tasks/invalid/retry", reader, map[string]any{}, 403)
	reply := request("GET", "/v1/admin/wechat-sync/settings", admin, nil, 200)
	if _, ok := reply["app_secret"]; ok {
		t.Fatal("secret exposed")
	}
	create := request("POST", "/v1/articles/create", admin, map[string]any{"slug": "wechat-integration", "title": "同步验证", "content_md": "# 正文\n这是本地内容"}, 200)
	// Creating a draft must never enqueue publication.
	rows, e := NewWechatSyncRepo(d).List(ctx, 10, 0)
	if e != nil || len(rows) != 0 {
		t.Fatal("draft enqueued")
	}
	request("PUT", "/v1/articles/update?update_mask=status&expected_version=1", admin, map[string]any{"slug": create["slug"], "title": create["title"], "content_md": create["content_md"], "status": 2}, 200)
	rows, e = NewWechatSyncRepo(d).List(ctx, 10, 0)
	if e != nil || len(rows) != 1 || rows[0].State != "queued" {
		t.Fatalf("outbox: %+v %v", rows, e)
	}
	originalID := rows[0].ID
	for range 3 {
		if e := syncUC.Tick(ctx); e != nil {
			t.Fatal(e)
		}
	}
	rows, e = NewWechatSyncRepo(d).List(ctx, 10, 0)
	if e != nil || rows[0].State != "succeeded" {
		t.Fatalf("remote: %+v %v", *rows[0], e)
	}
	request("POST", "/v1/admin/wechat-sync/articles/wechat-integration", admin, map[string]any{}, 200)
	rows, _ = NewWechatSyncRepo(d).List(ctx, 10, 0)
	if len(rows) != 1 || rows[0].ID != originalID || apiCalls["/cgi-bin/freepublish/submit"] != 1 {
		t.Fatal("duplicate publication")
	}
	request("POST", "/v1/admin/wechat-sync/tasks/"+originalID+"/retry", admin, map[string]any{}, 409)
	request("GET", "/v1/admin/wechat-sync/tasks?page_size=20", admin, nil, 200)
	request("GET", "/v1/admin/wechat-sync/tasks?page_token=invalid", admin, nil, 400)
	// Browser fixture is opt-in and uses only disposable local accounts/data.
	file := os.Getenv("BLOG_PORTFOLIO_BROWSER_FIXTURE")
	if file == "" {
		file = os.Getenv("BLOG_WECHAT_BROWSER_FIXTURE")
	}
	if file != "" {
		if e := os.WriteFile(file, []byte(server.URL), 0600); e != nil {
			t.Fatal(e)
		}
		deadline := time.After(5 * time.Minute)
		ticker := time.NewTicker(time.Second)
		defer ticker.Stop()
		for {
			select {
			case <-deadline:
				return
			case <-ticker.C:
				if _, e := os.Stat(file + ".stop"); e == nil {
					return
				}
			}
		}
	}
}

type creatorTestLLM struct{}

func (creatorTestLLM) Generate(context.Context, string, string) (string, error) {
	return "示例草稿", nil
}
