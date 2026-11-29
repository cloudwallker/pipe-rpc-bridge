const { contextBridge, ipcRenderer } = require('electron')
const api = {}
for (const name of ['handbook', 'connect', 'disconnect', 'prepare', 'submit', 'events', 'checkpoint', 'result', 'cancel']) {
  api[name] = (...args) => ipcRenderer.invoke('relay:' + name, ...args)
}
contextBridge.exposeInMainWorld('bridge', api)
