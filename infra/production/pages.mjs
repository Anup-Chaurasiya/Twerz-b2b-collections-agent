// Deployed only with Pages. The web client keeps relative /api URLs.
export default {
  async fetch(request, env) {
    const url = new URL(request.url)
    if (url.origin !== env.APP_ORIGIN) return new Response(null, { status: 404 })
    if (!url.pathname.startsWith('/api/')) return env.ASSETS.fetch(request)
    if (!env.ACCESS_ID || !env.ACCESS_SECRET ||
        !/^https:\/\/[a-z0-9.-]+$/.test(env.API_ORIGIN)) {
      return new Response(null, { status: 503 })
    }
    const target = new URL(env.API_ORIGIN)
    target.pathname = url.pathname
    target.search = url.search
    const upstream = new Request(target, request)
    for (const key of [...upstream.headers.keys()]) {
      if (/^(host$|cf-access-|forwarded$|x-forwarded-|x-real-ip$)/i.test(key)) {
        upstream.headers.delete(key)
      }
    }
    upstream.headers.set('CF-Access-Client-Id', env.ACCESS_ID)
    upstream.headers.set('CF-Access-Client-Secret', env.ACCESS_SECRET)
    // Never follow external OAuth redirects with the service credentials.
    const response = await fetch(upstream, { redirect: 'manual', cache: 'no-store' })
    const result = new Response(response.body, response)
    result.headers.set('Cache-Control', 'private, no-store')
    result.headers.set('Referrer-Policy', 'no-referrer')
    return result
  },
}
