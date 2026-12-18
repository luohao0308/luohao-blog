package biz

import (
	"context"
	"errors"
	"strings"
	"testing"
)

func TestCreatorDraft(t *testing.T) {
	ctx := context.Background()
	llm := &chatFakeLLM{answer: " 草稿 "}
	limiter := &chatFakeLimiter{allow: true}
	uc := NewChatUsecaseWithSlots(nil, llm, limiter, 1)
	ask := func() (string, error) {
		return uc.CreatorDraft(ctx, "并发编辑", "资料：保留输入", "视频号", "client")
	}
	for _, args := range [][3]string{{"", "正文", "视频号"}, {"标题", " ", "视频号"}, {"标题", "正文", ""}, {strings.Repeat("设", 161), "正文", "视频号"}, {"标题", strings.Repeat("设", 6001), "视频号"}, {"标题", "正文", strings.Repeat("设", 33)}} {
		if _, err := uc.CreatorDraft(ctx, args[0], args[1], args[2], "client"); err != ErrChatInvalidArgument {
			t.Fatal(err)
		}
	}
	if _, err := NewChatUsecase(nil, nil, nil).CreatorDraft(ctx, "a", "b", "c", "client"); err != ErrChatUnavailable {
		t.Fatal(err)
	}
	limiter.allow = false
	if _, err := ask(); err != ErrChatTooManyAttempts {
		t.Fatal(err)
	}
	limiter.allow = true
	limiter.err = errors.New("redis down")
	if _, err := ask(); err == nil {
		t.Fatal("unavailable budget")
	}
	limiter.err = nil
	if !uc.acquireSlot() {
		t.Fatal("cannot occupy slot")
	}
	if _, err := ask(); err == nil {
		t.Fatal("should reject when busy")
	}
	uc.releaseSlot()
	if llm.calls != 0 {
		t.Fatal("unexpected paid work")
	}
	llm.err = errors.New("private provider detail")
	if _, err := ask(); err == nil || strings.Contains(err.Error(), "private") {
		t.Fatal("provider detail leaked")
	}
	llm.err = nil
	draft, err := ask()
	if err != nil || draft != "草稿" || limiter.key != "chat:client" || llm.calls != 2 {
		t.Fatal(draft, err)
	}
	for _, s := range []string{"并发编辑", "资料：保留输入", "视频号"} {
		if !strings.Contains(llm.user, s) || strings.Contains(llm.system, s) {
			t.Fatal("missing or misplaced input")
		}
	}
	for _, s := range []string{"口播", "分镜", "封面", "平台文案", "不得编造"} {
		if !strings.Contains(llm.system, s) {
			t.Fatalf("missing %s", s)
		}
	}
	llm.answer = "  "
	if _, err := ask(); err == nil {
		t.Fatal("empty response")
	}
}
