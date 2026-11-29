const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { randomBytes, randomUUID } = require('node:crypto')
const { setTimeout: sleep } = require('node:timers/promises')
const { RelayClient } = require('../desktop/relay.cjs')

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

async function round(config, clients, cancelFirst) {
  const shared = randomUUID()
  const jobs = await Promise.all(config.devices.map(async (device, i) => {
    const ref = await clients[i].prepare(device.device)
    ref.task = shared
    const tag = randomBytes(4).toString('hex')
    const [a, b] = i === 0 ? [19, 23] : [203, 71]
    const prompt = `工单 ${tag}：计算 ${a} 加 ${b}。`
    await clients[i].submit(ref, prompt)
    return { ...device, ref, tag, answer: `${tag} progress; sum = ${a + b}.` }
  }))
  const first = await Promise.all(jobs.map((j, i) =>
    observe(clients[i], j.ref, 0, (state, text) => state === 'running' && text.includes(j.tag))))
  for (const [i, j] of jobs.entries()) {
    const other = jobs[1 - i]
    assert(!first[i].text.includes(other.tag))
    await assert.rejects(clients[i].result(other.ref), e => e.status === 404)
    if (cancelFirst && i === 0) await clients[i].cancel(j.ref)
    else {
      clients[i].disconnect()
      await clients[i].connect(config.origin, j.key)
      fs.writeFileSync(path.join(j.work, j.tag + '.release'), '')
    }
  }
  await Promise.all(jobs.map(async (j, i) => {
    const state = cancelFirst && i === 0 ? 'cancelled' : 'succeeded'
    const rest = await observe(clients[i], j.ref, first[i].cursor, s => s === state)
    const result = await clients[i].result(j.ref)
    assert.equal(result.state, state)
    if (state === 'succeeded') {
      assert.equal(first[i].text + rest.text, j.answer)
      assert.equal(result.text, j.answer)
    }
  }))
}

async function main() {
  const config = JSON.parse(fs.readFileSync(0, 'utf8'))
  const clients = config.devices.map(() => new RelayClient())
  try {
    await Promise.all(config.devices.map(async (d, i) => {
      assert.deepEqual(await clients[i].connect(config.origin, d.key), [d.device])
    }))
    await round(config, clients, false)
    console.log('PASS desktop relay clients: same UUID, concurrent Pi streams, resume, exact results 42 and 274')
    await round(config, clients, true)
    console.log('PASS desktop cancellation: first Pi cancelled, peer stream and final result intact')
  } finally { clients.forEach(c => c.disconnect()) }
}
main().catch(error => { console.error(error.message); process.exitCode = 1 })
