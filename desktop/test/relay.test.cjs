const test = require('node:test')
const assert = require('node:assert/strict')
const { randomBytes, randomUUID } = require('node:crypto')
const { mkdtempSync, readFileSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join } = require('node:path')
const { createServer } = require('node:http')
const { RelayClient } = require('../relay.cjs')
const { Bookmarks } = require('../bookmarks.cjs')

function token() { return randomBytes(32).toString('base64url') }
async function serve(t, handle) {
  const server = createServer(handle)
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise(resolve => { server.close(resolve); server.closeAllConnections() }))
  return 'http://127.0.0.1:' + server.address().port
}
function reply(res, body, code = 200) {
  res.writeHead(code, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify(body))
}

test('rejects cleartext nonlocal relays and embedded credentials', async () => {
  const client = new RelayClient()
  for (const origin of ['http://example.invalid', 'https://user@example.invalid', 'https://example.invalid/path']) {
    await assert.rejects(client.connect(origin, token()), { status: 400 })
  }
})
test('account switch invalidates pending reads and original handles even for matching device names', async t => {
  const epoch = randomUUID()
  const firstToken = token()
  let requestSeen
  const seen = new Promise(resolve => { requestSeen = resolve })
  const origin = await serve(t, (req, res) => {
    if (req.url === '/v1/devices') return reply(res, ['desk'])
    if (req.url.endsWith('/state')) return reply(res, { device: 'desk', session: epoch })
    if (req.headers.authorization === 'Bearer ' + firstToken) requestSeen()
  })
  const client = new RelayClient()
  await client.connect(origin, firstToken)
  const ref = await client.prepare('desk')
  const rejection = assert.rejects(client.events(ref, 0), { status: 401 })
  await seen
  await client.connect(origin, token())
  await rejection
  await assert.rejects(client.result(ref), { status: 404 })
})
test('task identity, gaps and cursor validation on public events', async t => {
  const epoch = randomUUID()
  let mode = 'normal'
  const origin = await serve(t, (req, res) => {
    if (req.url === '/v1/devices') return reply(res, ['desk'])
    if (req.url.endsWith('/state')) return reply(res, { device: 'desk', session: epoch })
    const id = req.url.split('/')[7]
    reply(res, { device: 'desk', session: epoch, task: mode === 'foreign' ? randomUUID() : id,
      state: 'running', lost: true, first: 22, next: mode === 'bad cursor' ? 26 : 22, more: false,
      events: [{ seq: 22, kind: 'text', text: '一' }] })
  })
  const client = new RelayClient()
  await client.connect(origin, token())
  const ref = await client.prepare('desk')
  const page = await client.events(ref, 0)
  assert.equal(page.next, 22)
  assert.equal(page.lost, true)
  for (mode of ['foreign', 'bad cursor']) await assert.rejects(client.events(ref, 0), { status: 502 })
})
test('bookmarks isolate accounts and save only identifiers and acknowledged cursor', t => {
  const dir = mkdtempSync(join(tmpdir(), 'pipe-desktop-test-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const file = join(dir, 'bookmarks.json')
  const bookmarks = new Bookmarks(file)
  const a = { scope: randomBytes(32).toString('hex'), device: 'desk', session: randomUUID(), task: randomUUID() }
  const b = { ...a, scope: randomBytes(32).toString('hex') }
  bookmarks.set({ ...a, prompt: 'private', credential: token() }, 3)
  bookmarks.set(b, 6)
  const reloaded = new Bookmarks(file)
  assert.deepEqual(reloaded.get(a.scope), { ...a, after: 3 })
  assert.deepEqual(reloaded.get(b.scope), { ...b, after: 6 })
  assert.deepEqual(Object.keys(JSON.parse(readFileSync(file))[0]).sort(), ['after','device','scope','session','task'])
  reloaded.remove(a.scope)
  assert.equal(reloaded.get(a.scope), null)
  assert.equal(reloaded.get(b.scope).after, 6)
})

test('an explicit retry after lost acknowledgement reuses the exact identity and body', async t => {
  const epoch = randomUUID()
  const submissions = []
  const origin = await serve(t, async (req, res) => {
    if (req.url === '/v1/devices') return reply(res, ['desk'])
    if (req.url.endsWith('/state')) return reply(res, { device: 'desk', session: epoch })
    const base = { device: 'desk', session: epoch, task: req.url.split('/')[7] }
    if (req.method === 'PUT') {
      let raw = ''
      for await (const chunk of req) raw += chunk
      submissions.push([req.url, JSON.parse(raw).prompt])
      if (submissions.length === 1) return res.destroy()
      return reply(res, { ...base, state: 'running' }, 202)
    }
    if (req.url.endsWith('/cancel') && req.method === 'POST') return reply(res, { ...base, state: 'cancelled' })
    return reply(res, { ...base, state: 'cancelled' })
  })
  const client = new RelayClient()
  await client.connect(origin, token())
  const ref = await client.prepare('desk')
  const prompt = '收到后回复 42'
  await assert.rejects(client.submit(ref, prompt), { status: 0 })
  assert.equal(submissions.length, 1)
  assert.equal((await client.submit(ref, prompt)).state, 'running')
  assert.deepEqual(submissions[0], submissions[1])
  assert.equal((await client.cancel(ref)).state, 'cancelled')
  assert.equal((await client.result(ref)).state, 'cancelled')
})

test('relay status codes reach the client and redirects never forward a bearer', async t => {
  let received = false
  const other = await serve(t, (_req, res) => { received = true; reply(res, []) })
  let status = 302
  const origin = await serve(t, (_req, res) => {
    if (status === 302) { res.writeHead(302, { Location: other }); res.end(); return }
    reply(res, {}, status)
  })
  const client = new RelayClient()
  await assert.rejects(client.connect(origin, token()), { status: 0, deliveryUncertain: true })
  assert.equal(received, false)
  for (status of [401, 404, 409, 410, 429]) {
    await assert.rejects(client.connect(origin, token()), { status, deliveryUncertain: false })
    assert.equal(client.account, null)
  }
  for (status of [408, 500, 502, 503, 504]) {
    await assert.rejects(client.connect(origin, token()), { status, deliveryUncertain: true })
    assert.equal(client.account, null)
  }
})
