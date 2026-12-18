import type { MaybeRefOrGetter } from 'vue'
import { toValue } from 'vue'
import { articleSeries } from '~/data/articleSeries'
import { computeArticleDetailNavigation, type ArticleDetailNavigation } from '~/utils/articleNavigation'
import { usePublishedArticleDirectory, type Article } from '~/composables/useArticles'

// Detail pages only need compact prev/next and series pointers. Reuse the
// hydrated directory when navigating from /posts, and otherwise serialize only
// the tiny link tuple (~200 B) into SSR instead of the whole site directory.
export function useArticleDetailNavigation(slug: MaybeRefOrGetter<string>) {
  const fetchDirectory = usePublishedArticleDirectory()
  const cachedDirectory = useNuxtData<Article[]>('published-articles')
  return useAsyncData<ArticleDetailNavigation>(
    () => `article-nav:${toValue(slug)}`,
    async () => {
      const target = toValue(slug)
      const list = cachedDirectory.data.value ?? await fetchDirectory()
      return computeArticleDetailNavigation(list, articleSeries, target)
    },
    { watch: [() => toValue(slug)] },
  )
}
