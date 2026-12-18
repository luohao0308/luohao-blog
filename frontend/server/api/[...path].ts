// BFF proxy: /api/** -> backend Kratos HTTP server. Same path convention as
// the production Caddy rule (deploy/caddy/Caddyfile), so dev, preview and
// prod share one API surface and no CORS handling is needed anywhere.
import { hasRefreshCredential, rewriteAuthSetCookie } from '../../app/utils/bffAuthProbe'

export default defineEventHandler(async (event) => {
  const { backendBase } = useRuntimeConfig(event)
  // event.path = "/api/v1/articles/..."; the backend serves "/v1/...".
  const target = `${backendBase}${event.path.slice(4)}`

  // Background session probes from ensureSession() pass X-Auth-Probe: 1.
  // Anonymous visitors carry neither a refresh_token cookie nor X-Refresh-Token,
  // so short-circuit with 204 instead of emitting a 401 error on every page load.
  if (event.method === 'POST' && event.path === '/api/v1/auth/refresh' && getHeader(event, 'x-auth-probe') === '1') {
    const cookieHeader = getHeader(event, 'cookie') ?? ''
    const refreshHeader = getHeader(event, 'x-refresh-token') ?? ''
    if (!hasRefreshCredential(cookieHeader, refreshHeader)) {
      setResponseStatus(event, 204)
      return null
    }
    const headers: Record<string, string> = { 'Content-Type': 'application/json' }
    if (cookieHeader) headers.Cookie = cookieHeader
    if (refreshHeader) headers['X-Refresh-Token'] = refreshHeader
    const xff = getHeader(event, 'x-forwarded-for')
    if (xff) headers['X-Forwarded-For'] = xff

    const upstream = await fetch(target, { method: 'POST', headers })
    if (upstream.status === 401) {
      // Another tab may already have rotated the shared refresh cookie.
      setResponseStatus(event, 204)
      return null
    }
    for (const raw of upstream.headers.getSetCookie?.() ?? []) {
      appendResponseHeader(event, 'set-cookie', rewriteAuthSetCookie(raw))
    }
    setResponseStatus(event, upstream.status)
    const contentType = upstream.headers.get('content-type')
    if (contentType) setResponseHeader(event, 'content-type', contentType)
    return await upstream.text()
  }

  // The backend scopes the refresh cookie to Path=/v1/auth, which never
  // matches the /api-prefixed browser requests, so rewrite it to the proxied
  // path; requests to /api/v1/auth/* then carry it and the BFF forwards the
  // Cookie header verbatim.
  return proxyRequest(event, target, {
    cookiePathRewrite: { '/v1/auth': '/api/v1/auth' },
  })
})
