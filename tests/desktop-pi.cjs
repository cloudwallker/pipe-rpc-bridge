const assert = require('node:assert/strict')
const fs = require('node:fs')
const http = require('node:http')
const path = require('node:path')
const { once } = require('node:events')
const { randomBytes, randomUUID } = require('node:crypto')
const { setTimeout: sleep } = require('node:timers/promises')
const { RelayClient } = require('../desktop/relay.cjs')

// Both clients reach the same Java relay. The fixture can cut only the return
// path of the first test account, after its request has actually reached Java.
async function withClientLink(config, run) {
  const upstream = new URL(config.origin)
  assert.equal(upstream.hostname, '127.0.0.1')
  const accounts = config.devices.map(device => 'Bearer ' + device.key)
  const link = { cut: false, droppedPages: 0 }
  const server = http.createServer((req, res) => {
    const account = req.headers.authorization
    if (!accounts.includes(account) || !/^\/v1\/devices(?:\/|$)/.test(req.url)) {
      res.writeHead(404).end()
      return
    }
    const headers = { authorization: account }
    if (req.headers['content-type']) headers['content-type'] = req.headers['content-type']
    const forward = http.request({ hostname: '127.0.0.1', port: upstream.port,
      method: req.method, path: req.url, headers }, reply => {
      if (link.cut && account === accounts[0]) {
        if (reply.statusCode === 200 && req.url.includes('/events?after=')) link.droppedPages++
        reply.resume()
        res.destroy()
        return
      }
      res.writeHead(reply.statusCode, { 'content-type': 'application/json' })
      reply.on('error', () => res.destroy())
      reply.pipe(res)
    })
    forward.on('error', () => res.destroy())
    req.pipe(forward)
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  try {
    await run('http://127.0.0.1:' + server.address().port, link)
  } finally {
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
  }
}

async function observe(client, ref, cursor, ready) {
  let text = ''
  const end = Date.now() + 25000
  while (Date.now() < end) {
    const page = await client.events(ref, cursor)
    assert.equal(page.lost, false)
    text += page.events.filter(e => e.kind === 'text').map(e => e.text).join('')
    cursor = page.next
    if (!page.more && ready(page.state, text)) return { cursor, text }
    if (!page.more) await sleep(50)
  }
  throw new Error('Timed out waiting for desktop progress')
}

async function round(config, clients, origin, link, cancelFirst) {
  const shared = randomUUID()
  const jobs = await Promise.all(config.devices.map(async (device, i) => {
    const ref = await clients[i].prepare(device.device)
    ref.task = shared
    const tag = randomBytes(4).toString('hex')
    const [a, b] = i === 0 ? [19, 23] : [203, 71]
    const prompt = `工单 ${tag}：计算 ${a} 加 ${b}。`
    await clients[i].submit(ref, prompt)
    return { ...device, ref, tag, prompt, answer: `${tag} progress; sum = ${a + b}.` }
  }))
  const first = await Promise.all(jobs.map((j, i) =>
    observe(clients[i], j.ref, 0, (state, text) => state === 'running' && text.includes(j.tag))))
  for (const [i, j] of jobs.entries()) {
    const other = jobs[1 - i]
    assert(first[i].text.length < j.answer.length)
    assert(!first[i].text.includes(other.tag))
    await assert.rejects(clients[i].result(other.ref), e => e.status === 404)
  }
  async function finish(i, state) {
    const j = jobs[i]
    const rest = await observe(clients[i], j.ref, first[i].cursor, s => s === state)
    const result = await clients[i].result(j.ref)
    assert.equal(result.state, state)
    if (state === 'succeeded') {
      assert(rest.cursor > first[i].cursor)
      assert(rest.text.length > 0)
      assert.equal(first[i].text + rest.text, j.answer)
      assert.equal(result.text, j.answer)
    }
    const lines = fs.readFileSync(path.join(j.work, 'calls.jsonl'), 'utf8').trim().split('\n')
    const calls = lines.map(line => JSON.parse(line))
    assert.deepEqual(calls.filter(call => call.tag === j.tag).map(call => call.input), [j.prompt])
    assert(!calls.some(call => call.tag === jobs[1 - i].tag))
  }
  const [a, b] = jobs
  if (cancelFirst) {
    await clients[0].cancel(a.ref)
    fs.writeFileSync(path.join(b.work, b.tag + '.release'), '')
    await Promise.all([finish(0, 'cancelled'), finish(1, 'succeeded')])
    return
  }
  link.cut = true
  const readWhileOffline = () => assert.rejects(clients[0].events(a.ref, first[0].cursor), e => e.status === 0)
  await readWhileOffline()
  assert(link.droppedPages > 0)
  for (const job of jobs) fs.writeFileSync(path.join(job.work, job.tag + '.release'), '')
  await finish(1, 'succeeded')

  // Inspect the relay locally to confirm that A finished before restoring the client link.
  const observer = new RelayClient()
  try {
    await observer.connect(config.origin, a.key)
    const observed = { ...a.ref, scope: observer.account.scope }
    const offline = await observe(observer, observed, first[0].cursor, state => state === 'succeeded')
    assert.equal(first[0].text + offline.text, a.answer)
    assert.equal((await observer.result(observed)).text, a.answer)
  } finally { observer.disconnect() }
  const priorDrops = link.droppedPages
  await readWhileOffline()
  assert(link.droppedPages > priorDrops)
  link.cut = false
  clients[0].disconnect()
  assert.deepEqual(await clients[0].connect(origin, a.key), [a.device])
  await finish(0, 'succeeded')
}

async function main() {
  const config = JSON.parse(fs.readFileSync(0, 'utf8'))
  const clients = config.devices.map(() => new RelayClient())
  try {
    await withClientLink(config, async (origin, link) => {
      await Promise.all(config.devices.map(async (d, i) => {
        assert.deepEqual(await clients[i].connect(origin, d.key), [d.device])
      }))
      await round(config, clients, origin, link, false)
      console.log('PASS interrupted TCP event read: A recovered 42 from its original cursor; B received 274 during the outage; one Pi call each')
      await round(config, clients, origin, link, true)
      console.log('PASS desktop cancellation: first Pi cancelled, peer stream and final result intact')
    })
  } finally { clients.forEach(c => c.disconnect()) }
}
main().catch(error => { console.error(error.message); process.exitCode = 1 })
