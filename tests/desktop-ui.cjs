'use strict'

const assert = require('node:assert/strict')
const http = require('node:http')
const { randomUUID, randomBytes } = require('node:crypto')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const { once } = require('node:events')
const desktopDir = path.resolve(__dirname, '../desktop')
const { _electron: electron } = require(require.resolve('playwright-core', { paths: [desktopDir] }))

function account(device, prompt, progress, answer) {
  return {
    device, prompt, progress, answer, session: randomUUID(),
    token: randomBytes(32).toString('hex'), tasks: new Map()
  }
}

function makeRelay(accounts) {
  function send(res, status, value) {
    res.writeHead(status, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify(value))
  }
  return http.createServer(async (req, res) => {
    try {
      const user = accounts.find(a => req.headers.authorization === 'Bearer ' + a.token)
      if (!user) return send(res, 401, {})
      const url = new URL(req.url, 'http://127.0.0.1')
      const parts = url.pathname.split('/').filter(Boolean)
      if (parts[0] !== 'v1' || parts[1] !== 'devices') return send(res, 404, {})
      const device = user.device, session = user.session
      if (req.method === 'GET' && parts.length === 2) return send(res, 200, [device])
      if (parts[2] !== device) return send(res, 404, {})
      if (parts[3] === 'state' && req.method === 'GET') return send(res, 200, { device, session })
      if (parts[3] !== 'sessions' || parts[4] !== session || parts[5] !== 'tasks') return send(res, 404, {})
      const task = parts[6], identity = { device, session, task }
      if (user.onRequest && await user.onRequest({ req, url, task, res, send })) return
      if (req.method === 'PUT' && parts.length === 7) {
        let body = ''
        for await (const part of req) body += part
        const { prompt } = JSON.parse(body)
        if (prompt !== user.prompt && prompt !== '等待设备回执') return send(res, 400, {})
        user.tasks.set(task, { prompt, finish: false })
        return send(res, 202, { ...identity, state: 'queued' })
      }
      const record = user.tasks.get(task)
      if (!record) return send(res, 404, {})
      const state = record.finish ? 'succeeded' : 'running'
      if (parts[7] === 'result') return send(res, 200, { ...identity, state, text: user.answer })
      if (parts[7] !== 'events' || req.method !== 'GET') return send(res, 404, {})
      if (record.prompt === '等待设备回执') {
        user.release = () => send(res, 200, { ...identity, state: 'running', first: 1,
          next: 1, lost: false, more: false, events: [{ seq: 1, kind: 'text', text: '旧账号延迟消息' }] })
        return
      }
      const events = [{ seq: 1, kind: 'text', text: user.progress }]
      if (record.finish) events.push({ seq: 2, kind: 'text', text: user.answer })
      const after = Number(url.searchParams.get('after'))
      return send(res, 200, { ...identity, state, first: 1, next: events.length,
        lost: false, more: false, events: events.filter(e => e.seq > after) })
    } catch {
      send(res, 500, {})
    }
  })
}

async function openClient(profile, packaged = process.env.UI_PACKAGED === '1') {
  const args = ['--user-data-dir=' + profile]
  if (packaged) assert.ok(process.env.ELECTRON_EXECUTABLE, 'Provide the installed executable')
  else args.push(desktopDir)
  const app = await electron.launch({ args, chromiumSandbox: true,
    executablePath: process.env.ELECTRON_EXECUTABLE ||
      require(require.resolve('electron', { paths: [desktopDir] })), timeout: 30000 })
  try {
    const page = await app.firstWindow()
    if (packaged) {
      const info = await app.evaluate(({ app }) => ({ packaged: app.isPackaged, appPath: app.getAppPath() }))
      assert.equal(info.packaged, true)
      assert.equal(path.basename(info.appPath), 'app.asar')
    }
    await page.locator('#connect button').waitFor()
    return { app, page }
  } catch (error) {
    await app.close()
    throw error
  }
}

async function connect(page, origin, device, token) {
  await page.locator('#origin').fill(origin)
  await page.locator('#credential').fill(token)
  await page.locator('#connect button').click()
  await page.locator('#workspace').waitFor()
  assert.deepEqual(await page.locator('#device option').allTextContents(), [device])
}

async function submit(page, prompt) {
  await page.locator('#prompt').fill(prompt)
  await page.locator('#send').click()
}

async function waitText(page, id, expected) {
  await page.waitForFunction(([sel, text]) => document.querySelector(sel).textContent === text, [id, expected])
}

async function waitForBookmark(file, after) {
  const deadline = Date.now() + 5000
  do {
    if (JSON.parse(await fs.readFile(file, 'utf8'))[0].after === after) return
    await new Promise(resolve => setTimeout(resolve, 25))
  } while (Date.now() < deadline)
  throw new Error('Expected bookmark was not persisted')
}

async function main() {
  const a = account('studio-linux', '提取发布说明中的三个检查项。',
    '已读取发布说明，正在整理检查项。\n', '检查安装包架构、验证仓库签名、启动桌面客户端。')
  const b = account('office-linux', '整理明天的例会时间。', '已读取会议安排。\n', '明天上午十点召开例会。')
  const server = makeRelay([a, b])
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'pipe-rpc-ui-'))
  const apps = []
  try {
    server.listen(0, '127.0.0.1')
    await once(server, 'listening')
    const origin = 'http://127.0.0.1:' + server.address().port
    const first = await openClient(path.join(tmp, 'first'))
    apps.push(first.app)
    const second = await openClient(path.join(tmp, 'second'))
    apps.push(second.app)
    const pa = first.page, pb = second.page
    await Promise.all([connect(pa, origin, a.device, a.token), connect(pb, origin, b.device, b.token)])
    // Lose A's first submission acknowledgement and the first lookup.
    const submissions = []
    let eventReads = 0
    a.onRequest = ({ req, url, task, res, send }) => {
      if (req.method === 'PUT') {
        submissions.push(task)
        if (submissions.length === 1) { send(res, 504, {}); return true }
      } else if (url.pathname.endsWith('/events') && eventReads++ === 0) {
        send(res, 404, {})
        return true
      }
    }
    await Promise.all([submit(pa, a.prompt), submit(pb, b.prompt)])
    await pa.locator('#retrySubmit').waitFor()
    assert.equal(await pa.locator('#send').isDisabled(), true)
    await pa.locator('#retrySubmit').click()
    await Promise.all([waitText(pa, '#progress', a.progress), waitText(pb, '#progress', b.progress)])
    assert.equal(submissions.length, 2)
    assert.equal(submissions[0], submissions[1])
    console.log('PASS HTTP 504 recovery queries and explicitly retries the same task')
    assert.equal(await pa.locator('#state').textContent(), '执行中')
    assert.equal(await pb.locator('#state').textContent(), '执行中')
    const bookmark = path.join(tmp, 'second', 'task-bookmarks.json')
    await Promise.all([waitForBookmark(path.join(tmp, 'first', 'task-bookmarks.json'), 1),
      waitForBookmark(bookmark, 1)])
    // Keep the second submission pending until the original watch reads its next page.
    let busyResponse
    a.onRequest = ({ req, url, task, res, send }) => {
      if (req.method === 'PUT') {
        busyResponse = () => send(res, 429, {})
        return true
      }
      if (busyResponse && task === submissions[0] && url.pathname.endsWith('/events')) {
        busyResponse()
        busyResponse = null
      }
    }
    await submit(pa, a.prompt)
    await pa.waitForFunction(() => document.querySelector('#notice').textContent.includes('设备正忙'))
    assert.equal(await pa.locator('#resume').isVisible(), false)
    assert.equal(await pa.locator('#cancel').isEnabled(), true)
    a.onRequest = null
    console.log('PASS the original task keeps polling through a second submission rejected as busy')

    // Block B's bookmark update for the terminal page, then restore its previous file.
    const backup = bookmark + '.previous'
    await fs.rename(bookmark, backup)
    await fs.mkdir(bookmark)
    for (const user of [a, b]) {
      assert.equal(user.tasks.size, 1)
      for (const task of user.tasks.values()) task.finish = true
    }
    await pb.locator('#resume').waitFor()
    assert.equal(await pb.locator('#resultPanel').isVisible(), false)
    await fs.rmdir(bookmark)
    await fs.rename(backup, bookmark)
    await pb.locator('#resume').click()
    await Promise.all([waitText(pa, '#result', a.answer), waitText(pb, '#result', b.answer)])
    assert.equal(await pa.locator('#progress').textContent(), a.progress + a.answer)
    assert.equal(await pb.locator('#progress').textContent(), b.progress + b.answer)
    const bookmarks = JSON.parse(await fs.readFile(bookmark, 'utf8'))
    assert.equal(bookmarks[0].after, 2)
    console.log('PASS the failed terminal bookmark is committed on resume without duplicate text')
    console.log('PASS concurrent Electron windows show only their own progress and results')
    if (process.env.UI_SCREENSHOT) {
      await pa.screenshot({ path: process.env.UI_SCREENSHOT, fullPage: true })
    }
    await submit(pa, '等待设备回执')
    const deadline = Date.now() + 9000
    while (!a.release && Date.now() < deadline) await new Promise(r => setTimeout(r, 30))
    assert.equal(typeof a.release, 'function')
    await pa.locator('#disconnect').click()
    await connect(pa, origin, b.device, b.token)
    a.release()
    await pa.locator('#workspace').waitFor()
    await submit(pa, b.prompt)
    await waitText(pa, '#progress', b.progress)
    for (const task of b.tasks.values()) task.finish = true
    await waitText(pa, '#result', b.answer)
    assert.equal(await pa.locator('#progress').textContent(), b.progress + b.answer)
    assert.equal((await pa.locator('body').innerText()).includes('旧账号延迟消息'), false)
    assert.equal((await pa.locator('body').innerText()).includes(a.answer), false)
    console.log('PASS switching accounts clears the previous task and ignores its outstanding response')
  } finally {
    await Promise.allSettled(apps.map(app => app.close()))
    server.closeAllConnections()
    server.close()
    await fs.rm(tmp, { recursive: true, force: true, maxRetries: 4, retryDelay: 200 })
  }
}
module.exports = { openClient, connect, submit, waitText }
if (require.main === module) main().catch(error => { console.error(error.message); process.exitCode = 1 })
