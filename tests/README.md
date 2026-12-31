# The fixed tests

The same questions before and after every change, so that "better" is a number.

    cd voice-test
    uv run python ../tests/run.py             # everything, about 4 minutes
    uv run python ../tests/run.py requests    # or one part: requests, sound

Nothing is done and nothing is heard: the requests are only read, and the sounds go straight into ARCON's hearing.

| Part | What it asks |
| --- | --- |
| requests | Are the requests in `requests.txt` turned into the right steps, and how fast? |
| sound | Does it stay silent for noise, hear real thanks, and understand sentences, close and from across a room? |

`answers.py` checks in a second that only a real yes counts as a yes. `typing_there.py` types into real, hidden text boxes and looks at the result. `shared_path.py` checks the one path
everything goes through: done once, looked at, taken back, and right after a crash or a lost connection. `record.py` opens a page that records the name and the room.

The results are kept in `tests/results`, the sounds in `tests/sounds`. Both stay on this PC. Own recordings go into
`tests/sounds/room` (sound without speech for ARCON) and `tests/sounds/name` (the name, called).

The quiet ones each take seconds, touch nothing real, and are started one by one, like `uv run python ../tests/every_action.py`:

| Test | What it checks |
| --- | --- |
| every_action | Every action has a look or a written reason; files, windows, music and builds never claim what did not happen |
| honest | With failures forced, no answer claims success |
| private_label | Nothing private reaches the one door to the cloud |
| outside_and_humour | A hostile outside tool gets nothing done; remarks come rarely, never on bad news, never twice in a week |
| plain_commands | The set phrases are read without the cloud, and nothing else is taken for one |
| one_queue, change_of_machine, hand_over | News is told once; nothing is lost or doubled when the PC or the server is away |
| stays_deleted, pages_in_time | What is deleted stays gone, and the pages in Obsidian follow quickly |
| areas_and_messages, thanks_and_weather, captions_in_step, voices, card_order | Backups and updates, announced messages, lone thanks, towns, captions, whose voice it is, the graphics card |
| model_away | When NVIDIA takes the main model away, another one takes over at once |

`documents.py` asks the PC's own model about ten made-up papers and takes about 25 seconds. All of them keep their state in a temporary folder.
