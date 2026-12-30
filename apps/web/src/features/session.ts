export class SessionExpired extends Error {
  constructor() {
    super('Your session expired. Sign in again to continue.')
  }
}

// The managed provider returns to /. Carry only a known route in this tab for
// the five-minute login flow. Resource IDs are opaque, never business selectors.
const key = 'vg-login-route'
const resource = /^\/(buyers|invoices|bank|imports)\/[a-zA-Z0-9_-]{1,64}$/

function destination(path: string) {
  return ['/admin', '/signup', '/join', '/account', '/today', '/buyers', '/invoices', '/bank', '/results', '/imports'].includes(path) || resource.test(path)
}

export function rememberLogin(path: string, search: string) {
  try {
    sessionStorage.removeItem(key)
    const route = destination(path) ? path : '/today'
    const preview = route.startsWith('/bank/') && new URLSearchParams(search).get('preview') === '1'
    sessionStorage.setItem(key, JSON.stringify({ route, preview, until: Date.now() + 300000 }))
  } catch { /* Storage disabled. The default landing page still works. */ }
}

export function takeLogin() {
  try {
    const value = sessionStorage.getItem(key)
    sessionStorage.removeItem(key)
    if (!value) return
    const { route, preview, until } = JSON.parse(value)
    if (typeof route === 'string' && destination(route) && typeof until === 'number' &&
      until > Date.now() && until <= Date.now() + 300000) {
      return route + (route.startsWith('/bank/') && preview === true ? '?preview=1' : '')
    }
  } catch { /* Ignore unavailable storage or an invalid route. */ }
}
