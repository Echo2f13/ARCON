// ARCON's app for the PC: a see-through window over everything else, in which the orb floats with its tasks around it.
//
// Clicks go through the window except where something can be clicked. It never takes the keyboard by itself. The page in it
// can reach only ARCON on this PC: every other address is refused, and links open in the browser.
'use strict';
const { app, BrowserWindow, globalShortcut, ipcMain, net, protocol, screen, session, shell } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const PAGE = 'arcon://hud/index.html';
const HOME = app.isPackaged ? path.resolve(path.dirname(process.execPath), '..', '..') : __dirname;
const TEST = process.env.ARCON_APP_TEST; // a folder for the settings of a test, which makes no sound
const ARCON = (TEST && process.env.ARCON_APP_ADDRESS) || 'http://127.0.0.1:7870';
const DATA = TEST || path.join(HOME, 'data');
const SETTINGS = path.join(DATA, 'settings.json');
const DEFAULTS = { x: 0.5, y: 0.4, display: 0, size: 50, shade: 70, games: true, named: true, key: 'Control+Alt+A', captured: false };

fs.mkdirSync(DATA, { recursive: true });
app.setPath('userData', path.join(DATA, 'browser'));
app.setAppUserModelId('ARCON');
app.commandLine.appendSwitch('disable-features', 'CalculateNativeWinOcclusion'); // else it can stop drawing below another window
protocol.registerSchemesAsPrivileged([{ scheme: 'arcon', privileges: { standard: true, secure: true, supportFetchAPI: true } }]);

let win = null;
let settings = { ...DEFAULTS };
try { settings = { ...DEFAULTS, ...JSON.parse(fs.readFileSync(SETTINGS, 'utf8')) }; } catch { /* the first start */ }
let away = false; // out of the way of a game
let hidden = !!(TEST && process.env.ARCON_APP_HIDDEN); // the user hid it

function save(changes) {
  settings = { ...settings, ...changes };
  fs.writeFileSync(`${SETTINGS}.new`, JSON.stringify(settings, null, 2));
  fs.renameSync(`${SETTINGS}.new`, SETTINGS);
}

// -- what the page may load ------------------------------------------------------------------------

const KINDS = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.woff2': 'font/woff2' };
async function serve(request) {
  const url = new URL(request.url);
  if (url.host !== 'hud') return new Response('', { status: 404 });
  if (url.pathname.startsWith('/api/')) {
    const headers = { 'x-arcon': '1' };
    const post = request.method === 'POST';
    if (post) headers['content-type'] = 'application/json';
    try {
      const answer = await net.fetch(ARCON + url.pathname, { method: post ? 'POST' : 'GET', headers, body: post ? await request.text() : undefined });
      return new Response(await answer.text(), { status: answer.status, headers: { 'content-type': 'application/json' } });
    } catch {
      return new Response('{}', { status: 502 }); // ARCON is not running
    }
  }
  const file = path.join(__dirname, 'ui', path.normalize(url.pathname));
  if (!file.startsWith(path.join(__dirname, 'ui') + path.sep) || !KINDS[path.extname(file)]) return new Response('', { status: 404 });
  const answer = await net.fetch(pathToFileURL(file).href);
  return new Response(answer.body, { status: answer.status, headers: { 'content-type': KINDS[path.extname(file)], 'cache-control': 'no-cache' } });
}

// -- the window ------------------------------------------------------------------------------------

function place() {
  const all = screen.getAllDisplays();
  const on = all.find((d) => d.id === settings.display) || screen.getPrimaryDisplay();
  const area = { ...on.workArea };
  if (area.height === on.bounds.height) area.height -= 1; // a hidden taskbar: Windows must not take this for a full-screen program
  win.setBounds(area);
}

function show() {
  if (!win || away || hidden) return win?.hide();
  win.showInactive();
  win.setAlwaysOnTop(true, 'screen-saver');
}

function open() {
  win = new BrowserWindow({
    ...screen.getPrimaryDisplay().workArea,
    title: 'ARCON', icon: path.join(__dirname, 'arcon.ico'),
    transparent: true, backgroundColor: '#00000000', frame: false, hasShadow: false, roundedCorners: false, thickFrame: false,
    resizable: false, movable: false, minimizable: false, maximizable: false, fullscreenable: false,
    skipTaskbar: true, focusable: false, show: false,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), sandbox: true, contextIsolation: true, nodeIntegration: false, backgroundThrottling: false, autoplayPolicy: 'no-user-gesture-required', spellcheck: false },
  });
  win.setIgnoreMouseEvents(true, { forward: true });
  win.setContentProtection(!settings.captured); // not in screenshots, or in the picture ARCON itself takes to read the screen
  win.webContents.setAudioMuted(!!TEST);
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) void shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (event) => event.preventDefault());
  let fell = 0;
  win.webContents.on('render-process-gone', () => { if (fell++ < 5) setTimeout(() => win?.loadURL(PAGE), 1000 * fell); });
  win.on('blur', () => win.setFocusable(false));
  win.on('closed', () => { win = null; app.quit(); });
  win.once('ready-to-show', () => { place(); show(); });
  void win.loadURL(PAGE + (TEST ? '?test' : ''));
}

const tell = (what, ...rest) => win?.webContents.send(what, ...rest);

function takeKey(key) {
  globalShortcut.unregisterAll();
  try { return !key || globalShortcut.register(key, () => { hidden = false; show(); tell('key'); }); } catch { return false; }
}

// -- what the page may ask for -----------------------------------------------------------------------

const ours = (event) => event.senderFrame?.url.startsWith('arcon://hud/');
const on = (what, job) => ipcMain.on(what, (event, ...rest) => { if (win && ours(event)) job(...rest); });
on('solid', (solid) => win.setIgnoreMouseEvents(!solid, solid ? undefined : { forward: true }));
on('focus', (wanted) => {
  if (wanted) { win.setFocusable(true); win.focus(); } else if (win.isFocused()) {
    win.setAlwaysOnTop(false); // blur() gives the keyboard to the window below: without this the taskbar, now the one the user was in
    win.blur();
    show();
  }
});
on('away', (now) => { if (away !== !!now) { away = !!now; show(); } });
on('quit', () => app.quit());
on('start', () => { // ARCON itself, which this app only shows
  const there = path.join(HOME, '..', 'voice-test');
  spawn(path.join(there, '.venv', 'Scripts', 'pythonw.exe'), ['window.py', '--hidden'], { cwd: there, detached: true, stdio: 'ignore' }).unref();
});
on('dropped', () => { // the orb was dragged to the edge: maybe on to the other screen
  const point = screen.getCursorScreenPoint();
  const to = screen.getDisplayNearestPoint(point);
  if (to.id === screen.getDisplayMatching(win.getBounds()).id) return;
  const area = to.workArea;
  save({ display: to.id, x: (point.x - area.x) / area.width, y: (point.y - area.y) / area.height });
  place();
  tell('moved', settings);
});
ipcMain.handle('settings', (event, changes) => {
  if (!ours(event)) return {};
  const wanted = Object.fromEntries(Object.entries(changes || {}).filter(([name, value]) => name in DEFAULTS && typeof value === typeof DEFAULTS[name]));
  if ('key' in wanted && !takeKey(wanted.key)) { takeKey(settings.key); delete wanted.key; }
  if (Object.keys(wanted).length) save(wanted);
  if ('captured' in wanted) win.setContentProtection(!settings.captured);
  return settings;
});

// -- start -----------------------------------------------------------------------------------------

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', (_event, argv) => {
    if (argv.includes('--quit')) return app.quit();
    hidden = argv.includes('--toggle') ? !hidden : false;
    show();
    if (!hidden) tell('opened');
  });
  app.whenReady().then(() => {
    if (process.argv.includes('--quit')) return app.quit(); // it was not running
    protocol.handle('arcon', serve);
    const mic = (contents, permission, media) => contents === win?.webContents && permission === 'media' && !media.includes('video');
    session.defaultSession.setPermissionRequestHandler((contents, permission, done, more) => done(mic(contents, permission, more.mediaTypes || [])));
    session.defaultSession.setPermissionCheckHandler((contents, permission, _origin, more) => mic(contents, permission, [more.mediaType]));
    open();
    takeKey(settings.key);
    for (const change of ['display-added', 'display-removed', 'display-metrics-changed']) screen.on(change, () => { if (win) { place(); tell('moved', settings); } });
  });
  let leaving = false;
  app.on('before-quit', (event) => { // hang up first, or ARCON waits half a minute for a line that is gone
    if (leaving || !win) return;
    event.preventDefault();
    leaving = true;
    tell('leaving');
    setTimeout(() => app.quit(), 300);
  });
  app.on('will-quit', () => globalShortcut.unregisterAll());
}
