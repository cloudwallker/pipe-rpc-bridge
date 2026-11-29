'use strict'

const fs = require('node:fs')
const path = require('node:path')

function loadHandbook(directory) {
  const filename = 'technical-reference.zh-CN.md'
  const topics = JSON.parse(fs.readFileSync(path.join(directory, 'project-topics.json'), 'utf8'))
  const lines = fs.readFileSync(path.join(directory, filename), 'utf8').split(/\r\n|\r|\n/)

  return Object.entries(topics).map(([key, heading]) => {
    const start = lines.indexOf(heading)
    if (start === -1) throw new Error('Handbook heading missing')
    const depth = heading.indexOf(' ')
    const nextHeading = new RegExp('^#{1,' + depth + '} ')
    let end = start + 1
    let fence = ''
    for (; end < lines.length; end++) {
      const line = lines[end]
      if (fence) {
        if (line.trimEnd() === fence) fence = ''
      } else if (nextHeading.test(line)) {
        break
      } else {
        fence = line.match(/^(?:`{3,}|~{3,})/)?.[0] || ''
      }
    }
    const section = lines.slice(start + 1, end).join('\n').trim()
    const title = heading.slice(depth + 1)
    const text = `Pipe RPC Bridge · ${title}\n来源：docs/${filename}\n\n${section}\n`
    if (!section || text.length > 2048) throw new Error('Invalid handbook section')
    return { key, title, text }
  })
}

module.exports = { loadHandbook }
