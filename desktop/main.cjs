const { app, BrowserWindow, ipcMain, session } = require('electron')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const { RelayClient, RelayError, validateRef } = require('./relay.cjs')
const { Bookmarks } = require('./bookmarks.cjs')

const client = new RelayClient()
const page = path.join(__dirname, 'index.html')
const pageUrl = pathToFileURL(page).href
const smoke = process.argv.includes('--smoke-test')
const primary = smoke || app.requestSingleInstanceLock()
let window
let bookmarks
let current
let smokeTimer
function sameTask(a, b) {
  return a && b && a.scope === b.scope && a.device === b.device && a.session === b.session && a.task === b.task
}
function requireCurrent(ref) {
  validateRef(ref)
  if (ref.scope !== client.account?.scope || !sameTask(ref, current)) throw new RelayError(404)
}

const operations = {
  async connect(origin, credential) {
    current = null
    const devices = await client.connect(origin, credential)
    const saved = bookmarks.get(client.account.scope)
    current = saved && devices.includes(saved.device) ? saved : null
    return { devices, saved: current }
  },
  disconnect() { current = null; client.disconnect() },
  prepare(device) { return client.prepare(device) },
  async submit(ref, prompt) {
    if (ref?.scope !== client.account?.scope || !client.account?.devices?.has(ref?.device)) throw new RelayError(404)
    validateRef(ref)
    // Save before dispatch so an interrupted response can be looked up by the original identity.
    const prior = current
    bookmarks.set(ref, 0)
    current = { ...ref, after: 0 }
    try { return await client.submit(ref, prompt) } catch (error) {
      if (error.status >= 400 && error.status < 500 && sameTask(current, ref)) {
        current = prior
        if (prior) bookmarks.set(prior, prior.after)
        else bookmarks.remove(ref.scope)
      }
      throw error
    }
  },
  events(ref, after) { requireCurrent(ref); return client.events(ref, after) },
  checkpoint(ref, after) {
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
          message: error instanceof RelayError ? error.message : '本机未能保存或读取任务进度' }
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
