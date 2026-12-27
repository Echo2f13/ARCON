<div align="center">

# ARCON

**A voice assistant that lives on your PC and your phone. Say what you want, and it does it.**

It hears you, plans the steps, carries them out, and tells you honestly what worked. Hearing and speaking run on your own computer. A free NVIDIA key makes it smarter, and it works without one too.

<img src="docs/working.png" width="820" alt="ARCON's blue orb over a desktop, with a glowing line for each task it is working on" />

*The interface design, with sample content. You can play with it yourself: open [`design/hud/index.html`](design/hud/index.html).*

</div>

---

> [!IMPORTANT]
> **Please read this first.** ARCON can click, type, move files, and control your PC and phone when you ask it to. It asks before risky steps such as deleting, sending or shutting down, but it can still mishear you. With an NVIDIA key, what you say to it is also sent to NVIDIA as text: see [Privacy](#privacy). This is a personal project built around one Windows laptop, one Android phone and one home server, so expect to adjust things for yours.

---

## What it does

Talk normally. One sentence can hold several wishes, and you can keep talking while it works.

| | Say something like |
|---|---|
| **Apps and windows** | "Open Chrome, no wait, Firefox" · "put this on the left half" |
| **Music** | "Play Yellow by Coldplay" · "add it to the queue" · "turn it down a bit" |
| **Web search and research** | "Who won the match?" · "research the best free speech models and write me a report" |
| **Reminders and calendar** | "Remind me at six to call the bank" · "am I free on Friday?" |
| **Notes and lists** | "Add milk and eggs to my shopping list" (kept in Obsidian, or as plain text files) |
| **Files and documents** | "Find my resume" · "until when does my contract run?" |
| **Your screen** | "What does this error mean?" · "click the blue button" · "read this page to me" |
| **Coding projects** | "Any uncommitted work?" · "run the tests" · "tell me when the build is done" |
| **PC controls** | "Why is my laptop slow?" · "turn off Bluetooth" · "lock the PC" |
| **Your phone** | "Turn on the flashlight" · "set my phone to 40 percent" |
| **Languages** | "Say that in Telugu" · "be my interpreter, she speaks Spanish" |
| **Routines** | "When I say good night, lock the PC and wake me at 7" |

The full list, with how each part works and how it was tested, is in [`voice-test/README.md`](voice-test/README.md).

### Good manners

- **It says "done" only when it was done.** A step that failed is reported as failed.
- **You can change your mind.** "Turn off the Wi-Fi. No, leave it on" does nothing, and "undo that" takes back the last change where that is possible.
- **It can learn your voice** and ignore everyone else.
- **It remembers** what you tell it to, and forgets it when you ask.

### Platform support

| | Status |
|---|---|
| Windows 11 with an NVIDIA graphics card | ✅ What it is built and tested on (RTX 4060 Laptop, 8 GB) |
| Windows without an NVIDIA card | ⚠️ Speech falls back to the processor. Slower, and hardly tested |
| Android 12 or later | ⚠️ Its own app, made for one phone (Xiaomi Mi 11X, Android 13) |
| Linux home server | ⚠️ Runs there as an optional always-on part. No setup guide yet |
| macOS, iPhone | ❌ |

---

## Install

There is no installer yet, so you run ARCON from source on Windows.

**You need**

- [Git](https://git-scm.com), [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org) 26.1 or later (24.16 or later in the 24 line works too)
- [Ollama](https://ollama.com/download) for Windows, as the standalone zip
- An NVIDIA graphics card with 8 GB, and about 15 GB of free disk space

### 1. Get the code and its parts

```powershell
git clone https://github.com/Echo2f13/ARCON.git
cd ARCON\voice-test
uv sync
cd brain
npm ci
cd ..
web\build.cmd
```

### 2. Add the local model

ARCON keeps its own copy of Ollama, apart from any you already have. Unpack the zip so that `voice-test\ollama\bin\ollama.exe` exists. Then, in `voice-test`:

```powershell
$env:OLLAMA_HOST = "127.0.0.1:11500"
$env:OLLAMA_MODELS = "$PWD\ollama\models"
Start-Process ollama\bin\ollama.exe serve
ollama\bin\ollama.exe pull qwen3.5:4b
```

Close that Ollama window afterwards. ARCON starts it by itself.

### 3. Add a free key (optional, recommended)

```powershell
Copy-Item .env.example .env
```

Get a free key at [build.nvidia.com](https://build.nvidia.com/settings/api-keys) and put it into `.env` as `NVIDIA_API_KEY`. In a small test the cloud model got 20 of 20 everyday questions right, and the local one 13 of 20. Without a key, ARCON uses only the local model.

### 4. Start it

```powershell
uv run start.py
```

Open <http://localhost:7870>, allow the microphone and press **Talk**. The first start downloads the speech models, so it takes longer. Stop it with `Ctrl` `C`.

For an icon on the desktop, run `uv run window.py --icon`.

### Optional: the orb on your desktop

This is the floating orb from the picture. In the `app` folder:

```powershell
npm install
node node_modules/electron/install.js
python build.py
```

Details: [`app/README.md`](app/README.md).

### Optional: the phone app

The phone app talks to an ARCON on a home server over [Tailscale](https://tailscale.com). You have to collect the Android build tools yourself for now; [`phone/build.py`](phone/build.py) shows what it expects in `tools/android`. Details: [`phone/README.md`](phone/README.md).

---

## How to use it

| Do this | What happens |
|---|---|
| Say **"Okay ARCON"** | The PC listens |
| Say **"Hey ARCON"** | The phone listens |
| Press `Ctrl` `Alt` `A`, or click the large orb | The PC listens, without its name |
| Rest the mouse on the orb | Type, mute, conversation and settings |
| Say **"stop"** | It stops talking |
| Say **"go to sleep"** | It ignores everything until you say its name |

"Okay ARCON", the shortcut and the orb need the desktop app. For 25 seconds after an answer you can go on without the name.

<div align="center"><img src="docs/asking.png" width="720" alt="ARCON asks before it moves 48 old installers to the Recycle Bin" /></div>

---

## How it works

```
microphone ─► Whisper ─► planner ─► ARCON's own code ─► your PC, phone, files, the web
                            │                │
                            ▼                ▼
                       cloud model      what really happened
                    (or local model)         │
                                             ▼
speaker ◄── Kokoro voice ◄───────────── the answer
```

1. **Hearing:** [faster-whisper](https://github.com/SYSTRAN/faster-whisper) turns speech into text on your graphics card.
2. **Planning:** simple commands are matched in code. For the rest, a model turns the sentence into steps.
3. **Doing:** ARCON's own code carries out each step and looks at the result. The model can only choose from ARCON's commands; it has no shell.
4. **Talking:** [OpenClaw](https://github.com/openclaw/openclaw) holds the conversation, and [Kokoro](https://github.com/hexgrad/kokoro) speaks the answer.

If the cloud is slow or away, the local model takes over. In tests on 25 December 2026 an ordinary answer typically started 1.6 seconds after the end of the question. The free cloud service sometimes stalls, and then it takes 5 seconds or more.

| Folder | What is in it |
|---|---|
| [`voice-test/`](voice-test) | The heart of ARCON: speech, planning and every ability |
| [`app/`](app) | The orb on the PC (Electron) |
| [`phone/`](phone) | The Android app |
| [`training/`](training) | Training for a small, fast command model (still an experiment) |
| [`design/`](design) | The interface design |
| [`docs/`](docs) | Pictures, and [the story behind the name](docs/ABOUT.md) |

---

## Troubleshooting

**"One part stopped" or "did not start".**
Look in `voice-test/logs`. Each part has its own file: `ollama.log`, `brain.log`, `voice.log` and `relay.log`.

**"Node.js is not installed", or the brain stops at once.**
Check `node --version` against the versions under [Install](#install).

**The page opens, but there is no orb.**
Run `web\build.cmd` in `voice-test`, then reload the page.

**It runs out of graphics memory.**
ARCON uses about 6 to 7 GB. Close games and other programs that use the graphics card.

**It is slow today.**
`logs/relay.log` shows how long NVIDIA took for each answer.

**A payment app on the phone refuses to open.**
Such apps can object to screen access. With one extra permission, which you give once over USB, ARCON switches that access on only for an order and off again right after: `adb shell pm grant arcon.phone android.permission.WRITE_SECURE_SETTINGS`. Not every payment app has been tested.

---

## Privacy

ARCON has no accounts and no server run by this project, and its own code sends no usage reports.

**Stays on your own machines**

- The sound of your voice when you talk to ARCON, and your voice print
- What it reads in your documents, screen, clipboard, camera pictures, notifications and e-mails, and its answers about them. The one exception for the screen: if you say "use the big model", the window's text goes to NVIDIA
- Memory, chats, notes and logs. They are plain files, not encrypted

**Goes out**

| To | What | When |
|---|---|---|
| NVIDIA | What you say, as text, with the recent conversation and what ARCON remembers | Only with a key in `.env` |
| Parallel | Search words | Web searches |
| Open-Meteo, OpenStreetMap | City and place names | Weather and places |
| Shazam | A sound fingerprint | "What song is this?" |
| Microsoft Edge voices | The text to be spoken | Other languages, or if you pick an Edge voice |

Other abilities ask the service they are about, such as Spotify, YouTube or GitHub. Keys live in `voice-test/.env`, which Git ignores. Never commit that file.

---

## Contributing

Issues and pull requests are welcome. Please keep private things out of both: keys, addresses, recordings, and logs with your own conversations in them.

## Credits & license

ARCON stands on other people's work:

- The orb and the window matching are adapted from [Open Ultron](https://github.com/codeWithNitish01/OpenUltron), which builds on [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (both Apache-2.0).
- [OpenClaw](https://github.com/openclaw/openclaw), [Pipecat](https://github.com/pipecat-ai/pipecat), [Ollama](https://github.com/ollama/ollama), [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [Kokoro](https://github.com/hexgrad/kokoro), [Silero VAD](https://github.com/snakers4/silero-vad) and [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) do the heavy lifting.

The full list with licenses is in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

**License: [GPL-3.0-or-later](LICENSE).** Parts taken from other projects keep their own licenses.
