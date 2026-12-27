/** ARCON as an app on the phone: its place on the home screen, and notifications while it is closed. */

const HEADERS = { 'x-arcon': '1', 'Content-Type': 'application/json' };
const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

/** The browser's own question about installing, kept until the user presses our button. */
type InstallEvent = Event & { prompt(): Promise<void>; userChoice: Promise<{ outcome: string }> };
let install: InstallEvent | null = null;

window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  install = e as InstallEvent;
  $('install-row').hidden = false;
});
window.addEventListener('appinstalled', () => { $('install-row').hidden = true; });

async function signUp(worker: ServiceWorkerRegistration, hello: boolean) {
  const { key } = await (await fetch('/api/push', { headers: HEADERS })).json();
  const options = { userVisibleOnly: true, applicationServerKey: key };
  let phone: PushSubscription;
  try {
    phone = await worker.pushManager.subscribe(options);
  } catch (e) {
    if ((e as Error).name !== 'InvalidStateError') throw e;
    // It was signed up with another ARCON, for example before the server was set up anew.
    await (await worker.pushManager.getSubscription())?.unsubscribe();
    phone = await worker.pushManager.subscribe(options);
  }
  const r = await fetch(`/api/push?hello=${hello}`, { method: 'POST', headers: HEADERS, body: JSON.stringify(phone) });
  if (!r.ok || !(await r.json()).sent) throw new Error(`Server answered ${r.status}`);
}

async function signOff(worker: ServiceWorkerRegistration) {
  const phone = await worker.pushManager.getSubscription();
  if (!phone) return;
  await fetch('/api/push', { method: 'DELETE', headers: HEADERS, body: JSON.stringify({ endpoint: phone.endpoint }) });
  await phone.unsubscribe();
}

/** Only on the home server's page: the PC shows its own notifications. */
export async function asApp() {
  if (!('serviceWorker' in navigator)) return;
  const worker = await navigator.serviceWorker.register('/sw.js');
  $('install').onclick = async () => {
    await install?.prompt();
    if ((await install?.userChoice)?.outcome === 'accepted') $('install-row').hidden = true;
    install = null;
  };
  if (!('PushManager' in window)) return;

  const box = $<HTMLInputElement>('notify');
  const label = $('notify-text');
  const show = (on: boolean, problem = '') => {
    box.checked = on;
    label.textContent = problem || 'Reminders as notifications';
  };
  const blocked = 'Notifications are blocked. Allow them for ARCON in the phone\'s settings.';
  $('notify-row').hidden = false;
  const known = Notification.permission === 'granted' ? await worker.pushManager.getSubscription() : null;
  show(!!known, Notification.permission === 'denied' ? blocked : '');
  if (known) void navigator.serviceWorker.ready.then((w) => signUp(w, false)).catch(console.error); // the server may have lost it

  box.onchange = async () => {
    const wanted = box.checked;
    box.disabled = true;
    try {
      const ready = await navigator.serviceWorker.ready;
      if (!wanted) { await signOff(ready); show(false); }
      else if (await Notification.requestPermission() !== 'granted') show(false, Notification.permission === 'denied' ? blocked : '');
      else { await signUp(ready, true); show(true); }
    } catch (e) {
      console.error(e);
      show(!wanted, 'That didn\'t work. Please try again.');
    } finally {
      box.disabled = false;
    }
  };
}
