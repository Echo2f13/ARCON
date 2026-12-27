# ARCON on the phone

An Android app of its own (Android 12 or later, made for the Mi 11X). Hold the power button or say "Hey ARCON": what is on the screen goes soft, light gathers from the edges into the orb, and it listens. While it works, only a small ring round the camera stays.

## Build

    python build.py             makes dist/ARCON.apk
    python build.py --install   and puts it on the phone connected by USB (the phone asks, tap Install)
    node check.mjs              tests the page's logic, without a phone, a sound or ARCON

All tools are in `../tools/android`; nothing is installed on the PC. The build runs at the lowest priority and takes about 12 seconds. `home.txt` holds the home server's address, and `key.p12` signs the app: **keep that file**, because Android accepts updates only with the same key.

## Parts

| File | What it does |
| --- | --- |
| `ui/src/app.ts` | Decides what is shown and when it comes and goes |
| `ui/src/gather.ts` | Draws the light, the orb and the ring round the camera |
| `ui/src/ears.ts`, `ui/hold.js` | The microphone. What is said before the line is there is kept and sent on. It is the microphone as it is; while ARCON talks, Android's sound for calls (`node hold_check.mjs` tests it) |
| `../app/ui/src/line.ts` | The line to ARCON, shared with the PC app |
| `Hud.java` | The window over everything, with the blur |
| `Page.java` | The page itself, the small window round the camera, and what the page may ask of the phone |
| `Name.java`, `Ears.java` | Hears "Hey ARCON" on the phone (sherpa-onnx). Nothing leaves the phone before that |
| `Reach.java` | Asks home for orders and brings back what came of them; does the volume |
| `Does.java` | Every other order: open, play, search, call, notifications, flashlight ... The list is at its top |
| `Others.java` | Tells other apps' music from ARCON's own sound, and turns it down while ARCON listens |
| `Notes.java` | Reads notifications and what is playing, only if the user switches it on |
| `Assist.java`, `AssistSessions.java`, `Hears.java` | Make it the phone's assistant. Speech typing in other apps is passed on to Google as before |
| `Check.java`, `Backdrop.java` | Tests over USB, see the top of `Check.java` |
| `mend.py` | Mends the published wake-word model, which stops at the first sound. The build uses it |

## Its name

The model does not hear "Hey ARCON" the way it is written, but as "he harkon" or "hey argan", depending on the voice. So `build.py` lists its spellings (115 by now, 36 for "Hey ARCON" and the others for "Hey Orcon"). The first 36 were chosen with 11 computer voices from the phone (Indian, American, British) and judged with 5 others.

- Test on the phone, silently: `adb shell am instrument -w -e what name -e voices 2 arcon.phone/.Check` (two voices per country; `-e keep 1` keeps the sounds).
- Other spellings without a new app: put a `keywords.txt` like the one in `build/assets/kws` into `Android/data/arcon.phone/files/kws` on the phone and start the app again. Delete the file to go back to the app's own.

## What ARCON does on the phone

Spoken to with "Hey ARCON", everything happens on the phone; "... on my PC" sends it there. From the PC, "... on my phone" works the same way.

| Works | Needs a switch in ARCON's settings on the phone |
| --- | --- |
| Open apps, websites and settings pages, home screen, search in websites, directions | |
| Play, pause, next, previous, resume; volume | What is playing, jump, "from the beginning": *See what plays and what came in* |
| Read and clear notifications | *See what plays and what came in* |
| A call or a WhatsApp message, ready; you press the button | *Contacts*, unless you say the number |
| Battery, storage, memory, warmth, model; flashlight, camera, copy | Brightness: *Change system settings* |
| Let it ring when it is lost | Silent, vibrate, do not disturb: *Do not disturb* |

Since version 9 (`Switches.java`, `Touch.java`; at home `phone_hands.py`): Wi-Fi and Bluetooth directly (that is why the app targets Android 9), and with ARCON switched on under
Accessibility also location, mobile data, hotspot, airplane mode, dark mode, reading mode, battery saver, NFC and sync, closing apps, locking, screenshots, back, scrolling, pressing, typing and reading the screen.
The result is always looked up afterwards, never assumed. It stays out of banking, payment and password apps and out of password fields, and asks before Send, Delete, Pay and the like. What is on the
screen is read only by the model at home. Before it cuts its own line (airplane mode, the only network off) it asks. Not possible: recording the screen, seeing through the camera, switching the phone off.

One order over USB, without home: `adb shell "am instrument -w --no-restart -e what do -e order '{\"what\":\"state\"}' arcon.phone/.Check"`

Contacts' numbers and notifications are never sent to the cloud, and the numbers do not leave the phone at all.

## The phone's volume

"Turn up the volume on my phone" works from the laptop too. The app asks home "is there anything for me?" (`POST /api/phone/next`) and home answers when there is, or after nine minutes with nothing. So nothing on the phone can be reached from outside. ARCON's side is `voice-test/phone.py`, which also decides which device is meant:

- A named device wins ("my phone", "the laptop"). One program ("Discord is too loud") is always on the PC.
- "A bit more" and "put it back" stay with the device that was changed last.
- Everything else is for the device you speak to. Exception: from the phone, "turn the music down" is for the PC while the PC plays something.
- It reaches the phone only while "Hey ARCON" is switched on or the app is open.
- Test on the phone, without a sound: `adb shell am instrument -w -e what sound arcon.phone/.Check`. The volume moves for a second and goes back. The test stops the app, and Android may not start it again by itself. Then install the app again (`adb install -r dist/ARCON.apk`, tap Install), or open ARCON once.

## Good to know

- Only `/api/` goes over the network, to the home server through Tailscale. The page's files are in the app.
- The microphone is on only while ARCON listens. "Hey ARCON" is off until it is switched on in the app's settings. Then the phone listens for the name all the time, on the phone itself.
- On a locked phone it does what is fine for whoever holds it (`voice-test/locked.py`): light, music, volume, timers, weather, questions about the world. For everything else it asks to unlock the phone, and
  then does it without being asked again. Airplane mode on, and location or mobile data off, need the unlocked phone too, because a thief would want them.
- The line is closed when a talk is over and nothing is being worked on. Reminders then still come through the web app, so keep that one.
