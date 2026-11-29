const fs = require('node:fs')
const { dirname } = require('node:path')
const { randomUUID } = require('node:crypto')
const { validateRef } = require('./relay.cjs')

class Bookmarks {
  constructor(file) { this.file = file }

  read() {
    try {
      const data = JSON.parse(fs.readFileSync(this.file, 'utf8'))
      return Array.isArray(data) ? data : []
    } catch (error) {
      if (error.code === 'ENOENT' || error instanceof SyntaxError) return []
      throw error
    }
  }

  get(scope) {
    const item = this.read().find(row => row?.scope === scope)
    if (!item) return null
    try { validateRef(item) } catch { return null }
    if (!Number.isSafeInteger(item.after) || item.after < 0) return null
    return item
  }

  remove(scope) {
    this.store(this.read().filter(row => row?.scope !== scope))
  }

  set(ref, after) {
    validateRef(ref)
    if (!/^[a-f0-9]{64}$/.test(ref.scope) || !Number.isSafeInteger(after) || after < 0) {
      throw new Error('invalid bookmark')
    }
    const item = { scope: ref.scope, device: ref.device, session: ref.session, task: ref.task, after }
    const others = this.read().filter(row => row?.scope !== ref.scope).slice(-63)
    this.store([...others, item])
  }

  store(rows) {
    fs.mkdirSync(dirname(this.file), { recursive: true, mode: 0o700 })
    const temp = this.file + '.' + randomUUID() + '.tmp'
    fs.writeFileSync(temp, JSON.stringify(rows), { mode: 0o600, flag: 'wx' })
    try { fs.renameSync(temp, this.file) } finally { fs.rmSync(temp, { force: true }) }
  }
}
module.exports = { Bookmarks }
