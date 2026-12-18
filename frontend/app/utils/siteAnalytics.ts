const sources: Record<string, string> = {
  'github.com': 'github', 'bilibili.com': 'bilibili', 'b23.tv': 'bilibili',
  'douyin.com': 'douyin', 'weixin.qq.com': 'wechat', 'xiaohongshu.com': 'xiaohongshu',
  'google.com': 'search', 'baidu.com': 'search', 'bing.com': 'search',
}

export function sourceBucket(campaign: string, referrer: string, origin: string) {
  const source = campaign.toLowerCase()
  if (Object.values(sources).includes(source)) return source
  if (!referrer) return campaign ? 'other' : 'direct'
  try {
    const url = new URL(referrer)
    if (url.origin === origin) return 'internal'
    for (const [domain, bucket] of Object.entries(sources))
      if (url.hostname === domain || url.hostname.endsWith('.' + domain)) return bucket
  }
  catch { return 'other' }
  return 'other'
}

export function pageBucket(path: string) {
  if (path === '/') return 'home'
  if (/^\/(posts|projects|about|moments|series)$/.test(path)) return path.slice(1)
  const match = /^\/(posts|projects)\/([a-z0-9]+(?:-[a-z0-9]+)*)$/.exec(path)
  if (match && match[2]!.length <= 64) return (match[1] === 'posts' ? 'post:' : 'project:') + match[2]
  return /^\/(lab|videos|archives|ranking|categories|tags|series)(\/[^/]+)?$/.test(path) ? 'other' : ''
}

export function topicBucket(query: string) {
  if (/agent|智能体/i.test(query)) return 'agent'
  if (/\b(ai|rag|llm)\b|人工智能|大模型/i.test(query)) return 'ai'
  if (/\bgo(lang)?\b/i.test(query)) return 'go'
  if (/python/i.test(query)) return 'python'
  if (/sql|redis|数据库/i.test(query)) return 'database'
  if (/vue|nuxt|react|前端/i.test(query)) return 'frontend'
  return 'other'
}

// Shanghai currently has a fixed UTC+8 offset.
export function visitorDay(timestamp: number) {
  return new Date(timestamp + 8 * 3600000).toISOString().slice(0, 10)
}
