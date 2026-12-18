package biz

import (
	"context"
	"strings"
	"time"
	"unicode"

	v1 "github.com/luohao0308/luohao-blog/backend/api/blog/v1"

	"github.com/go-kratos/kratos/v3/errors"
	"github.com/go-kratos/kratos/v3/log"
)

// Chat domain errors.
var (
	ErrChatUnavailable     = errors.ServiceUnavailable(v1.ErrorReason_CHAT_UNAVAILABLE.String(), "chat is not configured")
	ErrChatInvalidArgument = errors.BadRequest(v1.ErrorReason_CHAT_INVALID_ARGUMENT.String(), "invalid chat argument")
	// ErrChatTooManyAttempts guards the LLM budget: chat is public but every
	// call costs tokens on a paid endpoint.
	ErrChatTooManyAttempts = errors.TooManyRequests(v1.ErrorReason_CHAT_TOO_MANY_ATTEMPTS.String(), "too many chat requests, try again later")
	// ChatQueryMaxRunes bounds one question; retrieval context, not the
	// question length, drives answer quality.
	ChatQueryMaxRunes = 500
	// DefaultChatAttempts/DefaultChatWindow bound public questions per client
	// IP when the config leaves them unset.
	DefaultChatAttempts int64 = 10
	DefaultChatWindow         = 5 * time.Minute
)

// ChatRateLimiter throttles public chat questions per client.
type ChatRateLimiter interface {
	Allow(ctx context.Context, key string) (bool, error)
}

// ChatLLM generates an answer from a system instruction and one user turn.
// Implementations are OpenAI-compatible chat endpoints; nil disables the
// generation side and the Chat RPC reports unavailable.
type ChatLLM interface {
	Generate(ctx context.Context, system, user string) (string, error)
}

// ChatOutcome describes generation and retrieval independently of display text.
type ChatOutcome int32

const (
	ChatOutcomeUnspecified ChatOutcome = iota
	ChatOutcomeAnswered
	ChatOutcomeNoMatch
	ChatOutcomeRetrievalUnavailable
	ChatOutcomeGenerationUnavailable
)

// ChatAnswer carries plain text and retrieved reference candidates, best-match first.
type ChatAnswer struct {
	ArticleSlug string
	Sections    []ChatSectionCitation
	Outcome     ChatOutcome
	Answer      string
	Citations   []*Article
}

// ChatUsecase answers visitor questions over the published articles:
// hybrid retrieval feeds an LLM prompt, the reply carries citations.
type ChatUsecase struct {
	search  *ArticleUsecase
	llm     ChatLLM
	limiter ChatRateLimiter
	slots   chan struct{}
}

// defaultChatProviderSlots shares the non-queuing provider concurrency cap
// across default usecase instances in this process; NewChatUsecaseWithSlots
// constructs an isolated pool when independent caps are required.
var defaultChatProviderSlots = make(chan struct{}, 4)

// NewChatUsecase builds the chat usecase. A nil LLM disables chat. The server
// supplies a limiter; when its counter is unavailable, paid work is skipped.
func NewChatUsecase(search *ArticleUsecase, llm ChatLLM, limiter ChatRateLimiter) *ChatUsecase {
	return &ChatUsecase{
		search:  search,
		llm:     llm,
		limiter: limiter,
		slots:   defaultChatProviderSlots,
	}
}

// NewChatUsecaseWithSlots builds a chat usecase with an isolated concurrency pool.
func NewChatUsecaseWithSlots(search *ArticleUsecase, llm ChatLLM, limiter ChatRateLimiter, maxSlots int) *ChatUsecase {
	if maxSlots <= 0 {
		maxSlots = 4
	}
	return &ChatUsecase{
		search:  search,
		llm:     llm,
		limiter: limiter,
		slots:   make(chan struct{}, maxSlots),
	}
}

func (uc *ChatUsecase) acquireSlot() bool {
	if uc.slots == nil {
		return true
	}
	select {
	case uc.slots <- struct{}{}:
		return true
	default:
		return false
	}
}

func (uc *ChatUsecase) releaseSlot() {
	if uc.slots != nil {
		<-uc.slots
	}
}

// chatBudget allows free responses during limiter outages while preserving
// the existing 429 response when a healthy limiter denies the request.
func (uc *ChatUsecase) chatBudget(ctx context.Context, clientIP string) (bool, error) {
	if uc.limiter == nil {
		return true, nil
	}
	ok, err := uc.limiter.Allow(ctx, "chat:"+clientIP)
	if err != nil {
		return false, nil
	}
	if !ok {
		return false, ErrChatTooManyAttempts
	}
	return true, nil
}

// noResultAnswer is returned without an LLM call when retrieval finds
// nothing: the acceptance contract requires saying so explicitly, and no
// generation can ground an answer without sources.
const noResultAnswer = "没有找到与你的问题相关的文章。这个问答基于博客已发布的文章内容回答，换个说法再试试，或者先浏览文章列表。"

// llmFailureAnswer keeps the chat window useful when generation fails: the
// retrieval already succeeded, so the citations are still shown.
const llmFailureAnswer = "AI 生成暂时不可用，先看看这几篇相关文章："

const chatBusyAnswer = "AI 生成暂时不可用，请稍后重试，也可以先浏览文章列表。"

// chatIntroduction answers explicit questions about the assistant itself.
func chatIntroduction(query, articleSlug string) *ChatAnswer {
	query = strings.ToLower(strings.TrimFunc(query, func(r rune) bool {
		return unicode.IsSpace(r) || unicode.IsPunct(r)
	}))
	switch query {
	case "你是谁", "你叫什么", "你叫什么名字", "你是什么", "介绍一下自己", "自我介绍", "who are you", "what is your name":
		return &ChatAnswer{
			ArticleSlug: articleSlug,
			Outcome:     ChatOutcomeAnswered,
			Answer:      "我是小乌，这个博客的 AI 助手。你可以问我文章里讲了什么，也可以让我推荐相关的文章。",
		}
	default:
		return nil
	}
}

// Ask answers one question. Explicit introductions skip retrieval and generation.
// The answer is plain text; citations list the retrieved articles in
// best-match order regardless of which ones the answer text mentions.
func (uc *ChatUsecase) Ask(ctx context.Context, query string, topK int, clientIP string) (*ChatAnswer, error) {
	if uc.llm == nil {
		return nil, ErrChatUnavailable
	}
	runes := []rune(query)
	if len(runes) == 0 || len(runes) > ChatQueryMaxRunes {
		return nil, ErrChatInvalidArgument
	}
	if topK <= 0 {
		topK = 4
	}
	if topK > 8 {
		topK = 8
	}
	paidAllowed, err := uc.chatBudget(ctx, clientIP)
	if err != nil {
		return nil, err
	}
	if introduction := chatIntroduction(query, ""); introduction != nil {
		return introduction, nil
	}
	if !paidAllowed || !uc.acquireSlot() {
		return &ChatAnswer{Answer: chatBusyAnswer, Outcome: ChatOutcomeGenerationUnavailable}, nil
	}
	defer uc.releaseSlot()
	result := uc.search.SearchArticlesWithOutcome(ctx, query, topK, 0)
	if !result.Available {
		return &ChatAnswer{Answer: "文章检索暂时不可用，请稍后重试。", Outcome: ChatOutcomeRetrievalUnavailable}, nil
	}
	articles := result.Articles
	if len(articles) == 0 {
		return &ChatAnswer{Answer: noResultAnswer, Outcome: ChatOutcomeNoMatch}, nil
	}
	answer, err := uc.llm.Generate(ctx, chatSystemPrompt(), chatUserPrompt(query, articles))
	if err != nil || strings.TrimSpace(answer) == "" {
		log.Warn("chat: llm generation failed, answering with citations only", err)
		return &ChatAnswer{Answer: llmFailureAnswer, Citations: articles, Outcome: ChatOutcomeGenerationUnavailable}, nil
	}
	return &ChatAnswer{Answer: answer, Citations: articles, Outcome: ChatOutcomeAnswered}, nil
}

// chatSystemPrompt fixes the assistant's role and output shape: grounded in
// the provided articles only, plain text (the client does not render
// Markdown), Chinese, and honest about knowledge limits.
func chatSystemPrompt() string {
	return "你是这个技术博客的读者助手。只依据我提供的文章内容回答问题；文章里没有的，就直说博客中没有覆盖，不要编造。用简体中文、口语化的纯文本回答，不要使用任何 Markdown 标记（不要 **、#、-、代码围栏）。回答控制在 200 字以内，除非用户要求更详细的解释。"
}

// chatUserPrompt packs the question with the retrieved articles. Each
// article's content is truncated: the vector only needs the topic and the
// model's focus decays with context length anyway.
func chatUserPrompt(query string, articles []*Article) string {
	const maxContentRunes = 2000
	var b strings.Builder
	b.WriteString("参考文章：")
	for i, a := range articles {
		content := []rune(a.ContentMD)
		if len(content) > maxContentRunes {
			content = content[:maxContentRunes]
		}
		b.WriteString("\n\n【文章")
		b.WriteRune(rune('A' + i))
		b.WriteString("】标题：")
		b.WriteString(a.Title)
		b.WriteString("\n内容：")
		b.WriteString(string(content))
	}
	b.WriteString("\n\n用户问题：")
	b.WriteString(query)
	b.WriteString("\n\n请基于以上文章回答。如果引用了某篇，请在回答末尾用一行「来源：文章标题」注明。")
	return b.String()
}
