'use strict'

const assert = require('node:assert/strict')
const { execFile } = require('node:child_process')
const { randomBytes } = require('node:crypto')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const { setTimeout: sleep } = require('node:timers/promises')
const { promisify } = require('node:util')
const { openClient, connect, submit, waitText } = require('./desktop-ui.cjs')
const { RelayClient } = require('../desktop/relay.cjs')

const exec = promisify(execFile)
const packageName = 'pipe-rpc-desktop'

async function installedVersion() {
  const { stdout } = await exec('dpkg-query', ['-W', '-f=${db:Status-Status} ${Version}', packageName])
  const [state, version] = stdout.trim().split(' ')
  assert.equal(state, 'installed')
  return version
}

function makeJob(device, x, y) {
  const tag = randomBytes(4).toString('hex')
  return { ...device, tag, prompt: `工单 ${tag}：计算 ${x} 加 ${y}。`,
    answer: `${tag} progress; sum = ${x + y}.` }
}

async function release(job) {
  await fs.writeFile(path.join(job.work, job.tag + '.release'), '', { flag: 'wx' })
}

async function firstPage(page, job, origin, profile) {
  await page.waitForFunction(tag => document.querySelector('#progress').textContent.includes(tag), job.tag)
  assert.equal(await page.locator('#state').textContent(), '执行中')
  const prefix = await page.locator('#progress').textContent()
  assert(job.answer.startsWith(prefix) && prefix.length < job.answer.length)
  const identity = await page.locator('#identity').textContent()
  const observer = new RelayClient()
  const file = path.join(profile, 'task-bookmarks.json')
  try {
    await observer.connect(origin, job.key)
    const end = Date.now() + 10000
    while (Date.now() < end) {
      const records = JSON.parse(await fs.readFile(file, 'utf8'))
      assert.equal(records.length, 1)
      const [ref] = records
      assert.equal(ref.device, job.device)
      assert.equal(identity, job.device + ' · ' + ref.task)
      const events = await observer.events(ref, 0)
      const text = events.events.filter(e => e.kind === 'text').map(e => e.text).join('')
      if (events.state === 'running' && !events.more && ref.after === events.next && text === prefix) {
        return { ref, prefix, identity }
      }
      await sleep(50)
    }
    throw new Error('The text cursor was not checkpointed before shutdown')
  } finally { observer.disconnect() }
}

async function checkModelCalls(job) {
  const calls = (await fs.readFile(path.join(job.work, 'calls.jsonl'), 'utf8')).trim().split('\n').map(JSON.parse)
  assert.deepEqual(calls.map(c => c.input), [job.prompt])
}

async function main() {
  const from = process.env.UI_FROM_VERSION, to = process.env.UI_TO_VERSION
  assert.match(from || '', /^\d+\.\d+\.\d+$/)
  assert.match(to || '', /^\d+\.\d+\.\d+$/)
  await exec('dpkg', ['--compare-versions', from, 'lt', to])
  assert.equal(await installedVersion(), from)
  assert.notEqual(process.getuid(), 0, 'Run the graphical clients as an ordinary user')
  const chunks = []
  for await (const chunk of process.stdin) chunks.push(chunk)
  const { origin, devices } = JSON.parse(Buffer.concat(chunks).toString('utf8'))
  assert.equal(devices.length, 2)
  const a = makeJob(devices[0], 19, 23), b = makeJob(devices[1], 203, 71)
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'desktop-upgrade-'))
  const profileA = path.join(tmp, 'first'), profileB = path.join(tmp, 'second')
  const apps = new Set()
  async function launch(profile, version) {
    const { app, page } = await openClient(profile, true)
    apps.add(app)
    const info = await app.evaluate(({ app }) => [app.getVersion(), app.getPath('userData')])
    assert.deepEqual(info, [version, profile])
    return { app, page }
  }
  try {
    const oldA = await launch(profileA, from)
    const oldB = await launch(profileB, from)
    await Promise.all([connect(oldA.page, origin, a.device, a.key), connect(oldB.page, origin, b.device, b.key)])
    await Promise.all([submit(oldA.page, a.prompt), submit(oldB.page, b.prompt)])
    const [startA, startB] = await Promise.all([firstPage(oldA.page, a, origin, profileA),
      firstPage(oldB.page, b, origin, profileB)])
    assert.notEqual(startA.ref.session, startB.ref.session)
    assert.notEqual(startA.ref.scope, startB.ref.scope)
    console.log('PASS both installed ' + from + ' clients displayed their own live Pi text and saved the matching cursors')

    const processA = oldA.app.process()
    const pidB = oldB.app.process().pid
    await oldA.app.close()
    apps.delete(oldA.app)
    assert(processA.exitCode !== null || processA.signalCode !== null, 'First client still running')

    // The disposable test host has already authenticated and downloaded the candidate.
    await exec('sudo', ['-n', 'apt-get', '-y', '--only-upgrade', 'install', packageName + '=' + to],
      { timeout: 75000 })
    assert.equal(await installedVersion(), to)
    assert.equal(await oldB.app.evaluate(() => process.pid), pidB)
    assert.equal(await oldB.page.locator('#state').textContent(), '执行中')
    await release(b)
    await waitText(oldB.page, '#result', b.answer)
    assert.equal(await oldB.page.locator('#progress').textContent(), b.answer)
    console.log('PASS APT upgraded ' + from + ' to ' + to + '; the other account stayed in its original process and received 274')

    const newA = await launch(profileA, to)
    assert.notEqual(newA.app.process().pid, processA.pid)
    await connect(newA.page, origin, a.device, a.key)
    await waitText(newA.page, '#identity', startA.identity)
    await waitText(newA.page, '#state', '执行中')
    assert.match(await newA.page.locator('#gap').textContent(), new RegExp('第 ' + startA.ref.after + ' 条后续读'))
    assert.equal(await newA.page.locator('#progress').textContent(), '')
    await release(a)
    await waitText(newA.page, '#result', a.answer)
    assert.equal(startA.prefix + await newA.page.locator('#progress').textContent(), a.answer)
    const [restored] = JSON.parse(await fs.readFile(path.join(profileA, 'task-bookmarks.json'), 'utf8'))
    assert.deepEqual({ ...restored, after: startA.ref.after }, startA.ref)
    assert(restored.after > startA.ref.after)
    await Promise.all([checkModelCalls(a), checkModelCalls(b)])
    console.log('PASS new installed client resumed the same device, session, task and cursor, received 42 without replay; one Pi call per account')
  } finally {
    await Promise.allSettled([...apps].map(app => app.close()))
    await fs.rm(tmp, { recursive: true, force: true, maxRetries: 4, retryDelay: 200 })
  }
}
main().catch(error => { console.error(error.message); process.exitCode = 1 })
