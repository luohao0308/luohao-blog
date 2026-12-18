export interface Moment {
  etag?: string
  id: string
  content: string
  images: string[]
  link_url: string
  article_slug: string
  project_slug: string
  published: boolean
  created_at: string
  updated_at: string
  published_at: string
}

export interface MomentPage {
  moments: Moment[]
  next_page_token?: string
}

export function useMoments(pageSize: number, projectSlug = '') {
  return useFetch<MomentPage>('/api/v1/moments/list', {
    query: { page_size: pageSize, project_slug: projectSlug || undefined },
    retry: 0,
    timeout: 3000,
    cache: 'no-store',
    transform: page => ({ ...page, moments: (page.moments ?? []).filter(item => item.published) }),
  })
}
