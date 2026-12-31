"""What ARCON can do without a card (runner.py): what only tells something, and what nobody can look at, each with its reason.

A test reads this: every action the model can choose has a card or stands here, so nothing says "done" unnoticed.
"""

import runner

TELLS = {  # ability -> the actions that change nothing
    "Agenda": "list next free", "Alerts": "read who announced", "Applications": "news status count list silent next openings", "Apps": "windows", "Browse": "search",
    "Butler": "news what", "Claude": "answer status sessions", "Coach": "progress", "Computer": "battery memory disk slow report specs heat internet address uptime",
    "Council": "", "Counts": "how_many list", "Day": "brief", "Documents": "summary ask", "Files": "find recent place projects", "Filing": "size list",
    "Handy": "coin dice number choose days stopwatch_read", "HomeServer": "status backups site visits", "Jam": "code state people queue", "Jobs": "running progress why port",
    "Money": "convert coin share", "Music": "level what earlier", "News": "headlines others more", "Notes": "read lists last where", "Outside": "list",
    "Phone": "recents notices switches shazam", "Places": "near way where", "Reader": "ask", "Recorder": "status where", "Repos": "changes updates status log build prs reviews issues notifications",
    "Research": "status tell", "Rough": "sum unclear read", "Routines": "list", "Screen": "screen selected copied camera", "SelfCheck": "check", "Spotify": "show", "Talks": "ask",
    "Tongues": "say again", "Videos": "summary ask", "Week": "review", "Windowing": "read_back", "Wordbook": "list", "Writing": "explain earlier read",
}  # fmt: skip

SEEN = "it opens on the screen in front of the user"
ITSELF = "it looks itself and says what it found"
HERE = "it happens inside ARCON, and shows in what ARCON does next"
TOLD = "it runs on for a while; ARCON tells when it is over, and how it went"
PHONE = "the phone app answers whether it was done"
REASONS = {
    "Apps": {ITSELF: "close_all"},  # it asks, and what is closed then has the card of "close"
    "Alerts": {ITSELF: "clear", HERE: "announce silence"},
    "Applications": {ITSELF: "check"},
    "Butler": {HERE: "off on"},
    "Claude": {SEEN: "open", ITSELF: "prompt send", TOLD: "watch"},
    "Coach": {HERE: "start revise"},
    "Computer": {HERE: "cancel"},
    "Day": {HERE: "every_day stop"},
    "Dictation": {ITSELF: "dictate"},
    "Files": {SEEN: "open", ITSELF: "screenshot"},
    "Filing": {ITSELF: "undo"},
    "Handy": {HERE: "stopwatch_start stopwatch_lap stopwatch_stop stopwatch_reset"},
    "HomeServer": {HERE: "mine not_mine"},
    "Jam": {ITSELF: "start end"},
    "Jobs": {TOLD: "test lint build dev download", ITSELF: "stop free"},
    "Listening": {HERE: "sleep name open bye slower faster normal_speed"},
    "Messages": {"the user sees it and presses send": "change"},
    "Music": {ITSELF: "play next previous restart jump"},
    "Notes": {SEEN: "open", ITSELF: "undo"},
    "Outside": {"only the outside server knows; ARCON says what it answered": "use", ITSELF: "on off"},
    "Papers": {SEEN: "draw open qr"},
    "Phone": {PHONE: "call torch_on torch_off silent vibrate sound_on dnd_on dnd_off find stop_ringing home back camera selfie video"},
    "Reader": {HERE: "read selected on skip again"},
    "Recorder": {TOLD: "screen voice", ITSELF: "stop pause resume", SEEN: "last"},
    "Repos": {SEEN: "web", TOLD: "watch"},
    "Research": {TOLD: "start", HERE: "cancel", SEEN: "open"},
    "Rough": {ITSELF: "change drop clear"},
    "Routines": {"each of its steps is looked at by itself": "run"},
    "Screen": {ITSELF: "change copy back shot password", HERE: "watch unwatch"},
    "Settings": {ITSELF: "empty_bin", "it asks, and what is chosen then has the card of sound_to": "output_device", SEEN: "page"},
    "Spotify": {ITSELF: "queue queue_top play_top"},
    "Talks": {ITSELF: "forget"},
    "Voices": {HERE: "learn only all"},
    "Windowing": {
        "ARCON only presses the key; what it does is up to the program in front": "save undo redo copy cut paste select_all find print enter escape new_tab close_tab reopen_tab next_tab previous_tab back forward refresh "
        "zoom_in zoom_out zoom_normal full_screen page_down page_up top bottom keys",
        ITSELF: "type compose rewrite send click press_button other_screen",
        SEEN: "desktop windows_back",
    },
    "Writing": {ITSELF: "copy", SEEN: "open"},
}  # fmt: skip

runner.UNSEEN |= {f"{ability} {do}".strip(): "it only tells something" for ability, does in TELLS.items() for do in does.split() or [""]}
runner.UNSEEN |= {f"{ability} {do}": why for ability, reasons in REASONS.items() for why, does in reasons.items() for do in does.split()}
