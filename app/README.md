# ARCON's app for the PC

A see-through window over everything else, in which the orb floats. Each task ARCON works on is a glowing nerve with a knot for every finished
step. The design is in `../design/hud`, the orb is Ultron's (`ui/LICENSE-ultron`, `ui/NOTICE-ultron`), the font is Saira (`ui/LICENSE-saira`).

| Do this | What happens |
|---|---|
| Say "Okay ARCON, ..." | It listens and answers. For 25 seconds after an answer the name is not needed. "Hey ARCON" is the phone: the PC leaves that to it while the phone is there |
| Press Ctrl + Alt + A, or click the large orb | It listens, also without its name |
| Rest the mouse on the orb | Type, mute, voice off, conversation, settings |
| Quick click on the small orb | Goes through to the window behind |
| Drag the large orb | It stays there. Drag it over the edge to put it on the other screen |
| Ask "What are you doing?", or click the orb during a task | All tasks with their finished steps |
| Esc | Closes what is open |

- It hides while a game fills the screen, and is not in screenshots or recordings. Both can be changed in its settings.
- What it keeps is in `data/`: settings, and the browser's own files.

## How it is made

- `main.js`: the window. Clicks go through except on something that can be clicked. The page in it can reach only ARCON on this PC
  (`127.0.0.1:7870`); links open in the browser, and the microphone is the only thing it may use.
- `ui/src/app.ts` decides what is shown, `ui/src/web.ts` draws it, `ui/src/line.ts` is the line to ARCON. `../voice-test/board.py` tells it the tasks.
- After a change: close the app, then `python build.py`. It makes `dist/ARCON/ARCON.exe`. Only `ui/app.js`: `python build.py --page`.
- On a new PC first run `npm install` and `node node_modules/electron/install.js` here.
- `ARCON.exe --toggle` shows or hides the orb, `--quit` closes it.
- For tests: `ARCON_APP_TEST=<folder>` keeps the settings there, makes no sound and talks to this PC's ARCON in a test chat.
  `ARCON_APP_HIDDEN=1` shows no window. Add `--use-fake-device-for-media-stream` so that the real microphone is not used.
