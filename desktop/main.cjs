const { app, BrowserWindow, ipcMain, session } = require('electron')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const { RelayClient, RelayError, validateRef } = require('./relay.cjs')
const { Bookmarks } = require('./bookmarks.cjs')
const { loadHandbook } = require('./handbook.cjs')

const client = new RelayClient()
const page = path.join(__dirname, 'index.html')
const pageUrl = pathToFileURL(page).href
const smoke = process.argv.includes('--smoke-test')
const primary = smoke || app.requestSingleInstanceLock()
let window
let bookmarks
let current
let submitting
let smokeTimer
function sameTask(a, b) {
  return a && b && a.scope === b.scope && a.device === b.device && a.session === b.session && a.task === b.task
}
function requireCurrent(ref) {
  validateRef(ref)
  if (ref.scope !== client.account?.scope || !sameTask(ref, current)) throw new RelayError(404)
}

const operations = {
  handbook() {
    const directory = app.isPackaged ? path.join(process.resourcesPath, 'handbook') : path.join(__dirname, '..', 'docs')
    return loadHandbook(directory)
  },
  async connect(origin, credential) {
    current = null
    submitting = null
    const devices = await client.connect(origin, credential)
    const saved = bookmarks.get(client.account.scope)
    current = saved && devices.includes(saved.device) ? saved : null
    return { devices, saved: current }
  },
  disconnect() { current = null; submitting = null; client.disconnect() },
  prepare(device) { return client.prepare(device) },
  async submit(ref, prompt) {
    if (ref?.scope !== client.account?.scope || !client.account?.devices?.has(ref?.device)) throw new RelayError(404)
    validateRef(ref)
    if (submitting) throw new RelayError(429)
    // Preserve the new ID across a crash while the visible task continues polling.
    const next = sameTask(current, ref) ? current : { ...ref, after: 0 }
    bookmarks.set(next, next.after)
    const { promise: settled, resolve } = Promise.withResolvers()
    submitting = settled
    try {
      const data = await client.submit(ref, prompt)
      if (submitting === settled) current = next
      return data
    } catch (error) {
      if (submitting === settled) {
        if (error.deliveryUncertain) current = next
        else if (current) bookmarks.set(current, current.after)
        else bookmarks.remove(ref.scope)
      }
      throw error
    } finally {
      if (submitting === settled) submitting = null
      resolve()
    }
  },
  events(ref, after) { requireCurrent(ref); return client.events(ref, after) },
  async checkpoint(ref, after) {
    // During dispatch the single on-disk bookmark holds the new ID for recovery.
    // A visible task can keep reading, but acknowledge its cursor only once it is durable.
    while (submitting) {
      requireCurrent(ref)
      await submitting
    }
    requireCurrent(ref)
    if (!Number.isSafeInteger(after) || after < current.after) throw new RelayError(400)
    if (after > current.after) {
      bookmarks.set(ref, after)
      current = { ...current, after }
    }
  },
  result(ref) { requireCurrent(ref); return client.result(ref) },
  cancel(ref) { requireCurrent(ref); return client.cancel(ref) }
}

function register() {
  for (const [name, operation] of Object.entries(operations)) {
    ipcMain.handle('relay:' + name, async (event, ...args) => {
      try {
        if (!window || event.sender !== window.webContents || event.senderFrame !== window.webContents.mainFrame ||
            event.senderFrame.url !== pageUrl) throw new RelayError(403)
        return { ok: true, data: await operation(...args) }
      } catch (error) {
        return { ok: false, status: error instanceof RelayError ? error.status : -1,
          deliveryUncertain: error instanceof RelayError && error.deliveryUncertain,
          message: error instanceof RelayError ? error.message :
            name === 'handbook' ? '未能读取随应用安装的手册' : '本机未能保存或读取任务进度' }
      }
    })
  }
}
async function openWindow() {
  window = new BrowserWindow({ width: 960, height: 770, minWidth: 590, minHeight: 520,
    show: !smoke, backgroundColor: '#f6f7f5', autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), sandbox: true,
      contextIsolation: true, nodeIntegration: false, devTools: !app.isPackaged } })
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  window.webContents.on('will-navigate', event => event.preventDefault())
  window.webContents.on('will-attach-webview', event => event.preventDefault())
  window.on('closed', () => { client.disconnect(); current = null; window = null })
  await window.loadFile(page)
  if (smoke) {
    const ready = await window.webContents.executeJavaScript(
      "Boolean(document.querySelector('#connect') && window.desktopReady && typeof window.bridge.connect === 'function')")
    clearTimeout(smokeTimer)
    if (ready) console.log('PASS desktop window rendered')
    app.exit(ready ? 0 : 1)
  }
}

if (!primary) app.quit()
if (smoke) smokeTimer = setTimeout(() => app.exit(1), 20000)
app.on('second-instance', () => {
  if (window?.isMinimized()) window.restore()
  window?.focus()
})
if (primary) app.whenReady().then(async () => {
  bookmarks = new Bookmarks(path.join(app.getPath('userData'), 'task-bookmarks.json'))
  session.defaultSession.setPermissionRequestHandler((_wc, _permission, callback) => callback(false))
  register()
  await openWindow()
}).catch(() => { console.error('Desktop startup failed'); app.exit(1) })
app.on('window-all-closed', () => app.quit())
