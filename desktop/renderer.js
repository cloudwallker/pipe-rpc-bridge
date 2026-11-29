'use strict'
const el = id => document.getElementById(id)
const stateLabels = { queued: '排队中', running: '执行中', succeeded: '完成', failed: '失败',
  cancelled: '已取消', unknown: '结果未知' }
let generation = 0
let watchId = 0
let task = null
let after = 0
let displayedPage = null
let sending = false
let unconfirmedPrompt = null
let draftVersion = 0
let browsing = false
const handbook = new Map()
const promptLimit = 2048
const wait = ms => new Promise(resolve => setTimeout(resolve, ms))

async function invoke(name, ...args) {
  const response = await window.bridge[name](...args)
  if (!response.ok) {
    const error = new Error(response.message)
    error.status = response.status
    error.deliveryUncertain = response.deliveryUncertain
    throw error
  }
  return response.data
}
function notice(value) { el('notice').textContent = value }
function draftText() {
  const excerpt = handbook.get(el('handbookTopic').value)
  const input = el('prompt').value
  if (!excerpt) return input
  return input.trim() ? excerpt + '\n问题：' + input + '\n' : excerpt
}
function updateSendButton() {
  el('send').disabled = browsing || sending || unconfirmedPrompt !== null || !el('device').value ||
    draftText().length > promptLimit
}
function renderDraft() {
  const hasTopic = handbook.has(el('handbookTopic').value)
  const text = draftText()
  const remaining = promptLimit - text.length
  el('promptLabel').textContent = hasTopic ? '补充问题（可选）' : '任务文本'
  el('prompt').placeholder = hasTopic ? '写下你想结合这段资料了解的问题' : '写下需要这台设备处理的文本'
  el('prompt').setAttribute('aria-invalid', String(remaining < 0))
  el('promptRemaining').textContent = remaining < 0 ?
    '超出 ' + (-remaining) + ' 个 UTF-16 单元' : '剩余 ' + remaining + ' 个 UTF-16 单元'
  el('promptRemaining').classList.toggle('over-limit', remaining < 0)
  el('handbookPreview').value = text
  updateSendButton()
}
function clearDraft() {
  draftVersion++
  el('handbookTopic').value = ''
  el('prompt').value = ''
  el('previewPanel').open = false
  renderDraft()
}
async function loadHandbook() {
  const select = el('handbookTopic')
  try {
    const topics = await invoke('handbook')
    for (const { key, title, text } of topics) {
      handbook.set(key, text)
      select.add(new Option(title, key))
    }
    select.disabled = false
    el('browseHandbook').disabled = el('connect').querySelector('button').disabled
  } catch {
    select.options[0].text = '手册未载入，可发送自由文本'
    el('browseHandbook').textContent = '离线手册暂不可用'
  }
}
function editDraft() {
  draftVersion++
  renderDraft()
}
el('prompt').addEventListener('input', editDraft)
el('handbookTopic').addEventListener('change', editDraft)
el('device').addEventListener('change', editDraft)
function setReaderMode(open) {
  browsing = open
  el('workspaceTitle').textContent = open ? '离线查阅手册' : '远程任务'
  el('workspace').classList.toggle('reader', open)
  el('workspace').hidden = !open
  el('login').hidden = open
  el('backToLogin').hidden = !open
  el('deviceField').hidden = el('send').hidden = open
  clearDraft()
  notice('')
  if (open) {
    el('handbookTopic').value = 'overview'
    el('previewPanel').open = true
    renderDraft()
    el('handbookTopic').focus()
  } else {
    el('browseHandbook').focus()
  }
}
el('browseHandbook').addEventListener('click', () => { setReaderMode(true) })
el('backToLogin').addEventListener('click', () => { setReaderMode(false) })
function resetTask() {
  watchId++
  task = null
  unconfirmedPrompt = null
  after = 0
  displayedPage = null
  el('task').hidden = true
  for (const id of ['identity', 'progress', 'result', 'gap', 'state']) el(id).textContent = ''
  el('gap').hidden = true
  el('resultPanel').hidden = true
  el('resume').hidden = true
  el('retrySubmit').hidden = true
  el('cancel').disabled = false
}
function showTask(ref, cursor) {
  resetTask()
  task = ref
  after = cursor
  el('identity').textContent = ref.device + ' · ' + ref.task
  el('task').hidden = false
  if (cursor > 0) {
    el('gap').textContent = '从第 ' + cursor + ' 条后续读。任务结束后可查看完整结果。'
    el('gap').hidden = false
  }
}
function signOut(message = '') {
  generation++
  sending = false
  resetTask()
  el('credential').value = ''
  el('device').replaceChildren()
  clearDraft()
  el('workspace').hidden = el('disconnect').hidden = true
  el('login').hidden = false
  el('connect').querySelector('button').disabled = false
  el('browseHandbook').disabled = !handbook.size
  notice(message)
  return invoke('disconnect').catch(() => {})
}
function showError(error) {
  if (error.status === 401) { void signOut(error.message); return }
  notice(error.message)
}

function renderPage(page) {
  if (page.lost) {
    el('gap').textContent = '较早的执行进度已过期。任务结束后可查看完整结果。'
    el('gap').hidden = false
  }
  for (const event of page.events) {
    if (event.kind === 'text') el('progress').append(document.createTextNode(event.text))
  }
  el('state').textContent = stateLabels[page.state]
}

async function watch() {
  const id = ++watchId
  const ref = task
  if (!ref) return
  let retryDelay = 500
  let retryNotice = ''
  el('resume').hidden = true
  while (id === watchId) {
    try {
      if (!displayedPage) {
        const page = await invoke('events', ref, after)
        if (id !== watchId) return
        // An event page confirms the original submission reached the device.
        unconfirmedPrompt = null
        el('retrySubmit').hidden = true
        updateSendButton()
        renderPage(page)
        displayedPage = page
      }
      if (retryNotice && el('notice').textContent === retryNotice) notice('')
      retryNotice = ''
      const page = displayedPage
      if (page.next !== after) {
        await invoke('checkpoint', ref, page.next)
        if (id !== watchId) return
        after = page.next
      }
      displayedPage = null
      if (page.more) { retryDelay = 500; continue }
      if (page.state === 'queued' || page.state === 'running') { retryDelay = 500; await wait(350); continue }
      const result = await invoke('result', ref)
      if (id !== watchId) return
      el('result').textContent = result.text ?? [stateLabels[result.state], result.error].filter(Boolean).join(' · ')
      el('resultPanel').hidden = false
      el('cancel').disabled = true
      return
    } catch (error) {
      if (id !== watchId) return
      if (error.deliveryUncertain || error.status === 429) {
        retryNotice = error.message + '，正在重新获取进度。'
        notice(retryNotice)
        await wait(retryDelay)
        retryDelay = Math.min(retryDelay * 2, 5000)
        continue
      }
      showError(error)
      if (id !== watchId) return
      if (error.status === 404 && unconfirmedPrompt !== null) {
        notice('尚未找到这份任务。可以继续查询，或用原任务 ID 和原文重新提交。')
        el('retrySubmit').hidden = false
      }
      const expired = [409, 410].includes(error.status)
      if (expired) {
        unconfirmedPrompt = null
        updateSendButton()
      }
      el('resume').hidden = expired
      el('cancel').disabled = true
      return
    }
  }
}
el('connect').addEventListener('submit', async event => {
  event.preventDefault()
  const gen = ++generation
  const button = el('connect').querySelector('button')
  button.disabled = true
  el('browseHandbook').disabled = true
  const token = el('credential').value
  el('credential').value = ''
  notice('正在连接…')
  try {
    const { devices, saved } = await invoke('connect', el('origin').value, token)
    if (gen !== generation) return
    for (const device of devices) el('device').add(new Option(device, device))
    el('login').hidden = true
    el('workspace').hidden = el('disconnect').hidden = false
    updateSendButton()
    notice(devices.length ? '' : '此账号尚未登记设备。')
    if (saved) { el('device').value = saved.device; showTask(saved, saved.after); void watch() }
  } catch (error) { if (gen === generation) showError(error) }
  finally {
    if (gen === generation) {
      button.disabled = false
      el('browseHandbook').disabled = !handbook.size
    }
  }
})
el('disconnect').addEventListener('click', () => { void signOut() })
el('compose').addEventListener('submit', async event => {
  event.preventDefault()
  if (browsing || sending || unconfirmedPrompt !== null || !el('device').value) return
  const gen = generation
  const version = draftVersion
  const prompt = draftText()
  if (!prompt.trim()) { notice('请输入任务文本'); return }
  if (prompt.length > promptLimit) { renderDraft(); return }
  sending = true
  el('send').disabled = true
  let ref
  try {
    ref = await invoke('prepare', el('device').value)
    if (gen !== generation) return
    await invoke('submit', ref, prompt)
    if (gen !== generation) return
    showTask(ref, 0)
    notice('')
    if (draftVersion === version) clearDraft()
    void watch()
  } catch (error) {
    if (gen !== generation) return
    if (ref && error.deliveryUncertain) {
      showTask(ref, 0)
      unconfirmedPrompt = prompt
      if (draftVersion === version) clearDraft()
      notice('提交回执未确认，正在按原任务 ID 查询。')
      void watch()
    } else showError(error)
  } finally {
    if (gen === generation) { sending = false; updateSendButton() }
  }
})
el('resume').addEventListener('click', () => { if (task) { el('cancel').disabled = false; void watch() } })
el('retrySubmit').addEventListener('click', async () => {
  const ref = task
  const gen = generation
  if (!ref || sending || unconfirmedPrompt === null) return
  sending = true
  el('send').disabled = true
  el('retrySubmit').hidden = true
  try {
    await invoke('submit', ref, unconfirmedPrompt)
    if (gen !== generation || task !== ref) return
    unconfirmedPrompt = null
    el('cancel').disabled = false
    notice('')
    void watch()
  } catch (error) {
    if (gen !== generation || task !== ref) return
    showError(error)
    if (error.deliveryUncertain || error.status === 429) void watch()
    else if ([409, 410].includes(error.status)) unconfirmedPrompt = null
    else if (unconfirmedPrompt !== null) el('retrySubmit').hidden = false
  } finally {
    if (gen === generation) { sending = false; updateSendButton() }
  }
})
el('cancel').addEventListener('click', async () => {
  const ref = task
  const gen = generation
  if (!ref) return
  el('cancel').disabled = true
  try {
    await invoke('cancel', ref)
    if (gen === generation && task === ref) notice('已请求取消，正在确认最终状态。')
  } catch (error) {
    if (gen === generation && task === ref) { el('cancel').disabled = false; showError(error) }
  }
})
renderDraft()
void loadHandbook()
window.desktopReady = true
