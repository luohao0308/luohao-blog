package data

import (
	"bytes"
	"context"
	"errors"
	"io"
	"mime/multipart"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strings"
	"time"

	"golang.org/x/net/html"
	"golang.org/x/net/html/atom"
)

func buildImageAllowlist(site string, hosts []string) ([]allowedImageSource, string, error) {
	var out []allowedImageSource
	normalizedSite := strings.TrimRight(strings.TrimSpace(site), "/")
	if normalizedSite != "" {
		u, err := url.Parse(normalizedSite)
		if err != nil || u.Host == "" || (u.Scheme != "https" && u.Scheme != "http") || u.User != nil {
			return nil, "", errors.New("official account site_url must be an http(s) origin")
		}
		if u.Path != "" && u.Path != "/" || u.RawQuery != "" || u.Fragment != "" {
			return nil, "", errors.New("official account site_url must be an origin without path, query, or fragment")
		}
		normalizedSite = u.Scheme + "://" + u.Host
		out = append(out, allowedImageSource{scheme: u.Scheme, host: strings.ToLower(u.Host)})
	}
	for _, item := range hosts {
		item = strings.TrimSpace(item)
		if item == "" {
			continue
		}
		if !strings.Contains(item, "://") {
			item = "https://" + item
		}
		u, err := url.Parse(item)
		if err != nil || u.Scheme != "https" || u.Host == "" || u.User != nil || (u.Path != "" && u.Path != "/") || u.RawQuery != "" || u.Fragment != "" {
			return nil, "", errors.New("official account image_hosts entries must be HTTPS hosts or origins")
		}
		out = append(out, allowedImageSource{scheme: "https", host: strings.ToLower(u.Host)})
	}
	return out, normalizedSite, nil
}

func newSafeImageClient(timeout time.Duration, lookup func(context.Context, string) ([]net.IP, error)) *http.Client {
	dialer := &net.Dialer{Timeout: timeout}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	transport.DialContext = func(ctx context.Context, network, address string) (net.Conn, error) {
		host, port, err := net.SplitHostPort(address)
		if err != nil {
			return nil, errors.New("invalid image address")
		}
		ips, err := lookup(ctx, host)
		if err != nil || len(ips) == 0 {
			return nil, errors.New("image host resolution failed")
		}
		for _, ip := range ips {
			if !isPublicIP(ip) {
				return nil, errors.New("image host resolved to a non-public address")
			}
		}
		return dialer.DialContext(ctx, network, net.JoinHostPort(ips[0].String(), port))
	}
	client := &http.Client{Transport: transport, Timeout: timeout}
	client.CheckRedirect = func(req *http.Request, via []*http.Request) error {
		if len(via) >= 5 {
			return errors.New("too many image redirects")
		}
		return nil
	}
	return client
}

func isPublicIP(ip net.IP) bool {
	addr, ok := netip.AddrFromSlice(ip)
	if !ok {
		return false
	}
	addr = addr.Unmap()
	if !addr.IsGlobalUnicast() || addr.IsPrivate() || addr.IsLoopback() || addr.IsLinkLocalUnicast() {
		return false
	}
	for _, prefix := range blockedPublicLookalikes {
		if prefix.Contains(addr) {
			return false
		}
	}
	return true
}

var blockedPublicLookalikes = []netip.Prefix{
	netip.MustParsePrefix("0.0.0.0/8"),
	netip.MustParsePrefix("100.64.0.0/10"),
	netip.MustParsePrefix("192.0.0.0/24"),
	netip.MustParsePrefix("192.0.2.0/24"),
	netip.MustParsePrefix("198.18.0.0/15"),
	netip.MustParsePrefix("198.51.100.0/24"),
	netip.MustParsePrefix("203.0.113.0/24"),
	netip.MustParsePrefix("240.0.0.0/4"),
	netip.MustParsePrefix("2001:db8::/32"),
}

func (p *officialAccountPublisher) prepareContent(ctx context.Context, content string) (string, error) {
	root := &html.Node{Type: html.ElementNode, Data: "div", DataAtom: atom.Div}
	nodes, err := html.ParseFragment(strings.NewReader(content), root)
	if err != nil {
		return "", localRemoteError("html_invalid")
	}
	for _, node := range nodes {
		root.AppendChild(node)
	}
	if err := p.cleanNode(ctx, root); err != nil {
		return "", err
	}
	var rendered strings.Builder
	for node := root.FirstChild; node != nil; node = node.NextSibling {
		if err := html.Render(&rendered, node); err != nil {
			return "", localRemoteError("html_invalid")
		}
	}
	return rendered.String(), nil
}

func (p *officialAccountPublisher) cleanNode(ctx context.Context, parent *html.Node) error {
	for node := parent.FirstChild; node != nil; {
		next := node.NextSibling
		if node.Type == html.ElementNode && isRemovedElement(node.Data) {
			parent.RemoveChild(node)
			node = next
			continue
		}
		if node.Type == html.ElementNode {
			attrs := node.Attr[:0]
			var imageSource string
			for _, attr := range node.Attr {
				name := strings.ToLower(attr.Key)
				if !safeHTMLAttribute(node.Data, name, attr.Val) {
					continue
				}
				if node.Data == "img" && name == "src" {
					imageSource = attr.Val
					continue
				}
				attrs = append(attrs, attr)
			}
			node.Attr = attrs
			if node.Data == "img" {
				if imageSource == "" {
					return localRemoteError("image_invalid")
				}
				uploaded, err := p.uploadContentImage(ctx, imageSource)
				if err != nil {
					return err
				}
				node.Attr = append(node.Attr, html.Attribute{Key: "src", Val: uploaded})
			}
		}
		if err := p.cleanNode(ctx, node); err != nil {
			return err
		}
		node = next
	}
	return nil
}

func isRemovedElement(name string) bool {
	switch strings.ToLower(name) {
	case "script", "iframe", "object", "embed", "form", "input", "button", "link", "meta", "base", "svg", "math", "canvas", "audio", "video", "source":
		return true
	default:
		return false
	}
}

func safeHTMLAttribute(element, name, value string) bool {
	if name == "style" || name == "srcset" || strings.HasPrefix(name, "on") || strings.Contains(name, ":") {
		return false
	}
	switch name {
	case "alt", "title", "width", "height", "align", "colspan", "rowspan":
		return true
	case "href":
		if element != "a" {
			return false
		}
		u, err := url.Parse(strings.TrimSpace(value))
		return err == nil && (u.Scheme == "http" || u.Scheme == "https") && u.Host != "" && u.User == nil
	case "src":
		return element == "img"
	default:
		return false
	}
}

func (p *officialAccountPublisher) uploadContentImage(ctx context.Context, source string) (string, error) {
	u, err := url.Parse(strings.TrimSpace(source))
	if err != nil || u.User != nil {
		return "", localRemoteError("image_invalid")
	}
	if !u.IsAbs() {
		base, baseErr := url.Parse(p.siteURL + "/")
		if baseErr != nil || base.Host == "" {
			return "", localRemoteError("image_invalid")
		}
		u = base.ResolveReference(u)
	}
	if u.Host == "" || (u.Scheme != "https" && u.Scheme != "http") {
		return "", localRemoteError("image_invalid")
	}
	if !p.imageURLAllowed(u) {
		return "", localRemoteError("image_host_not_allowed")
	}
	if err := p.validatePublicHost(ctx, u.Hostname()); err != nil {
		return "", err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u.String(), nil)
	if err != nil {
		return "", localRemoteError("image_invalid")
	}
	imageClient := *p.imageClient
	imageClient.CheckRedirect = func(req *http.Request, via []*http.Request) error {
		if len(via) >= 5 || !p.imageURLAllowed(req.URL) {
			return localRemoteError("image_host_not_allowed")
		}
		return p.validatePublicHost(req.Context(), req.URL.Hostname())
	}
	res, err := imageClient.Do(req)
	if err != nil {
		return "", localRemoteError("image_download_failed")
	}
	defer func() { _ = res.Body.Close() }()
	if res.Request == nil || res.Request.URL == nil || !p.imageURLAllowed(res.Request.URL) {
		return "", localRemoteError("image_host_not_allowed")
	}
	if err := p.validatePublicHost(ctx, res.Request.URL.Hostname()); err != nil {
		return "", err
	}
	if res.StatusCode != http.StatusOK {
		return "", localRemoteError("image_download_failed")
	}
	data, err := io.ReadAll(io.LimitReader(res.Body, maxArticleImageSize+1))
	if err != nil || len(data) == 0 || len(data) > maxArticleImageSize {
		return "", localRemoteError("image_too_large")
	}
	kind := http.DetectContentType(data)
	if kind != "image/jpeg" && kind != "image/png" {
		return "", localRemoteError("image_type_unsupported")
	}

	var body bytes.Buffer
	writer := multipart.NewWriter(&body)
	ext := ".jpg"
	if kind == "image/png" {
		ext = ".png"
	}
	part, err := writer.CreateFormFile("media", "article"+ext)
	if err != nil {
		return "", localRemoteError("image_upload_prepare_failed")
	}
	if _, err := part.Write(data); err != nil {
		return "", localRemoteError("image_upload_prepare_failed")
	}
	if err := writer.Close(); err != nil {
		return "", localRemoteError("image_upload_prepare_failed")
	}
	token, err := p.token(ctx)
	if err != nil {
		return "", err
	}
	endpoint := p.baseURL + "/cgi-bin/media/uploadimg?access_token=" + url.QueryEscape(token)
	uploadReq, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, &body)
	if err != nil {
		return "", localRemoteError("image_upload_prepare_failed")
	}
	uploadReq.Header.Set("Content-Type", writer.FormDataContentType())
	var out struct {
		wechatEnvelope
		URL string `json:"url"`
	}
	// A failed upload does not create a draft. It is safe for the task runner to
	// retry the complete conversion, so do not classify this as ambiguous.
	if err := p.doJSON(uploadReq, &out, false); err != nil {
		return "", err
	}
	if out.ErrCode != 0 {
		return "", p.apiError(out.ErrCode)
	}
	if out.URL == "" {
		return "", localRemoteError("image_upload_failed")
	}
	return out.URL, nil
}

func (p *officialAccountPublisher) imageURLAllowed(u *url.URL) bool {
	host := strings.ToLower(u.Host)
	for _, allowed := range p.allowedImages {
		if u.Scheme == allowed.scheme && host == allowed.host {
			return true
		}
	}
	return false
}

func (p *officialAccountPublisher) validatePublicHost(ctx context.Context, host string) error {
	ips, err := p.lookupIP(ctx, host)
	if err != nil || len(ips) == 0 {
		return localRemoteError("image_host_resolution_failed")
	}
	for _, ip := range ips {
		if !isPublicIP(ip) {
			return localRemoteError("image_host_not_public")
		}
	}
	return nil
}
