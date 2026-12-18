package data

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/luohao0308/luohao-blog/backend/internal/biz"
)

type wechatEnvelope struct {
	ErrCode int64  `json:"errcode"`
	ErrMsg  string `json:"errmsg"`
}

type stableTokenResponse struct {
	wechatEnvelope
	AccessToken string `json:"access_token"`
	ExpiresIn   int64  `json:"expires_in"`
}

func (p *officialAccountPublisher) token(ctx context.Context) (string, error) {
	p.tokenMu.Lock()
	defer p.tokenMu.Unlock()
	if p.accessToken != "" && p.now().Before(p.tokenExpires) {
		return p.accessToken, nil
	}
	payload := struct {
		GrantType    string `json:"grant_type"`
		AppID        string `json:"appid"`
		Secret       string `json:"secret"`
		ForceRefresh bool   `json:"force_refresh"`
	}{GrantType: "client_credential", AppID: p.appID, Secret: p.appSecret}
	var out stableTokenResponse
	if err := p.readJSON(ctx, http.MethodPost, "/cgi-bin/stable_token", payload, &out); err != nil {
		return "", err
	}
	if out.ErrCode != 0 {
		// token holds tokenMu while fetching; do not re-enter invalidation here.
		return "", remoteError(out.ErrCode, false)
	}
	if out.AccessToken == "" || out.ExpiresIn <= 0 {
		return "", &biz.WechatRemoteError{Code: "invalid_token_response"}
	}
	p.accessToken = out.AccessToken
	p.tokenExpires = p.now().Add(time.Duration(out.ExpiresIn)*time.Second - 5*time.Minute)
	return p.accessToken, nil
}

func (p *officialAccountPublisher) writeJSON(ctx context.Context, path string, payload, out any) error {
	token, err := p.token(ctx)
	if err != nil {
		return err
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	endpoint := p.baseURL + path + "?access_token=" + url.QueryEscape(token)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(body))
	if err != nil {
		return unknownWriteError()
	}
	req.Header.Set("Content-Type", "application/json")
	return p.doJSON(req, out, true)
}

func (p *officialAccountPublisher) readAPIJSON(ctx context.Context, path string, payload, out any) error {
	token, err := p.token(ctx)
	if err != nil {
		return err
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	endpoint := p.baseURL + path + "?access_token=" + url.QueryEscape(token)
	return p.readJSON(ctx, http.MethodPost, endpoint, json.RawMessage(body), out)
}

func (p *officialAccountPublisher) readJSON(ctx context.Context, method, endpoint string, payload, out any) error {
	body, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	if strings.HasPrefix(endpoint, "/") {
		endpoint = p.baseURL + endpoint
	}
	var last error
	for attempt := 0; attempt < 2; attempt++ {
		req, err := http.NewRequestWithContext(ctx, method, endpoint, bytes.NewReader(body))
		if err != nil {
			return err
		}
		req.Header.Set("Content-Type", "application/json")
		last = p.doJSON(req, out, false)
		if last == nil || ctx.Err() != nil || !retryableReadError(last) {
			return last
		}
	}
	return last
}

func (p *officialAccountPublisher) doJSON(req *http.Request, out any, write bool) error {
	res, err := p.httpClient.Do(req)
	if err != nil {
		if write {
			return unknownWriteError()
		}
		return &biz.WechatRemoteError{Code: "transport_error"}
	}
	defer func() { _ = res.Body.Close() }()
	response, err := io.ReadAll(io.LimitReader(res.Body, maxWechatResponseSize+1))
	if err != nil || len(response) == 0 || len(response) > maxWechatResponseSize {
		if write {
			return unknownWriteError()
		}
		return &biz.WechatRemoteError{Code: "invalid_response"}
	}
	if res.StatusCode < 200 || res.StatusCode >= 300 {
		if write && res.StatusCode >= 500 {
			return unknownWriteError()
		}
		return &biz.WechatRemoteError{Code: "http_status_" + strconv.Itoa(res.StatusCode)}
	}
	if err := json.Unmarshal(response, out); err != nil {
		if write {
			return unknownWriteError()
		}
		return &biz.WechatRemoteError{Code: "invalid_response"}
	}
	return nil
}

func retryableReadError(err error) bool {
	var remote *biz.WechatRemoteError
	if !errors.As(err, &remote) {
		return false
	}
	if remote.Code == "transport_error" || remote.Code == "invalid_response" {
		return true
	}
	if strings.HasPrefix(remote.Code, "http_status_5") {
		return true
	}
	return false
}

func remoteError(code int64, ambiguous bool) error {
	return &biz.WechatRemoteError{Code: strconv.FormatInt(code, 10), Ambiguous: ambiguous}
}

func (p *officialAccountPublisher) apiError(code int64) error {
	p.invalidateToken(code)
	return remoteError(code, false)
}

func (p *officialAccountPublisher) invalidateToken(code int64) {
	if code != 40001 && code != 40014 && code != 42001 {
		return
	}
	p.tokenMu.Lock()
	p.accessToken = ""
	p.tokenExpires = time.Time{}
	p.tokenMu.Unlock()
}

func unknownWriteError() error {
	return &biz.WechatRemoteError{Code: "unknown", Ambiguous: true}
}

func localRemoteError(code string) error {
	return &biz.WechatRemoteError{Code: code}
}
