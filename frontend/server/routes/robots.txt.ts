import { siteOrigin, siteURL } from '../../app/utils/seo'

export default defineEventHandler((event) => {
  const { public: publicConfig } = useRuntimeConfig(event)
  const origin = siteOrigin(publicConfig.siteUrl)
  setResponseHeader(event, 'Content-Type', 'text/plain; charset=utf-8')
  setResponseHeader(event, 'Cache-Control', 'no-store')
  if (!origin) return 'User-agent: *\nDisallow: /\n'
  return [
    'User-agent: *',
    'Allow: /',
    'Disallow: /admin',
    'Disallow: /preview',
    'Disallow: /api/',
    'Allow: /api/v1/assets/media/',
    'Allow: /api/v1/assets/avatars/',
    'Disallow: /health',
    'Disallow: /login',
    'Disallow: /register',
    'Disallow: /settings',
    'Disallow: /collections',
    'Disallow: /forgot-password',
    'Disallow: /reset-password',
    'Disallow: /verify-email',
    `Sitemap: ${siteURL(origin, '/sitemap.xml')}`,
    '',
  ].join('\n')
})
