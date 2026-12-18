package biz

import (
	"context"
	"testing"
)

type slotBlockingLLM struct {
	started chan struct{}
	release chan struct{}
}

func (b *slotBlockingLLM) Generate(ctx context.Context, _, _ string) (string, error) {
	b.started <- struct{}{}
	select {
	case <-b.release:
		return "独立实例正常回答。", nil
	case <-ctx.Done():
		return "", ctx.Err()
	}
}

func TestChatUsecaseIsolatedProviderSlots(t *testing.T) {
	blocked := &slotBlockingLLM{
		started: make(chan struct{}, 4),
		release: make(chan struct{}),
	}
	defer close(blocked.release)

	_, repoA := newChatTestUsecase(t, nil, blocked, nil)
	ucBusy := NewChatUsecaseWithSlots(NewArticleUsecase(repoA, nil), blocked, nil, 4)
	done := make(chan struct{}, 4)
	for i := 0; i < 4; i++ {
		go func() {
			_, _ = ucBusy.AskArticle(context.Background(), "总结本文", "pub-a", "127.0.0.1")
			done <- struct{}{}
		}()
	}
	for i := 0; i < 4; i++ {
		<-blocked.started
	}

	// Exhausted instance degrades immediately without blocking.
	saturated, err := ucBusy.AskArticle(context.Background(), "总结本文", "pub-a", "127.0.0.1")
	if err != nil {
		t.Fatalf("saturated AskArticle error = %v", err)
	}
	if saturated.Outcome != ChatOutcomeGenerationUnavailable {
		t.Fatalf("saturated outcome = %v, want GenerationUnavailable", saturated.Outcome)
	}

	// Independent ChatUsecaseWithSlots has its own slot pool and still answers normally.
	fastLLM := &chatFakeLLM{answer: "第二个实例不受影响。"}
	_, repoB := newChatTestUsecase(t, nil, fastLLM, nil)
	ucHealthy := NewChatUsecaseWithSlots(NewArticleUsecase(repoB, nil), fastLLM, nil, 4)
	reply, err := ucHealthy.AskArticle(context.Background(), "总结本文", "pub-a", "127.0.0.1")
	if err != nil {
		t.Fatalf("healthy AskArticle error = %v", err)
	}
	if reply.Outcome != ChatOutcomeAnswered || reply.Answer != "第二个实例不受影响。" {
		t.Fatalf("healthy reply = %+v, want answered", reply)
	}
}
