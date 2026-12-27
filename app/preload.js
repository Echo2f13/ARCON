// The few things the page may ask of the app.
'use strict';
const { contextBridge, ipcRenderer } = require('electron');

const send = (what) => (value) => ipcRenderer.send(what, value);
contextBridge.exposeInMainWorld('app', {
  solid: send('solid'), focus: send('focus'), away: send('away'), quit: send('quit'), start: send('start'), dropped: send('dropped'),
  settings: (changes) => ipcRenderer.invoke('settings', changes),
  on: (what, job) => { if (['key', 'opened', 'moved', 'leaving'].includes(what)) ipcRenderer.on(what, (_event, value) => job(value)); },
});
