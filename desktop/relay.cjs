const { createHash, randomUUID } = require('node:crypto')

const devicePattern = /^[A-Za-z0-9_-]{1,64}$/
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const states = new Set(['queued', 'running', 'succeeded', 'cancelled', 'failed', 'unknown'])
const eventKinds = new Set([...states, 'text', 'cancelling'])
const byStatus = {
  400: '请求或进度游标无效', 401: '账号凭据无效，请重新连接', 404: '设备或任务不可见',
  409: '设备实例已更新，或任务 ID 与请求冲突', 410: '任务记录已过期',
  413: '任务文本太长', 429: '设备正忙或已达到请求额度',
  502: '中继未取得有效设备应答', 503: '设备服务暂时不可用'
}
class RelayError extends Error {
  constructor(status, message) {
    super(message || byStatus[status] || '中继请求失败')
    this.status = status
    this.deliveryUncertain = status === 0 || status === 408 || (status >= 500 && status < 600)
  }
}
function validateRef(ref) {
  if (!ref || typeof ref.device !== 'string' || !devicePattern.test(ref.device) ||
      typeof ref.session !== 'string' || !uuid.test(ref.session) || typeof ref.task !== 'string' || !uuid.test(ref.task)) {
    throw new RelayError(400)
  }
}
function originOf(value) {
  let url
  try { url = new URL(value) } catch { throw new RelayError(400, '中继地址无效') }
  if (!(url.protocol === 'https:' || (url.protocol === 'http:' && url.hostname === '127.0.0.1')) ||
      url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new RelayError(400, '请输入 HTTPS 中继地址或本机 127.0.0.1 的 HTTP 地址')
  }
  return url.origin
}
async function boundedJson(response) {
  if (!response.body) throw new RelayError(502)
  let size = 0
  const chunks = []
  for await (const part of response.body) {
    size += part.length
    if (size > 128 * 1024) throw new RelayError(502)
    chunks.push(part)
  }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')) }
  catch { throw new RelayError(502) }
}
class RelayClient {
  constructor() { this.account = null }

  disconnect() {
    this.account?.controller.abort()
    this.account = null
  }

  async connect(address, credential) {
    this.disconnect()
    const origin = originOf(address)
    if (typeof credential !== 'string' || !/^[A-Za-z0-9_-]{32,256}$/.test(credential)) {
      throw new RelayError(400, '请输入已配发的账号凭据')
    }
    const scope = createHash('sha256').update(origin + '\n' + credential).digest('hex')
    const account = { origin, credential, scope, controller: new AbortController() }
    this.account = account
    try {
      const devices = await this.request('/v1/devices')
      if (!Array.isArray(devices) || devices.some(id => typeof id !== 'string' || !devicePattern.test(id))) {
        throw new RelayError(502)
      }
      account.devices = new Set(devices)
      return devices
    } catch (error) {
      if (this.account === account) this.disconnect()
      throw error
    }
  }

  async request(path, method = 'GET', payload) {
    const account = this.account
    if (!account) throw new RelayError(401)
    const headers = { Authorization: 'Bearer ' + account.credential }
    if (payload !== undefined) headers['Content-Type'] = 'application/json'
    const signal = AbortSignal.any([account.controller.signal, AbortSignal.timeout(12000)])
    try {
      const response = await fetch(account.origin + path, {
        method, headers, signal, redirect: 'error',
        body: payload === undefined ? undefined : JSON.stringify(payload)
      })
      if (!response.ok) {
        await response.body?.cancel()
        throw new RelayError(response.status)
      }
      const data = await boundedJson(response)
      if (this.account !== account) throw new RelayError(401)
      return data
    } catch (error) {
      if (this.account !== account) throw new RelayError(401)
      if (error instanceof RelayError) throw error
      throw new RelayError(0, '连接中断或超时')
    }
  }

  async prepare(device) {
    if (!this.account?.devices?.has(device)) throw new RelayError(404)
    const scope = this.account.scope
    const state = await this.request('/v1/devices/' + device + '/state')
    if (state?.device !== device || !uuid.test(state.session)) throw new RelayError(502)
    return { device, session: state.session, task: randomUUID(), scope }
  }

  async operation(ref, suffix, method, payload) {
    validateRef(ref)
    if (!this.account || ref.scope !== this.account.scope || !this.account.devices?.has(ref.device)) {
      throw new RelayError(404)
    }
    const path = '/v1/devices/' + ref.device + '/sessions/' + ref.session + '/tasks/' + ref.task
    const data = await this.request(path + suffix, method, payload)
    if (data?.device !== ref.device || data.session !== ref.session || data.task !== ref.task ||
        !states.has(data.state)) throw new RelayError(502)
    return data
  }

  submit(ref, prompt) {
    if (typeof prompt !== 'string' || !prompt.trim() || !prompt.isWellFormed() ||
        prompt.includes('\0') || prompt.length > 2048 || /^[!/]/.test(prompt.trimStart())) {
      throw new RelayError(400, '请输入 1 至 2048 个 UTF-16 单元的文本，开头请勿使用 / 或 !')
    }
    return this.operation(ref, '', 'PUT', { prompt })
  }

  async events(ref, after) {
    if (!Number.isSafeInteger(after) || after < 0) throw new RelayError(400)
    const page = await this.operation(ref, '/events?after=' + after, 'GET')
    if (!Number.isSafeInteger(page.first) || page.first < 1 || typeof page.more !== 'boolean' ||
        page.lost !== (after < page.first - 1) || !Array.isArray(page.events) || page.events.length > 16 ||
        (!page.events.length && (page.lost || page.more))) throw new RelayError(502)
    let last = page.lost ? page.first - 1 : after
    for (const event of page.events) {
      if (event?.seq !== ++last || !eventKinds.has(event.kind) ||
          (event.kind === 'text' && (typeof event.text !== 'string' || event.text.length > 256))) throw new RelayError(502)
    }
    if (page.next !== last) throw new RelayError(502)
    return page
  }

  async result(ref) {
    const data = await this.operation(ref, '/result', 'GET')
    if (data.state === 'succeeded' && typeof data.text !== 'string') throw new RelayError(502)
    return data
  }

  cancel(ref) { return this.operation(ref, '/cancel', 'POST') }
}

module.exports = { RelayClient, RelayError, validateRef }
