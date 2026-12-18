// Pure helpers shared by the BFF proxy and unit tests so anonymous session
// probes never trigger an upstream 401 or browser console error.

export function hasRefreshCredential(cookieHeader: string, refreshHeader: string): boolean {
  if (refreshHeader.trim()) return true
  if (!cookieHeader) return false
  for (const part of cookieHeader.split(';')) {
    const eq = part.indexOf('=')
    if (eq < 0) continue
    const name = part.slice(0, eq).trim()
    const value = part.slice(eq + 1).trim()
    if (name === 'refresh_token' && value.length > 0) return true
  }
  return false
}

export function rewriteAuthSetCookie(rawSetCookie: string): string {
  return rawSetCookie.replace(/(;\s*Path=)\/v1\/auth(?=[;\s]|$)/i, '$1/api/v1/auth')
}
