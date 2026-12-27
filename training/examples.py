"""Writes the sentences the small model learns from: what the user may say, and the step ARCON should take.

Only everyday commands. Everything else is "pass": the big model decides. All made here, nothing is sent anywhere.
    ../voice-test/.venv/Scripts/python.exe -X utf8 examples.py
"""
import json, random, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "voice-test"))
R = random.Random(28)
SONGS = ["Blinding Lights", "Fix You", "Starboy", "Believer", "Kesariya", "Tum Hi Ho", "Perfect", "Yellow", "Shape of You", "Samajavaragamana", "Heat Waves", "Naatu Naatu", "Let Her Go", "Butta Bomma", "Numb", "Counting Stars"]
ARTISTS = ["The Weeknd", "Coldplay", "Arijit Singh", "Imagine Dragons", "Anirudh", "Taylor Swift", "Eminem", "AR Rahman", "Sid Sriram", "Drake", "Linkin Park", "Ed Sheeran"]
APPS = ["Chrome", "Google Chrome", "WhatsApp", "YouTube", "Spotify", "Instagram", "Discord", "Notepad", "Calculator", "Gmail", "Obsidian", "Claude", "Microsoft Edge", "Telegram", "Google Maps", "File Explorer", "Steam", "VS Code", "PhonePe"]
SWITCHES = {"do not disturb": ["do not disturb", "DND", "D N D"], "location": ["location", "the GPS", "GPS", "my location"], "mobile data": ["mobile data", "my data", "the internet data"], "airplane mode": ["airplane mode", "flight mode"], "hotspot": ["hotspot", "the hotspot"], "dark mode": ["dark mode"], "battery saver": ["battery saver"], "auto-rotate": ["auto rotate", "auto-rotate"], "night light": ["night light"], "NFC": ["NFC"]}
MADE = "sun river moon fire golden night silver dream city rain lost heart blue star wild road broken sky paper summer".split()
MORE_APPS = ["Super Money", "Paytm", "Google Pay", "Zomato", "Swiggy", "Netflix", "Hotstar", "Snapchat", "LinkedIn", "Reddit", "Zoom", "Teams", "Word", "Excel", "PowerPoint", "Paint", "OBS", "Slack", "Figma", "Blender", "Photoshop", "VLC", "Firefox", "Brave", "Outlook", "Uber", "Ola", "Rapido", "Amazon", "Flipkart", "Truecaller", "Clock", "Camera Roll", "Task Manager", "Control Panel", "Epic Games", "Minecraft", "GitHub", "Twitter", "Facebook", "Threads", "Duolingo", "Audible", "Settings"]


def title():
    """A known song, or a made-up title, so that the place in the sentence is learned and not the names."""
    return R.choice(SONGS) if R.random() < 0.4 else " ".join(R.sample(MADE, R.choice([1, 2, 2, 3]))).title()


def program():
    a = R.random()
    return R.choice(APPS) if a < 0.4 else R.choice(MORE_APPS) if a < 0.8 else R.choice(MADE).title() + R.choice(["ly", "Pay", " Notes", "Hub", " Go", " Chat"])


THINGS = ["milk", "eggs", "bread", "rice", "onions", "shampoo", "batteries", "coffee", "bananas"]
CITIES = ["Hyderabad", "Bangalore", "Delhi", "London", "Mumbai"]
WORDS = {10: "ten", 20: "twenty", 30: "thirty", 40: "forty", 50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety", 100: "a hundred"}


def level():
    n = R.choice(list(range(0, 101, 10)) + [5, 15, 25, 35, 45, 55, 65, 75, 85, 95])
    return n, R.choice([str(n), f"{n}%", f"{n} percent", WORDS.get(n, str(n))])


def fixed(tool, do, *says, **more):
    return says, lambda: ({}, {"tool": tool, **({"do": do} if do else {}), **more})


def filled(make, *says):
    return says, make


def a_level(tool, do):
    def make():
        n, said = level()
        return {"n": said}, {"tool": tool, "do": do, "level": n}
    return make


def misheard():  # "to 20" is often written as "220" or "200"
    n = R.choice([10, 20, 30, 40, 50, 60, 70, 80, 90])
    return {"n": f"2{n}"}, {"tool": "music", "do": "volume", "level": n}


def song():
    t = title(); return {"t": t}, {"tool": "music", "do": "play", "kind": "song", "title": t}
def song_by():
    t, a = title(), R.choice(ARTISTS); return {"t": t, "a": a}, {"tool": "music", "do": "play", "kind": "song", "title": t, "artist": a}
def artist():
    a = R.choice(ARTISTS); return {"a": a}, {"tool": "music", "do": "play", "kind": "artist", "artist": a}
def queued():
    t = title(); return {"t": t}, {"tool": "spotify", "do": "queue", "title": t}
def app(do):
    def make():
        a = program(); return {"a": a}, {"tool": "apps", "do": do, "names": [a]}
    return make
def switch(state):
    def make():
        name = R.choice(list(SWITCHES)); return {"s": R.choice(SWITCHES[name])}, {"tool": "settings", "do": "switch", "name": name, "switch": state}
    return make
def timer():
    n = R.choice([1, 2, 3, 5, 10, 15, 20, 25, 30, 45]); return {"n": n, "u": "minute" if n == 1 else "minutes"}, {"tool": "remind", "do": "add", "kind": "timer", "minutes": n}
def thing(do):
    def make():
        t = R.choice(THINGS); return {"t": t}, {"tool": "lists", "do": do, "list": "shopping", "items": [t]}
    return make
def city():
    c = R.choice(CITIES); return {"c": c}, {"tool": "weather", "city": c}


on = lambda *w: [f"{a} {b}" for b in w for a in ("turn on", "switch on", "enable")] + [f"{b} on" for b in w]
off = lambda *w: [f"{a} {b}" for b in w for a in ("turn off", "switch off", "disable")] + [f"{b} off" for b in w]
KINDS = [
    fixed("music", "play", "play some music", "play music", "put some music on", "start the music", "play something", "I want to hear some music", "play the music on Spotify", "can we have some music"),
    fixed("music", "play", "play my liked songs", "play my liked music", "play my liked songs on Spotify", "play my like songs", "play my like music on Spotify", "play my like playlist", "by like music on Spotify", "play the songs I liked", "put on my liked playlist", "shuffle my liked songs", kind="liked"),
    fixed("music", "pause", "pause", "pause the music", "stop the music", "stop the song", "pause it", "pause this song", "stop playing", "pause Spotify", "hold the music"),
    fixed("music", "resume", "resume", "resume the music", "continue the music", "carry on with the song", "play it again from where it stopped", "unpause", "keep playing"),
    fixed("music", "next", "next", "next song", "skip this song", "skip", "play the next one", "change the song", "skip this one", "next track"),
    fixed("music", "previous", "previous song", "go back a song", "the last song again", "previous track", "play the previous one", "one song back"),
    fixed("music", "louder", "louder", "turn it up", "volume up", "increase the volume", "make it louder", "it's too quiet", "I can't hear it", "raise the volume"),
    fixed("music", "quieter", "quieter", "turn it down", "volume down", "decrease the volume", "make it quieter", "it's too loud", "lower the volume", "a bit softer"),
    fixed("music", "mute", "mute", "mute it", "mute the sound", "no sound please", "silence the speakers", "mute the volume"),
    fixed("music", "unmute", "unmute", "unmute it", "sound back on", "turn the sound back on", "unmute the volume", "bring the sound back"),
    fixed("music", "what", "what song is playing", "what's playing", "which song is this on Spotify", "who sings this", "what am I listening to", "name of the current song"),
    filled(a_level("music", "volume"), "volume {n}", "volume to {n}", "set the volume to {n}", "put the volume at {n}", "volume at {n}", "turn the volume to {n}", "make the volume {n}", "can you put the volume to {n}", "warning to {n}", "sound to {n}"),
    filled(misheard, "volume {n}", "set the volume {n}", "volume {n} please", "put the volume {n}"),
    filled(song, "play {t}", "play the song {t}", "put on {t}", "I want to hear {t}", "can you play {t} on Spotify", "start the song {t}", "start playing {t}", "play {t} for me", "play that song {t}", "I feel like {t}, play it", "play the track {t}", "let's listen to {t}"),
    filled(song_by, "play {t} by {a}", "put on {t} from {a}", "play the song {t} by {a}", "I want to hear {t} by {a}", "{t} by {a} please"),
    filled(artist, "play songs by {a}", "play some {a}", "put on some {a}", "play {a} songs", "something by {a}", "I'm in the mood for {a}"),
    filled(queued, "queue {t}", "add {t} to the queue", "put {t} in the queue", "play {t} next", "after this play {t}"),
    filled(app("open"), "open {a}", "launch {a}", "start {a}", "open {a} for me", "can you open {a}", "go to {a}", "bring up {a}", "open the {a} app", "open {a} app", "open up {a}", "switch to {a}", "start the {a} app", "I want {a} open"),
    filled(app("close"), "close {a}", "quit {a}", "shut {a}", "close the {a} app", "exit {a}", "can you close {a}"),
    fixed("apps", "windows", "what windows are open", "which apps are open", "what do I have open", "what's in front right now", "list my open windows"),
    fixed("phone", "torch_on", *on("the flash", "the flashlight", "the torch", "flash"), "give me some light", "I need light", "turn on the splash"),
    fixed("phone", "torch_off", *off("the flash", "the flashlight", "the torch", "flash"), "turn off the flask", "no more light"),
    fixed("phone", "shazam", "turn on Shazam", "open Shazam", "Shazam this", "Shazam this song", "turn on the Shazam", "use Shazam", "start Shazam"),
    fixed("phone", "silent", "put my phone on silent", "silent mode", "turn on silent mode", "silent mode on", "no ringing please", "I don't want my phone to ring", "silence my phone", "phone on silent", "make my phone silent"),
    fixed("phone", "vibrate", "put my phone on vibrate", "vibrate mode", "set it to vibrate", "vibration only"),
    fixed("phone", "sound_on", "ringer on", "take my phone off silent", "turn the ringer on", "ring mode", "normal ringing again", "normal ringing please", "back to normal sound on the phone", "turn off silent mode", "silent mode off", "turn off vibrate", "phone back to ringing mode", "let calls ring again", "unsilence my phone", "sound mode on the phone", "stop being on silent"),
    fixed("phone", "camera", "take a picture", "open the camera", "take a photo", "camera please", "I want to take a photo"),
    fixed("phone", "selfie", "take a selfie", "selfie time", "open the front camera", "selfie please"),
    fixed("phone", "find", "find my phone", "where is my phone", "where's my phone", "ring my phone", "make my phone ring", "I lost my phone", "I can't find my phone", "make a sound so I find my phone", "let my phone ring so I can find it", "help me find my mobile", "ring my mobile", "where did I leave my phone", "call out from my phone", "my phone is missing"),
    fixed("phone", "home", "go to the home screen", "home screen", "take me home on the phone", "show the home screen"),
    fixed("pc", "bluetooth", *on("Bluetooth", "the Bluetooth"), "Bluetooth please, on", switch="on"),
    fixed("pc", "bluetooth", *off("Bluetooth", "the Bluetooth"), "kill the Bluetooth", switch="off"),
    fixed("pc", "bluetooth", "is Bluetooth on", "is the Bluetooth on", "check if Bluetooth is on", "do I have Bluetooth on", switch="ask"),
    fixed("pc", "wifi", *on("Wi-Fi", "the Wi-Fi"), "connect the Wi-Fi", switch="on"),
    fixed("pc", "wifi", *off("Wi-Fi", "the Wi-Fi"), "disconnect the Wi-Fi", switch="off"),
    filled(a_level("pc", "brightness"), "brightness {n}", "brightness to {n}", "set the brightness to {n}", "put the brightness at {n}", "but the brightness to {n}", "make the screen {n} bright", "screen brightness {n}"),
    fixed("pc", "brighter", "brighter", "make the screen brighter", "brightness up", "increase the brightness", "the screen is too dark"),
    fixed("pc", "dimmer", "dimmer", "make the screen darker", "brightness down", "lower the brightness", "the screen is too bright"),
    fixed("pc", "battery", "battery", "how much battery do I have", "battery level", "what's my battery at", "how much charge is left", "is the battery low"),
    fixed("pc", "lock", "lock the screen", "lock my PC", "lock it", "lock the laptop", "lock my phone"),
    filled(switch("on"), "turn on {s}", "switch on {s}", "enable {s}", "{s} on", "put {s} on", "can you turn on {s}", "turn {s} on"),
    filled(switch("off"), "turn off {s}", "switch off {s}", "disable {s}", "{s} off", "put {s} off", "can you turn off {s}", "turn {s} off"),
    filled(switch("ask"), "is {s} on", "check if {s} is on", "is {s} off", "do I have {s} on"),
    filled(timer, "set a timer for {n} {u}", "timer {n} {u}", "{n} {u} timer", "start a {n} minute timer", "count down {n} {u}", "wake me in {n} {u}"),
    filled(thing("add"), "add {t} to my shopping list", "put {t} on the shopping list", "we need {t}, put it on the list", "shopping list, add {t}", "add {t} to the shopping list"),
    filled(thing("done"), "I bought {t}", "tick off {t}", "{t} is done, from the shopping list", "I got the {t}"),
    fixed("lists", "read", "what's on my shopping list", "read my shopping list", "what do I need to buy", "tell me the shopping list", list="shopping"),
    fixed("weather", "", "how's the weather", "what's the weather like", "will it rain today", "do I need an umbrella", "how hot is it outside", "weather"),
    filled(city, "weather in {c}", "how's the weather in {c}", "is it raining in {c}", "what's the temperature in {c}"),
    fixed("notifications", "read", "read my notifications", "any notifications", "what came in", "check my notifications", "did I get any messages"),
    fixed("home_server", "status", "how is my home server", "status of my home server", "home server status", "is the server fine", "check my home server", "what's the status update of my home server"),
    fixed("arcon", "sleep", "go to sleep", "nothing, go to sleep", "sleep now", "you can go", "that's all, go to sleep", "sleep"),
    fixed("arcon", "learn_voice", "learn my voice", "how do I teach my voice to you", "I want to teach you my voice", "record my voice so you know me", "remember how I sound"),
    fixed("arcon", "only_me", "only answer me", "only listen to me", "respond only to my voice", "answer nobody but me", "don't listen to anyone else"),
    fixed("arcon", "everyone", "answer everyone", "listen to everybody again", "you can answer other people too", "respond to anyone"),
]
# For the big model: questions, talk, several wishes, words that point back, half sentences, noise, and lookalikes of commands.
PASS = """What's my current location?|Where am I right now?|Why is the sky blue?|Who won the match yesterday?|Tell me a joke|I had a long day|What do you think about that?|How do I learn guitar?|What did I tell you yesterday?
Thank you|Thanks|Thank you. Thank you.|You|Okay|All right|To some|Which way?|Open|Play|What are you talking about?|One, two, one, two|I'll come to the line for the music|The fastest way is to stop asking about the
Open Chrome and then go to sleep|Pause the music and turn on do not disturb|Turn on the flash and call mom|Set the volume to 20 and play Coldplay|Open Spotify, play something and make it louder
Call mom|Call Ravi|Send Priya a message that I'm late|Write an email to my manager|Text Dad I'm on my way|Shut down the PC|Restart my laptop|Delete that file|Delete the last note|Cancel my meeting tomorrow|Buy it now
Do you see anything changed on the home server?|I just plugged in the USB for the backup|What did my watchdog say?|You don't have to tell me everything|What do you see on my laptop screen?|Can you read what Claude wrote?|Read the screen
Remind me to call the bank tomorrow at five|Move my dentist appointment to Friday|What's on my calendar tomorrow?|When is my next interview?|Any reply from the companies I applied to?|Prepare me for the interview
How loud should music be for studying?|Is Bluetooth bad for you?|Who invented the flashlight?|What is dark mode good for?|How does GPS work?|Which is better, Spotify or YouTube Music?|I love that song|The volume of a sphere
Turn it off|Do it again|The other one|No, not that|Not now|Close it|Put it back|The same as before|Yes|No|Never mind|What about tomorrow?|And in the evening?
Find the PDF I downloaded yesterday|Summarise this page|Translate good morning to Hindi|What's 15 percent of 2400?|Draw a flowchart of a login|Research the best laptops|Start the dev server|How many commits today?|Open my last project in Claude""".replace("\n", "|").split("|")
TOPICS = ["black holes", "the French Revolution", "cricket", "inflation", "photosynthesis", "the stock market", "Python lists", "chess openings", "vitamin D", "the Roman Empire", "electric cars", "machine learning", "coffee", "the Eiffel Tower", "sleep", "Bluetooth", "Spotify", "volume", "batteries", "flashlights"]
PEOPLE = ["mom", "dad", "Ravi", "Priya", "my brother", "my manager", "Anil", "the landlord"]
ASK = ["what is {x}", "tell me about {x}", "how does {x} work", "why is {x} important", "who came up with {x}", "explain {x} to me", "is {x} any good", "what do you think about {x}", "give me three facts about {x}", "how old is {x}", "search the web for {x}", "find news about {x}", "write a short text about {x}", "remind me to read about {x} tomorrow", "make a note about {x}", "find my file about {x}"]
DO = ["call {x}", "text {x} that I'm late", "send {x} a message", "email {x} the report", "what did {x} write", "remind me to call {x} at six", "tell {x} I'm on my way", "when did I last talk to {x}", "schedule a meeting with {x} on Friday"]
WHERE = ["in {a}, open a new tab", "on {a}, search for {x}", "open {a} and search for {x}", "in my {a} window, scroll down", "open {x} in {a}", "with {a} open the page about {x}", "type hello in {a}", "on my opened {a}, open {b}", "open {b} in {a}", "close everything except {a}", "is {a} safe", "what is {a}", "uninstall {a}", "update {a}", "open the settings of {a}"]
CUT = ["open", "play", "open the", "play the", "turn on", "turn off", "set the", "volume", "put the", "close the", "start", "can you", "add", "I want to", "what's the", "start a", "turn the", "set a timer", "go", "the music", "all the music", "one more", "next to the", "by the way", "hello", "hi", "good morning", "good night", "you", "bye", "hmm", "right", "yeah", "sure", "wait", "stop it there", "I see", "that's nice", "well done", "sorry", "what", "really", "never mind that"]


def passed():
    """A new sentence that the big model has to handle."""
    a = R.random()
    if a < 0.28:  # two wishes in one breath
        one, two = (R.choice(KINDS) for _ in range(2))
        one, two = (R.choice(says).format(**make()[0]) for says, make in (one, two))
        return one + R.choice([" and ", " and then ", ", and ", ", then ", ". And ", " and also "]) + two
    if a < 0.50: return R.choice(ASK).format(x=R.choice(TOPICS))
    if a < 0.62: return R.choice(DO).format(x=R.choice(PEOPLE))
    if a < 0.76: return R.choice(WHERE).format(a=program(), b=program(), x=R.choice(TOPICS))
    if a < 0.88: return R.choice(CUT)
    return R.choice(PASS)


FRONT = ["", "", "", "", "Hey ARCON, ", "ARCON, ", "Okay ARCON, ", "please ", "can you ", "could you ", "Oh, ", "um, ", "so, ", "now "]
END = ["", "", "", "", "", " please", " for me", " now", ", thanks", " right now"]


def spoken(text):
    """The way it arrives: with an address, politeness, sometimes said twice, with and without a full stop."""
    front = R.choice(FRONT)
    if re.match(r"(?i)(can|could|is|do|how|what|which|who|where|will|I|we|did|any|it's|the)\b", text) and front.strip().split(" ")[0] in ("please", "can", "could", "now"):
        front = ""
    text = front + text + (R.choice(END) if "please" not in text + front else "")
    if R.random() < 0.05:
        text = f"{text}. {text}"
    text = text[0].upper() + text[1:] if R.random() < 0.85 else text
    return text + R.choice([".", ".", "", "?" if re.match(r"(?i)(hey arcon, )?(can|could|is|do|how|what|which|who|where|will)\b", text) else ""])


def checked(step):
    """Every step must be one that ARCON really knows."""
    import hands
    if step["tool"] != "pass":
        fields = next(t["function"]["parameters"]["properties"] for t in hands.tools() if t["function"]["name"] == step["tool"])
        for key, value in step.items():
            if key == "tool": continue
            assert key in fields, (step, key)
            assert "enum" not in fields[key] or value in fields[key]["enum"], (step, key, value)


def main():
    import hands
    forms = {t["function"]["name"]: {k: f.get("enum") for k, f in t["function"]["parameters"]["properties"].items()} for t in hands.tools()}
    (HERE / "forms.json").write_text(json.dumps(forms), "utf-8")
    learn, test, kinds = {}, {}, 0
    for says, make in KINDS:
        kinds += 1; says = list(says); R.shuffle(says)
        apart = max(1, len(says) // 6)  # these ways of saying it are never shown in training
        for part, ways, many in ((test, says[:apart], 12), (learn, says[apart:], 230)):
            for _ in range(many):
                words, step = make(); part[spoken(R.choice(ways).format(**words))] = step
        checked(make()[1])
    for part, many in ((test, 130), (learn, 6000)):
        for _ in range(many): part[spoken(passed())] = {"tool": "pass"}
    learn = {k: v for k, v in learn.items() if k not in test}
    for name, part in (("learn", learn), ("test", test)):
        rows = list(part.items()); R.shuffle(rows)
        (HERE / f"{name}.jsonl").write_text("".join(json.dumps({"said": s, "step": d}, ensure_ascii=False) + "\n" for s, d in rows), "utf-8")
        print(name, len(rows), "sentences,", sum(d["tool"] == "pass" for _, d in rows), "for the big model")
    print(kinds, "kinds of commands")


if __name__ == "__main__":
    main()
