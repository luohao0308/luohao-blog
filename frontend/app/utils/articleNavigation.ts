// Compact navigation links computed for an article detail page so SSR never
// has to inline the entire published article directory into window.__NUXT__.

export interface ArticleNavLink {
  slug: string
  title: string
}

export interface SeriesNavPosition {
  seriesSlug: string
  seriesTitle: string
  index: number
  total: number
  previous?: ArticleNavLink
  next?: ArticleNavLink
}

export interface ArticleDetailNavigation {
  newer?: ArticleNavLink
  older?: ArticleNavLink
  series: SeriesNavPosition[]
}

export function computeArticleDetailNavigation(
  articles: ReadonlyArray<{ slug: string, title: string, status: number }>,
  seriesList: ReadonlyArray<{ slug: string, title: string, articleSlugs: string[] }>,
  currentSlug: string,
): ArticleDetailNavigation {
  const published = articles.filter(item => item.status === 2)
  const index = published.findIndex(item => item.slug === currentSlug)
  const toLink = (item?: { slug: string, title: string }): ArticleNavLink | undefined =>
    item ? { slug: item.slug, title: item.title } : undefined

  const bySlug = new Map(published.map(item => [item.slug, item]))
  const series: SeriesNavPosition[] = []
  for (const entry of seriesList) {
    if (!entry.articleSlugs.includes(currentSlug)) continue
    const ordered = [...new Set(entry.articleSlugs)].flatMap((slug) => {
      const hit = bySlug.get(slug)
      return hit ? [hit] : []
    })
    const pos = ordered.findIndex(item => item.slug === currentSlug)
    if (pos < 0) continue
    series.push({
      seriesSlug: entry.slug,
      seriesTitle: entry.title,
      index: pos,
      total: ordered.length,
      previous: toLink(ordered[pos - 1]),
      next: toLink(ordered[pos + 1]),
    })
  }

  return {
    newer: index > 0 ? toLink(published[index - 1]) : undefined,
    older: index >= 0 ? toLink(published[index + 1]) : undefined,
    series,
  }
}
