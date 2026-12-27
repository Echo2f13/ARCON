# ARCON voice test

A first working ARCON: talk in the browser, hear it answer. Runs on this PC only.

- Start: double-click **ARCON** on the desktop. Stop: Settings > Stop ARCON on its page, or the icon next to the clock.
- Start with all messages in a terminal: `uv run start.py`, then open http://localhost:7870. Stop: Ctrl+C.
- Make the desktop icon again: `uv run window.py --icon`
- Measure reply delay (while it runs): `uv run measure.py "Kokoro George"`
- Personality: `brain/workspace/SOUL.md`
- Free cloud model: put your own NVIDIA key in `.env` (see `.env.example`). Delete `.env` to use only the local model.
- After changing `web/src`, run `web\build.cmd`.

- See where the time went in each reply: `uv run breakdown.py`

## How it fits together

Browser (Ultron's orb) <-> Pipecat voice server (Whisper small.en, Kokoro George) <-> OpenClaw <-> Ollama (qwen3.5:4b)

Recognition, voice and brain all run on the NVIDIA card (about 6.3 of 8 GB). Without a usable card, recognition and
voice fall back to the processor. That fallback has not been tested since the change.
OpenClaw's shell, file, page-opening and automation tools are off for the model; only web search is on. Apps are opened by
ARCON's own code, not by the model. All servers listen on
127.0.0.1.

## Results, 24 December 2026 (RTX 4060 Laptop, five spoken questions, Kokoro George)

Delay is from the end of your speech to ARCON's first sound.

| | Before | After moving to the card |
|---|---|---|
| Typical delay | 2.4 s | 2.3 s |
| First reply | 3.3 s | 2.7 s |
| Slowest reply | 3.3 s | 2.7 s |
| Voice starts speaking (inside the total) | about 0.7 s | about 0.4 s |

After the history and long-sentence fixes the same test gave 2.1 s typical and 2.3 s slowest. Counting to 100 starts in
about 2.4 s (was 7.8 s).

The test voice often makes ARCON wait an extra 0.4-0.7 s to be sure the question is over. In the user's own live chat
that wait was usually zero.

## Talking naturally

- **Follow-ups** (`followup.py`): "put it at 50 percent", "please open it", "it's R-I-O-T" and "run them again" only make
  sense with what came before. The local model rewrites them as complete commands, in the same quick check that decides about
  a web search, so other answers do not get slower.
- It sees only what you and ARCON said, never web pages or text from the screen, and every name in the command has to come
  from the talk. Locking, closing, clearing and removing need your own words for it, and the PC itself is only turned
  off or restarted if you have just talked about the PC (it still asks first).
- "Did you open Riot?" is a question about what ARCON did, so it opens nothing.
- **Pauses** (`talk.py`): "Open the portfolio project" ... "in VS Code" is one request. Once a request is dealt with, the next
  sentence is a new one, unless it plainly goes on within 2.5 seconds.

## Hearing names

- **Listening twice** (`names.py`): speech recognition does not know that there is a project called "cue" or an app called
  "Riot Client". When a sentence may name one (open, close, project, run the tests, "in VS Code"), it listens to the same
  recording again with those names as a hint. That takes 0.2 s, and only for such sentences: with the hint in every
  sentence, "I love hockey" became "I love haki".
- The names are the user's projects and the apps they start (Windows counts that). The list is made on this PC and stays here.
- **By sound** (`sounds.py`): if the name is still wrong, the sounds are compared. "Right client" is Riot Client, "hockey
  project" is haki. If it is not sure, it asks: "Did you mean WhatsApp?"

## How well it hears

Measured on 27 December 2026 with computer-made voices (Indian, British and American English), spoken in real time into the same chain that
hears the microphone (`ears.py`). "Wrong words" counts missing, added and changed words.

| | Before | Now |
|---|---|---|
| Sentences with pauses for thought in them, 20 recordings: whole sentence right | 1 | 12 |
| ... wrong words | 30.3% | 5.0% |
| ... answered before the sentence was over | 20 of 20 | 0 |
| Mixed: near, far away, with a talk in the background, 32 recordings: wrong words | 30.5% | 9.8% |
| Very quiet voice: wrong words | 64.3% | 39.3% |
| "Hey ARCON" and "Okay ARCON" heard | 27 of 36 | 36 of 36 |
| Short answers that were understood and still thrown away ("no", "yes", "stop") | 18 of 83 | 1 of 83 |
| Noises that became words (keys, cough, fan, clap, hum, door ...) | 0 | 0 |
| Without the PC, on the server's processor alone: wrong words near / far / with talk | 7.1 / 20.6 / 14.7% | 4.1 / 16.5 / 5.3% |

It waits 0.77 s after your last word, and a sentence takes 0.23 s to become words. What does it:

- **The whole sentence every time.** Every pause cut a sentence into pieces that were understood one by one. Now each new piece is heard together with
  all that came before, up to 26 seconds, so the last understanding is the best one.
- **It doesn't jump in.** "Remind me to ..." or "open the ..." is not finished, so ARCON waits a little longer. Who has talked for long gets longer pauses.
- **The bigger model** (Whisper large-v3-turbo) on the graphics card, with the names it should expect: your projects, apps, words you taught it, and the
  companies you are in talks with. While it waits for an answer it expects "yes", "no" and "send it".
- **Quiet voices are made louder** before it is decided whether somebody speaks (`Attentive`).
- **No made-up words.** For a cough or keys, Whisper writes "Thank you" and is sure of it. For such words a second model checks that there is a voice in the
  sound at all: noises have 0 ms of it, real words 288 ms and more.
- **You can teach it** (`wordbook.py`): "learn the word Xylem", "it's spelled X Y L E M", "when I say haki, you hear hockey" (it asks before it always changes a
  word), "I said Nubes, not new bees", "what words have you learned?", "forget the word ...".
- Still hard: a voice that is far away and very quiet at once, and single short words from across a room ("louder", "cancel").

Claude's voice input can't be copied: it sends the sound to Anthropic's own servers, and there is no way in for other programs. What it does well, hearing
a whole sentence at once with hints about what it may be about, is what was built here, at home.

## Web search (free, no key)

Ask about news, sport, prices, weather or who holds a job now. ARCON says "Let me check." and then answers.

1. The local model decides whether the question needs a search, and writes the query (about 0.3 s, `lookup.py`).
2. Search goes to Parallel's free service through OpenClaw's official add-on. Weather goes to Open-Meteo.
3. The brain gets the results together with the question and the exact time.

The cloud model does not decide by itself: it skipped about half of the searches it needed and invented answers.
Letting it think first fixed that but took 4 s for small talk and 9 s for searches.

| Check, 25 December 2026 | Result |
|---|---|
| Decides correctly whether to search | 37 of 37 test questions |
| "Let me check." after you stop talking | about 1 s |
| Answer after you stop talking | about 4 s |
| Weather compared with live readings, 6 cities | all within 1 degree |

- Sent out: the search words go to Parallel, the city name to Open-Meteo. The words are taken from your question, so a
  private detail in a question about current facts can end up in the search.
- The decision adds no wait to ordinary replies: the brain starts answering while it is made.
- Parallel's free service is meant for light use and has a limit it does not publish. DuckDuckGo was tried first and
  answered with a robot check.
- Install on a new PC: `npm ci` in `brain`, then `uv sync` here.

## Research reports

"Research the best free speech to text models and write me a report." ARCON plans four or five searches, reads the results,
searches again for what is missing, writes the report and then tells you the main points. You can keep talking meanwhile.
Also: "how's the research going?", "what did you find?", "open the report", "cancel the research".

- Reports are Markdown files in `Research`, in ARCON's folder in the vault, with a link behind every fact. They open as a page in your browser.
- It reads the excerpts the search returns, up to 1,500 characters from each of at most 18 pages, not whole pages. Check
  prices and anything important at the link.
- The cloud model writes, so your question and the excerpts go to NVIDIA. Without a cloud key the local model writes, less well.
- On 25 December 2026 one real report took 34 seconds, and two in a row less than a minute and a half together.

## Apps and websites

Say "open Spotify", "switch to Chrome", "close Discord and open Steam", "open YouTube" or "open the BBC website".

1. Plain requests are matched in code (`apps.py`), so no model has to think about them. The local model reads the others
   (about 0.45 s), and only when a message has words like "open" or "close" in it.
2. The name is looked up in the Start menu, then in a short list of well-known websites. If ARCON is not sure, it asks:
   "Did you mean Discord?"
3. An app that is already open comes to the front. Otherwise the Windows desktop starts it, not ARCON. So it does not get
   ARCON's keys, and it stays open when ARCON stops.

| Check, 25 December 2026 | Result |
|---|---|
| Finds the right app or website for a spoken name, or asks | 56 of 56 |
| Reads less plain requests, and leaves other talk alone | 72 of 72 |
| Questions before closing, and requests said in two parts, on pretend windows | 43 of 43 |
| Spoken: opened, switched to and closed Calculator and Character Map | worked, also with a second question in the same breath |
| "Opening Calculator." after you stop talking | about 0.9 s; 1.3-1.9 s when the local model has to read it |
| Typical delay of other replies, same recordings as under Delay | 1.7 s (1.8-2.0 s before) |

- Closing works like the window's X, so an app can still ask to save. ARCON asks first before it closes a browser, a
  terminal, or an app with several windows. Only a clear "yes" counts.
- Only apps in the Start menu can be opened. An unknown website is never guessed: ARCON shows a web search for it.
- The model cannot open anything by itself. Only words the user has said count, so a web page cannot start an app.
- Not possible yet: clicking, typing or searching inside an app or page, or closing one browser tab.
- This part is for Windows. When the brain moves to the Ubuntu server, it has to stay on the PC.
- Window matching is adapted from Open Ultron (`web/src/NOTICE-ultron`, `web/src/LICENSE-ultron`).

**Searching inside a website** (`browse.py`): "search YouTube for lofi beats", "open Google and search for GTA 6", "look up
keyboards on Amazon", or just "search for cats" right after ARCON opened the site. It opens the page with the results in the
default browser and types nothing. Works for Google (also Images and Maps), YouTube, Amazon.in, Flipkart, Wikipedia, GitHub,
Stack Overflow, Reddit, LinkedIn, Netflix, Gmail, Bing, npm and PyPI.

**Background programs** (`background.py`): "close Riot Client completely" or "even from the tray" also ends what runs without a
window. Without such words it asks first. It never ends Windows' own programs, ARCON, or anything of that app with an open window,
like a game started from Steam. Programs that run as administrator cannot be ended.

## Music and volume

Say "play Luther by Kendrick Lamar", "play my Telugu playlist", "play my liked songs", "pause", "next song", "what song is
this?", "volume 30", "turn it down a bit" or "mute". Add "on YouTube" for a video.

1. Pause, next and "what's playing?" go through Windows' own media controls, so they work for Spotify, a browser video or
   any other player. No key or Spotify developer account is needed (`music.py`).
2. A named song is looked up with Spotify's own search, in Spotify's window. ARCON reads the names of the buttons there and
   presses Play, without moving your mouse. Then the window you were in comes back to the front.
3. If that fails, a web search finds the song's Spotify address. If that fails too, the first YouTube video opens.
4. While you or ARCON speak, music from apps other than a browser drops to a fifth of its volume.

| Check, 25 December 2026, PC muted | Result |
|---|---|
| Reads music and volume requests, and leaves other talk alone | 73 of 73 |
| Pause, resume, next, volume, "what song is this?" | about 0.7 s after you stop talking |
| A named song, artist, playlist or liked songs | plays after 1-3.5 s |
| The same through the backup route | 5-9 s |

- "Volume 30" sets the PC. "Turn the music down" changes only the music app, if there is one.
- A song counts only if title and artist fit, so no cover or remix starts by mistake.
- An artist name plays what Spotify offers for it, which can include songs by others.
- "Next song" right after a single song can take Spotify a few seconds.

### Phone or PC

"Hey ARCON" is the phone and "Okay ARCON" the PC (`wake.py`). Things happen on the device you speak to, or on the one you name: "open Spotify on my
phone", "pause the music on my PC". A plan keeps its device: "pause the music in ten minutes", said to the phone, is for the phone. What works
on the phone is in `../phone/README.md`; the code is in `phone.py` and `phone_does.py`.

### The volume of your phone

"Turn up the volume on my phone", "set my phone to 40 percent", "mute my phone", "how loud is my phone?" (`phone.py`). Needs the phone app with "Hey ARCON" switched on, and the home server's ARCON. Which device is meant is described in `phone/README.md`. It changes the volume of music, videos and ARCON's voice, not the ringtone. Play, pause, brightness, apps and the torch are not possible on the phone yet, and ARCON says so.

### Spotify's queue and your most played songs

| Say | What happens |
|---|---|
| "Add Yellow by Coldplay to the queue", "play Humble next" | The song goes into the queue; also several at once |
| "Play my most played songs", "add my top songs to the queue" | Spotify's list On Repeat: what you play most lately |
| "... of all time" | Your All-Time Top Songs |
| "... in 2026" | Your Top Songs 2026, if it is on your "Made for you" page; otherwise ARCON offers On Repeat |
| "What's in my queue?" | Shows the queue in Spotify |

ARCON uses Spotify's own window for this, like for playing (`spotify.py`). Its window comes up for two or three seconds. No sign-in
and no key is needed. Spotify's developer service is not used, because its rules forbid voice control.

- A song counts only if title and artist fit. Covers and remixes with the same name are left out.
- Lists come only from your own "Made for you" page. A search also finds other people's lists with the same name.
- A list is always added whole. ARCON cannot make playlists or tell which artists you play most.
- It reads the English names in Spotify's window. If Spotify changes its window, this can stop working.

## The app, the page and the tray icon

The icon runs `window.py`: a small progress window while the parts start, then ARCON's app, the orb on the screen (`../app`, see its README).
The icon next to the clock shows or hides the orb, or stops everything. Without the app it opens ARCON's page in Edge. The page itself stays
at http://localhost:7870, and the phone uses it.

- `board.py` tells the app what ARCON is doing: its tasks with their finished steps, and a question that waits for an answer.
- The conversation is kept in `brain/state/conversation.json`, on the ARCON that led it (the last 200 lines, not in the cloud).
- What happened while starting is in `logs/start.log`.

### Spotify Jam

Say "start a Spotify Jam": Spotify comes up with the QR code. "Show the code", "is the jam on?", "how many people are in it?",
"check the jam queue" and "end the jam" work too (`jam.py`).

- **Sorting the songs is off at the moment.** In Spotify's window it was only possible by dragging with the real mouse, and that got in
  the way. The fair order (A, B, A, B, or A, B, C) is worked out in `in_turn`; a way to move songs without a mouse, which also
  works on a server without a monitor, is being tested.
- Spotify shows 80 songs of a queue. Changes take up to five seconds to arrive.
- If the Jam hangs, added songs can get lost; ARCON looks whether they arrived and says so.

## PC health and controls

Say "why is my laptop slow?", "how much battery is left?", "what's using my memory?", "is the internet working?", "set the
brightness to 60", "turn off Bluetooth", "lock the PC", "put the PC to sleep" or "shut down the PC".

- The numbers come from Windows and the NVIDIA driver (`pc.py`). The brain only puts them into words.
- Restart, shut down and sleep ask first, then wait 15 seconds. "Cancel" stops them.
- ARCON speaks up when the battery is at 20% and at 10%.

"Give me a full health report of my PC" goes through everything and starts with what is wrong. "What GPU do I have?" and "what are
my specs?" name the parts of this PC.

## Notes, to-dos and lists

Say "add milk and eggs to my shopping list", "what's on my to-do list?", "tick off the milk", "note that the router
password is behind the box", "what did I note about the router?", "undo that" or "clear my shopping list".

Everything is in one place: the folder **ARCON in your Obsidian vault** (`vault.py`). Without Obsidian it is `ARCON/notes`.

| Page | What is in it |
|---|---|
| `Shopping.md`, `To-do.md`, ... | One page for each list, with `- [ ]` boxes |
| `Notes.md` | What you told ARCON to note |
| `Reminders.md` | Your reminders. Tick or delete one to cancel it, change its time to move it, write a line to add one |
| `Rough book.md` | ARCON's own notes to itself, see below |
| `Research/` | The research reports |

- ARCON writes only in that folder. "What did I write about scooters?" searches the whole vault; the model on this PC reads it.
- If the vault syncs (LiveSync), these pages sync too.
- Clearing or deleting a list asks first. "Open my shopping list" opens it in Obsidian.
- Elsewhere: what ARCON remembers about you is in `brain/workspace/MEMORY.md`, recordings are in Videos, screenshots in
  Pictures/Screenshots.

## Rough book

What ARCON writes down for itself while it works (`rough.py`, `calc.py`):

- **Do it later:** "when the build is done, run the tests", "after this song, pause", "in 20 minutes, close Chrome", "record my
  screen for 10 seconds". If the build fails, it does not run what depends on it, and says so.
- **Sums:** "18 percent of 4250", then "split that between three", "call that dinner". A model writes the formula at most; code
  works it out.
- **Keep in mind for today:** "keep in mind that the demo is on port 3000".
- **What was cut off:** stop it in the middle of a request, and it asks later whether it should do the rest.

"What are you waiting for?" reads it out, "clear your rough book" empties it. Shutting down later is confirmed when you say it.
Plans that wait for something end when ARCON restarts; plans with a time stay.

## Files and projects

Say "find my resume", "open my last download", "open the Downloads folder", "what does the rental agreement say?", "open the
cue project" or "open a terminal in the portfolio project".

- File names come from Windows' search index, folders from a scan every half hour (`files.py`).
- Something that would run as a program is only shown in its folder, never started.
- The local model reads documents, so their text stays on this PC. What ARCON says about them is cut out of everything
  that NVIDIA gets. File names are not.

## Git and GitHub

Say "any uncommitted work?", "what branch is haki on?", "what did I do yesterday?", "is the build passing in cue?", "tell me when
the build is done", "any open pull requests?", "any GitHub notifications?" or "open the cue repo on GitHub".

- It only looks (`repos.py`). Committing, pushing and merging are not possible.
- GitHub is asked through the `gh` program you are signed in to. ARCON holds no GitHub key.
- The local model sums up your commits, so their text stays on this PC, and so does what ARCON says about them.
- Without a name it means the project open in VS Code, or else the one changed last.

## Tests, builds and dev servers

Say "run the tests in cue", "what went wrong?", "build the portfolio project", "start the portfolio dev server and open it",
"what's running?", "what's on port 3000?", "free up port 3000" or "tell me when my download is done".

- ARCON runs only a project's own test, lint, build and dev commands (`jobs.py`). It never installs or deploys.
- These programs get a fresh Windows environment without ARCON's keys. What they print is in `logs/jobs`.
- Dev servers that ARCON started stop when ARCON stops.
- Ending a program on a port asks first, and never touches Windows' own programs.

## Screen and clipboard

Say "what does this error mean?", "what's on my screen?", "read the text on my screen", "explain what I copied", "make
what I copied sound more polite", "copy that" or "take a screenshot".

- ARCON looks only when you ask, at the window in front or the one you name (`screen.py`, `sight.py`). It takes a picture, and also
  asks the program for its exact text and buttons, the way screen readers do. Before, it had only a shrunk picture.
- That also gives the text further down the page, and "where do I click to export this?" gets a real answer.
- "Tell me when the download is done" watches a window. The local model does the looking. The picture never leaves this PC.
- Programs that don't give their text (some games and old programs) are still read from the picture, with more mistakes.
- "Use the big model" sends the text of the window, without the picture, to NVIDIA for a better answer.
- It does not look into password managers, and skips copied passwords that such a program has marked.
- What ARCON says about your screen or clipboard stays on your machines too. For a question about such an answer it looks again.

## Recording

"Record my screen", "record my voice", "stop recording", "are we recording?", "open the last recording" (`obs.py`). ARCON opens OBS
in the tray and uses the shortcuts you had set there; pressing them yourself works too. Recordings go to your Videos folder.

- Your OBS scene has the microphone and the PC's sound muted. "Record my screen with my voice" uses a copy of the scene with the
  microphone on and removes it afterwards. Your own scene stays as it was. A real voice in a recording is not checked yet.
- Pausing does not work while OBS's recording quality is "same as stream"; ARCON says so.

## Reading aloud

`reader.py` reads a whole page: "read this page to me", "read the entire description", "read what I selected". "Stop" stops it,
"go on" continues, "skip this part" and "start over" work too.
- The text comes from the browser itself, as screen readers get it, and never leaves this PC. The brain is only told that
  something was read, and the text is not kept in the chat or the memory.
- Menus, buttons, code, cookie notices and source lists are left out. That is a guess, so now and then a line too much is read.
- A program that does not give its text (some PDF viewers, games) is read from the screen, so only the visible part.

## Daily briefing and calendar

Say "brief me", "what's on my calendar tomorrow?", "when is my next meeting?", "am I free on Friday afternoon?" or "brief me
every morning at 8". The first "good morning" of the day offers the briefing too.

- It holds the weather, events, reminders, to-dos, uncommitted work and a few headlines (`day.py`).
- With a calendar connected, ARCON speaks up 10 minutes before each event. It can only read, not add or change events.

To connect a calendar, put its private address into `.env`, then restart ARCON. Several addresses go on one line, with commas:

    CALENDAR=https://calendar.google.com/calendar/ical/.../basic.ics

- Google: Calendar on the web > Settings > click your calendar on the left > Integrate calendar > Secret address in iCal format.
- Outlook.com: Settings > Calendar > Shared calendars > Publish a calendar > the ICS link.
- Anyone with this address can read your calendar, so treat it like a password. Google can take a while to show a new event
  there.

## Hands-free

ARCON normally answers everything it hears in a call. Three things change that (`wake.py`):

- "Go to sleep": it ignores everything until you say "ARCON" or "Hey ARCON".
- "Only listen when I say your name", or the same switch in Settings. For 25 seconds after an answer you can go on without
  the name. "Listen all the time" goes back.
- By itself, while music plays through speakers or another program uses the microphone. Plain commands like "next song"
  still work then.

While it answers, only its name, a known command or "stop" can cut it off in these cases. What was said to somebody else is
neither answered, shown, sent anywhere nor written to the log. Listening needs an open call: press Talk once.

"Bye", "good night" or "hang up" ends the call after the goodbye. Whoever talks on within a second stays in the call.

## Your voice only

Say "learn my voice" and talk for about half a minute. ARCON then asks whether to ignore everyone else. Later: "only answer
me", "answer everyone", "do you recognize my voice?", "forget my voice", or the switch in Settings.

- A small model on the processor compares voices (`voiceprint.py`, 26 MB, WeSpeaker ResNet34 by way of sherpa-onnx, CC BY 4.0).
  It runs while your words are being recognised, so it adds no wait.
- Your voice is kept as 256 numbers in `brain/state/voice.json`, on this PC and on your home server, nowhere else.
- Somebody else talking does not interrupt an answer. Your own voice does, after about a second.
- It is no lock: a recording of you, or somebody who sounds alike, can pass. Typing always works, for anyone at the PC.

| Check, 25 December 2026, 15 people from a public collection of recordings | Your own voice refused | Somebody else let in |
|---|---|---|
| 1 second of speech | about 4% | about 2% |
| 1.5 seconds or more | about 1% | 1-3% |
| Under 0.6 seconds, like "yes" | 1-10% | often, so it only counts right after you talked |

## When ARCON speaks by itself

Reminders, finished builds, downloads and events are spoken in the call, or through the speakers when no call is open. With
the voice switched off they are only shown, and a reminder plays a short chime. The icon next to the clock also shows them
as Windows notifications, unless "Do not disturb" is on.

## Reminders, alarms and timers

Say "remind me to call Mom in ten minutes", "wake me up at half past six", "remind me every weekday at 7:30 AM to go for a
run", "what reminders do I have?", "move the rent one to Monday" or "cancel the dentist reminder".

1. The local model notices that it is about a reminder (`lookup.py`, about 0.3 s).
2. The cloud model turns the words into plain fields, with the local model as backup. Dates, AM or PM and weekdays are
   worked out in code (`reminders.py`).
3. OpenClaw's own scheduler keeps the reminder. No model runs when it is due.
4. The voice server says it: in the call once nobody is talking, otherwise through the PC's speakers after a chime.

| Check, 25 December 2026 | Result |
|---|---|
| Notices a reminder request, and leaves other talk alone | 44 of 45; the last one is sorted out in step 2 |
| Saves the right thing for the right time, cloud | 46 of 46 |
| The same with the local backup | 38 of 46; most misses ask again, a few save a wrong time |
| Reply after you stop talking | about 1.4-2.3 s |
| Spoken when due | within about 1 s, plus the wait if somebody is talking |

- ARCON always says back what it saved, so a wrong time can be heard.
- "At five" is the next five o'clock to come. On another day it is 5 PM, unless you say morning. A day without a time
  means 9 AM, "tonight" 8 PM.
- If it is not clear which reminder you mean, ARCON asks; it does not guess. It remembers its own question, so "the dentist",
  "seconds" or "what?" are understood as answers.
- Lengths, impossible dates and several times in one sentence are read in code (`reminder_words.py`).
- Reminders are only spoken while ARCON is running and the PC is awake. They are kept when it is off, and spoken at the
  next start: "You missed a reminder ...".
- Saving needs OpenClaw's admin right. Only the reminder connection has it; the chat and the model do not.
- The request and the list of your reminders are sent to NVIDIA when the cloud model is on.
- Speaking without a call uses Windows sound. The Ubuntu server will need another way.

## Memory

ARCON remembers what you tell it about yourself. OpenClaw starts a fresh chat every day at 4 AM, so without this it would
forget everything overnight. Say "remember that my sister's birthday is on 4 March", "what do you know about me?" or
"forget everything about my sister". Facts you only mention in passing are kept too.

1. The memory is one readable file, `brain/workspace/MEMORY.md`. OpenClaw puts it in front of every conversation, so using
   it takes no extra time. You can read and edit it yourself.
2. After you hang up, the cloud model reads the call once and lists what to add, change or forget (`memory.py`, about 2 s).
   The code applies that list, so the model cannot rewrite or lose the rest.
3. For each new fact the model must quote your own words, and the code checks that you really said them. Speech recognition
   once heard "from Ireland, man", and that must not become a fact about you.
4. A call that has not been learned from yet waits in `brain/state/calls-to-learn`, also if ARCON or the cloud stops. ARCON tries
   again every minute.

| Check, 25 December 2026 | Result |
|---|---|
| Keeps the right facts and nothing else, cloud | 26 of 26 made-up calls |
| The same without a cloud key | 22 of 26 |
| Spoken test: told in one call, chat wiped, asked in the next | knew the birthday, the instrument and the city |
| "Forget everything about my sister" | gone from the memory, and unknown in the next call |
| Typical reply delay, two runs | 1.8 s and 2.0 s (1.8 s before) |

- Passwords, PINs, and card or identity numbers are never saved, even if you ask.
- Forgetting also starts a fresh chat after the call. OpenClaw's old chat records in `brain/state` are not erased.
- The memory goes to NVIDIA with every message when the cloud model is on.
- The last 30 calls are kept as one line each. OpenClaw shows the model at most 20,000 characters of the file, a few
  hundred facts.

## Delay

Measured 25 December 2026 with the same seven recordings, versions run minutes apart:

| | Before | Now |
|---|---|---|
| Typical delay after you stop talking | 2.2 s | 1.8 s |
| A cough or "uh" without words | ARCON silent for 5 s | 0.07 s |
| Pause in the middle of a sentence | second half answered alone | answered as one question |

Later the same day, also with the seven recordings and with ARCON's window open: **1.6 s typical** (2.1-2.4 s just before).

- Windows 11 ran ARCON's parts in its power-saving mode, because they have no window. Recognition and voice took two to
  four times longer. `fullspeed.py` asks Windows for normal speed.
- The voice has a thread of its own, and the graphics card is kept awake until ARCON answers.
- The orb drew 165 pictures a second and kept the laptop's Intel graphics at 99%. It now draws 30, or 60 while ARCON thinks
  or talks, and takes 15-35%.
- The brain starts answering while the local model decides about a search. If a search is needed, that first answer is
  dropped unheard.
- The graphics card slows down within 3 seconds of rest, so speech recognition took 0.4 s. It now gets a tiny job while
  you talk and takes about 0.15 s.
- `relay.py` keeps the connection to NVIDIA open between replies (about 0.1 s). `logs/relay.log` shows how long NVIDIA
  took for each reply.
- NVIDIA's free service sometimes stalls for 4-14 s. ARCON then says "One moment." after 3 s, and
  the local model answers after 4 s of silence, so the reply comes after about 5-7 s (`CLOUD_PATIENCE` in `start.py`).
  The next question goes to NVIDIA again. If the silent note that
  starts a call stalls, ARCON drops it instead of keeping your first question waiting.
- It also says no ("429") when it is asked too often; one message costs three to five requests. `relay.py` then asks once more. Reading and
  sorting go to a smaller NVIDIA model, planning and talking to the model on your graphics card. Of the two smaller cloud models one talks flatly and
  the other claims things it never did, so neither of them talks to you. Every line in `logs/relay.log` says how many requests the last minute had.
- Tried and left out: sending each request twice (no faster), and checking for the end of a sentence sooner (it cut
  people off while they paused to think).

## Cloud brain (NVIDIA Nemotron 3.5 Super, free)

With a key in `.env`, the cloud model answers and the local one is the backup. What you say, ARCON's history and its
summaries are then sent to NVIDIA. Speech recognition and George's voice stay on this PC.

| | Cloud | Local (qwen3.5:4b) |
|---|---|---|
| Ten everyday questions, asked twice | 20 of 20 right | 13 of 20 right |
| Typical spoken delay (24 December; see Delay for now) | 2.2-2.4 s | 2.1 s |
| Graphics memory used by ARCON | about 6.4 GB since web search, which keeps the local model loaded (was 1.7 GB) | about 6.3 GB |

- If the cloud returns an error, the local model answers in about 1.5 s. If the cloud hangs, it takes about 5-7 s. The
  first switch takes about 13 s while the local model loads.
- The cloud can still be wrong: it once got a simple "when must I leave" sum wrong.
- Tried and rejected: Kimi K3.1, GLM 5.3 Flash, Qwen4 35B and MiniMax M3.1 sent nothing within 30 s; Nemotron 3 Ultra
  was not available to this account.

## Confusing requests

People change their mind in the middle of a sentence. `second_thoughts.py` and `verdict.py` handle that for every feature:

- "Open Chrome, no wait, Firefox" opens Firefox. "Turn off the Wi-Fi. No, leave it on" does nothing. "Scratch that" after it was
  done says so.
- "Yes, close them", "yeah sure, why not" and "no, open Firefox instead" are understood; "what?" repeats the question.

| Check, 25 December 2026 | Result |
|---|---|
| Odd requests, sets 1 and 2 (used for the fixes) | 384 of 384 |
| Set 3, when ARCON saw it for the first time | 113 of 131 |
| Set 3 after the fixes | 128 of 131; the other 3 are listed in PHASES.md |

## Tasks: how ARCON works and does not forget (`hands.py`, `tasks.py`)

Every message is first turned into steps, one for each wish, and each step is really carried out. ARCON says that something is done only when it was done.

- **Short things** are answered at once. **Bigger ones** ("research the best way to learn the guitar and put a plan in my notes") run in the background.
  You can go on talking; ARCON tells the result when it is ready.
- **Adding and changing:** "only two runs a week", "add a lunch place to it", "how far are you", "stop the phone one", "what did you find out".
- **Nothing gets lost:** what is going on is written to `brain/state/tasks.json`. After a restart in the middle, a task goes on by itself.
- **Taking back:** "cancel that" or "undo it" takes back exactly what the message before it did: a list entry, a timer, a note.
- **At the start of a call:** "so where were we", "what was I doing" tells about the last call and what is still going on.
- **When the cloud is slow** (it can take 10 seconds), the PC's small model reads the message after a moment. It is weaker, so fixed rules check its plan.
- **Honest about failures:** a step that failed is told as failed.

## What came in the night to 27 December

| | You can say |
|---|---|
| A butler (`manner.py`, `butler.py`) | It says "sir", greets shortly, and has a dry humour that keeps quiet when something is serious. "Call me ...", "don't call me sir". It speaks up by itself about applications, visitors, the server, batteries, full disks, breaks, rain, and the week on Sunday evening: when you sit at the PC with nothing else going on, else as a notification on the phone. "Anything new?", "what did I miss?", "don't tell me about visitors" |
| Your applications (`applications.py`, `mailroom.py`) | Reads your Companies page and, after `mail_login.py`, your mailbox (it changes nothing there). "Did anybody answer?", "what's next with Wise?", "who has been silent for three weeks?", "write a follow-up to them", "which walk-ins are still open?". Its own page is `ARCON/Applications.md`; your page only gets a line when you say "I applied to ..." |
| Practice interviews (`coach.py`, `questions.py`) | "Quiz me on RAG", "ask me 3 HR questions", "interview me for an AI engineer job", "what should I revise today?", "how am I doing?". 60 questions, 1 to 5 points, what would be better, and what went badly comes again after 1, 3 or 10 days. Page: `ARCON/Interview practice.md` |
| Home server and website (`homelab.py`) | "How is my server?", "is my website up?", "how many people visited my site this week?", "that was me". Visits need `home_feed.py --do` once |
| See, click and type on the PC, also from the phone (`clicking.py`, `windowing.py`) | "What's on my PC's screen?", "click the blue button", "type hello in the search box". It reads the names of buttons from Windows, asks before anything that sends, buys or deletes, and never types into an app you didn't name |
| Claude on the PC (`claude_app.py`) | "Open Claude", "open the portfolio project in Claude and tell it to fix the login page", "is Claude done?", "what did it say?". The prompt is read back first and sent after your yes |
| Switches (`switches.py`, `settings.py`) | Bluetooth, Wi-Fi, do not disturb, night light, energy saver, hotspot, microphone, camera, location and more: on, off, and "is it on?" |
| Hard questions (`council.py`) | "Think hard: ...", "are you sure?". Several answers are made and compared; for a decision one speaks for it, one against it, one from outside |
| What is still open (`keeper.py`) | A second model listens for what you left for later and what is done. "What's still open?", "go on with it". Things of your own without a time go there too: "I need to look at the assignment some time, no rush"; it brings them up some hours later, then every two days, until you say "that's done" |
| The week (`week.py`), itself (`selfcheck.py`) | "How was my week?", "run a self-check" |

## What came with the version of 26 December, evening

| | You can say |
|---|---|
| Calendar of its own (`agenda.py`) | "dentist on Tuesday at 4", "am I free on Friday", "move the call to half past eleven", "what's the first thing tomorrow" |
| Routines, plans for later, triggers (`routines.py`, `rough.py`, `moments.py`) | "when I say good night, lock the PC and wake me at 7", "when I open Steam, remind me to stop at ten", "tell me when bitcoin is under 60,000", "when the tea timer ends play some jazz" |
| Timers and alarms | several at once with names, pause, snooze, "ten minutes more", wake up with music |
| Files (`filing.py`) | make folders, move, rename, zip, tidy Downloads, delete into the Recycle Bin; asked first, can be undone |
| Questions about a file (`documents.py`, `papers.py`) | "until when does my contract run", "how much did I spend on food", "what was said in my last recording"; read by the PC's own model only |
| Writing (`writing.py`) | letters, poems, stories told aloud and gone on with, small programs as files; changed as often as you like, as Word or PDF too |
| Windows, settings, sound (`windowing.py`, `settings.py`) | "put this on the left half", "dark mode", "mute everything but Spotify" |
| Places, money, news, weather (`places.py`, `money.py`, `news.py`) | "when do I have to leave to be there at 6", "100 dollars in rupees", "more about the second one", "will it rain at 5" |
| Keeping count (`counts.py`) | "I spent 350 on lunch", "how much this week" |
| Languages (`tongues.py`, `numerals.py`, `interpret.py`) | "say that in Telugu", "be my interpreter, she speaks Spanish"; spoken Telugu and Hindi numbers are turned into digits first, because the model got some prices wrong |
| Messages (`messages.py`) | a WhatsApp message made ready; you press send |
| Notifications (`alerts.py`), camera (`sight.py`) | "do I have any messages", "what am I holding"; on the PC, only when asked, never to the cloud |
| Songs, radio, podcasts, videos (`hearing.py`, `sounds.py`, `videos.py`) | "what song is this", "play some radio", "summarise this video" |
| Earlier talks (`talks.py`) | "what did we say about the motorbike last week", "forget what we said about ..." |
| Looking back (`day.py`) | "what did I even do today" |
| Small helpers (`handy.py`) | coin, dice, stopwatch, passwords into the clipboard, QR codes |

What the memory holds goes only when you ask for it ("forget what I told you about ...") or say that it is over ("I'm not going any more"). Cancelling a reminder or a task leaves it alone.

## Known limits

- ARCON puts calls and messages ready on the phone, and you press the button. It can't write e-mails, only read them, and can't control things in the house.
- Song recognition uses Shazam without a key, and the voices for other languages come from Microsoft Edge. Both are unofficial and may stop one day.
- Interpreting: only short sentences, one speaker after the other.

- ARCON uses the city you told it, also from earlier calls. If you travel, say where you are.
- Times in other cities work for about 440 large cities; for others it says it is not sure.
- Answers are as good as the pages found. "Last" and "latest" questions can pick an older story.

- The figures above come from computer-made speech. The user has also tested it live: 12 ordinary replies averaged 1.8 s.
- The 4B local model (now the backup) is weak: wording is sometimes clumsy. It answered 5 of 40 text questions with silence until the
  personality file was reworded (then 0 of 40). The server also asks again once after an empty answer.
- OpenClaw adds about 530 tokens of its own instructions to every message and takes about 0.2 s of its own per reply. It has no setting for this.
- A long chat is shortened while you are away (`tidy.py`): after five quiet minutes, from 24,000 tokens and once it has grown by 8,000. It takes
  up to a minute. If you come back meanwhile it stops at once, and is done the next time.
- Summaries can lose details. In testing one fact was forgotten in an early try, then 18 of 18 were kept. OpenClaw
  itself warns that some of the small model's summaries are incomplete.
- Very long sentences are split at a comma after 90 characters so the voice can start sooner.
- Edge voices use an unofficial free service and send ARCON's replies to Microsoft.
