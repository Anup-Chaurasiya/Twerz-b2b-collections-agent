import { test } from 'node:test'
import assert from 'node:assert/strict'
import worker from './pages.mjs'

const env = { APP_ORIGIN: 'https://app.example.test', API_ORIGIN: 'https://origin.example.test',
  ACCESS_ID: 'fixture', ACCESS_SECRET: 'test-only' }

test('API rejects aliases and missing configuration', async () => {
  const request = new Request(env.APP_ORIGIN + '/api/v1/session')
  assert.equal((await worker.fetch(request, { ...env, ACCESS_SECRET: '' })).status, 503)
  assert.equal((await worker.fetch(new Request('https://alias.example.test/api/v1/session'), env)).status, 404)
})

test('OAuth redirects, cookies and origin stay intact without following redirects', async t => {
  const path = '/api/v1/auth/google/callback?code=fictional'
  t.mock.method(globalThis, 'fetch', async (req, init) => {
    assert.equal(init.redirect, 'manual')
    assert.equal(req.url, env.API_ORIGIN + path)
    assert.equal(req.headers.get('CF-Access-Client-Id'), env.ACCESS_ID)
    assert.equal(req.headers.get('origin'), env.APP_ORIGIN)
    assert.equal(req.headers.get('x-forwarded-host'), null)
    return new Response(null, {status: 303, headers: {location: '/login', 'set-cookie': 'test=1; Secure'}})
  })
  const res = await worker.fetch(new Request(env.APP_ORIGIN + path, {headers: {
    origin: env.APP_ORIGIN, 'CF-Access-Client-Id': 'fake', 'x-forwarded-host': 'fake'
  }}), env)
  assert.equal(res.status, 303)
  assert.equal(res.headers.get('set-cookie'), 'test=1; Secure')
  assert.match(res.headers.get('cache-control'), /no-store/)
})
