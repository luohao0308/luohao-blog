import tailwindcss from '@tailwindcss/vite'

export default defineNuxtConfig({
  compatibilityDate: '2026-09-29',
  modules: ['@nuxt/eslint', 'nuxtjs-naive-ui'],
  css: ['~/assets/css/main.css', '~/assets/css/article.css'],
  vite: {
    plugins: [tailwindcss()],
  },
  devtools: { enabled: false },
  runtimeConfig: {
    // Backend Kratos HTTP server; override with NUXT_BACKEND_BASE in
    // deployment (docker compose service name or Caddy upstream).
    backendBase: 'http://127.0.0.1:8000',
    public: {
      // Public origin and ICP registration are supplied by the deployment as
      // NUXT_PUBLIC_SITE_URL / NUXT_PUBLIC_ICP_NUMBER. Development keeps a
      // local origin and hides the ICP link when no registration is set.
      analyticsEnabled: false,
      siteUrl: '',
      icpNumber: '',
      // Optional licensed mascot source. Unset keeps the standard chat button.
      chatMascotSrc: '',
    },
  },
  typescript: {
    strict: true,
    typeCheck: false,
  },
})
