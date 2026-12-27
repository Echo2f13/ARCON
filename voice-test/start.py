"""Start the whole test: local model server, OpenClaw brain, voice server.

Run:  uv run start.py      Stop: Ctrl+C
Everything listens on this PC only and keeps its files inside this folder.
"""

import contextlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from dotenv import dotenv_values

import copies
import link
from fullspeed import Family, full_speed

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "brain" / "state"
LOGS = ROOT / "logs"
OLLAMA = "http://127.0.0.1:11500"
GATEWAY_PORT = 18989
RELAY_PORT = 18990
VOICE_PORT = 7870
LOCAL_MODEL = os.environ.get("ARCON_LOCAL_MODEL", "qwen3.5:4b")
CLOUD_MODEL = os.environ.get("ARCON_CLOUD_MODEL", "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b")
# Seconds of silence from the cloud before the local model answers instead.
CLOUD_PATIENCE = 4
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ON_PC = sys.platform == "win32"  # not on the home server, which has no local model of its own


def gateway_token() -> str:
    path = STATE / "arcon-token"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def write_config(token: str, cloud: bool) -> None:
    local = f"ollama/{LOCAL_MODEL}"
    model = {"primary": CLOUD_MODEL, "fallbacks": [local]} if cloud else {"primary": local}
    config = {
        "gateway": {
            "mode": "local",
            "bind": "loopback",
            "port": GATEWAY_PORT,
            "auth": {"mode": "token", "token": token},
            "controlUi": {"enabled": False},
        },
        "telemetry": {"enabled": False},
        "agents": {
            "defaults": {
                "workspace": str(ROOT / "brain" / "workspace"),
                "skipBootstrap": True,
                "thinkingDefault": "off",
                "model": model,
                # The default keeps 20,000 tokens word for word, most of this model's space.
                # memory.py saves what matters itself, so no extra model turn is needed for that.
                "compaction": {"keepRecentTokens": 4000, "memoryFlush": {"enabled": False}},
            }
        },
        # ARCON can talk and search the web: no shell, files, browser or messaging. It cannot
        # open pages either, so text hidden in a search result cannot send it to a link.
        "tools": {
            "profile": "minimal",
            "alsoAllow": ["web_search"],
            # Made for hundreds of tools. With one, the model sometimes failed to find it.
            "toolSearch": False,
            # session_status is only a slow way to learn the time, which server.py already sends.
            "deny": ["group:automation", "group:runtime", "group:fs", "session_status"],
            "web": {
                "search": {"provider": "parallel-free", "timeoutSeconds": 10},
                "fetch": {"enabled": False},
            },
            "exec": {"security": "deny", "ask": "always"},
            "elevated": {"enabled": False},
        },
        "plugins": {
            "load": {"paths": [str(ROOT / "brain/node_modules/@openclaw/parallel-plugin")]},
            "entries": {"parallel": {"enabled": True}},
            # memory.py writes MEMORY.md, which OpenClaw reads by itself. The memory add-on would
            # only search notes and rewrite that file at night.
            "slots": {"memory": "none"},
        },
        "models": {
            "providers": {
                "ollama": {
                    "baseUrl": OLLAMA,
                    "apiKey": "ollama-local",
                    "api": "ollama",
                    "models": [
                        {
                            "id": LOCAL_MODEL,
                            "name": LOCAL_MODEL,
                            "input": ["text"],
                            "contextTokens": 32768,
                            "params": {"num_ctx": 32768, "keep_alive": "30m"},
                        }
                    ],
                }
            }
        },
    }
    if cloud:
        config["models"]["providers"]["nvidia"] = {
            "baseUrl": f"http://127.0.0.1:{RELAY_PORT}/v1",  # relay.py passes it on to NVIDIA
            "api": "openai-completions",
            "apiKey": "NVIDIA_API_KEY",  # the name of the variable, not the key itself
            "timeoutSeconds": CLOUD_PATIENCE,
            "models": [],
        }
        # Thinking first would add seconds of silence to a spoken reply.
        config["agents"]["defaults"]["models"] = {
            CLOUD_MODEL: {
                "params": {"temperature": 0.3, "chat_template_kwargs": {"enable_thinking": False}}
            },
            local: {"params": {"temperature": 0.3}},  # with more, it starts to ramble
        }
        # By default OpenClaw retries a failing model for over a minute before using the backup.
        settings = STATE / "agents" / "main" / "agent" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text('{"retry": {"provider": {"maxRetries": 0}}}', encoding="utf-8")
    (STATE / "openclaw.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


def wait_for(url: str, name: str, proc: subprocess.Popen, seconds: int = 120) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if proc.poll() is not None:
            sys.exit(f"{name} stopped while starting. See the logs folder.")
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except OSError:
            time.sleep(0.5)
    sys.exit(f"{name} did not start in {seconds} seconds. See the logs folder.")


def forget_dead_owner() -> None:
    """The brain keeps a file that says which program uses ARCON's state. If the PC was switched off or ARCON was ended by force,
    the file stays, and the next brain did not start. It goes only if it is about this state and its program is gone."""
    import psutil

    for file in (Path(os.environ.get("LOCALAPPDATA", "")) / "OpenClaw/locks/openclaw-state-owners").glob("state.*.lock"):
        try:
            owner = json.loads(file.read_text("utf-8"))
            if Path(owner["stateDir"]) != STATE:
                continue
            try:
                program = psutil.Process(owner["pid"])
                if "node" in program.name().lower() and abs(program.create_time() * 1000 - owner.get("startTime", 0)) < 5000:
                    continue  # it is running
            except psutil.NoSuchProcess:
                pass
            file.unlink()
            print("The brain was not closed properly last time; that is tidied up", flush=True)
        except (OSError, ValueError, KeyError, psutil.Error) as e:
            print(f"Could not check who uses the brain: {e!r}", flush=True)


def main() -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(exist_ok=True)
    keys = {k: v for k, v in dotenv_values(ROOT / ".env").items() if v}
    token = gateway_token()
    cloud = "NVIDIA_API_KEY" in keys
    write_config(token, cloud)
    node = shutil.which("node") or sys.exit("Node.js is not installed.")
    env = os.environ | {"DO_NOT_TRACK": "1"}
    procs: list[subprocess.Popen] = []

    def launch(name: str, title: str, cmd: list[str], extra: dict[str, str]) -> subprocess.Popen:
        print(f"Starting {title}", flush=True)  # window.py shows these lines
        if (last := LOGS / f"{name}.log").exists():
            with contextlib.suppress(OSError):  # a program that still ends may hold it
                last.replace(LOGS / f"{name}-before.log")  # to see why ARCON stopped
        with open(LOGS / f"{name}.log", "w", encoding="utf-8") as log:
            proc = subprocess.Popen(
                cmd,
                cwd=ROOT,
                env=env | extra,
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                # Started from its icon, ARCON has no console, and each part would open its own.
                creationflags=0 if sys.stdout and sys.stdout.isatty() else NO_WINDOW,
            )
        procs.append(proc)
        full_speed(proc.pid)
        return proc

    try:
        models = {
            "OLLAMA_HOST": "127.0.0.1:11500",
            "OLLAMA_MODELS": str(ROOT / "ollama" / "models"),
            "OLLAMA_FLASH_ATTENTION": "1",
        }
        if ON_PC and (ROOT / "link.json").exists():  # first, because it takes a moment
            launch("link", "the connection to the home server", [sys.executable, str(ROOT / "link.py")], {})
            if link.settings().get("leads") == "server":
                try:
                    if taken := copies.take_chats():
                        print(f"Took over the chats of {taken}", flush=True)
                except Exception as e:  # it still has its own
                    print(f"Could not take over the server's chats: {e!r}", flush=True)
        if ON_PC:
            proc = launch("ollama", "the local model", [str(ROOT / "ollama" / "bin" / "ollama.exe"), "serve"], models)
            wait_for(f"{OLLAMA}/api/version", "Ollama", proc)
        if cloud:
            proc = launch(
                "relay",
                "the cloud connection",
                [sys.executable, str(ROOT / "relay.py")],
                {"ARCON_RELAY_PORT": str(RELAY_PORT)},
            )
            wait_for(f"http://127.0.0.1:{RELAY_PORT}/health", "The NVIDIA relay", proc)
        if ON_PC:
            forget_dead_owner()
        proc = launch(
            "brain",
            "the brain",
            [node, str(ROOT / "brain/node_modules/openclaw/openclaw.mjs"), "gateway", "run"],
            keys
            | {
                "OPENCLAW_STATE_DIR": str(STATE),
                "OPENCLAW_CONFIG_PATH": str(STATE / "openclaw.json"),
            },
        )
        brain = proc  # both take a while, so speech loads at the same time
        proc = launch(
            "voice",
            "speech and hearing",
            [sys.executable, str(ROOT / "server.py")],
            keys
            | {
                "ARCON_GATEWAY_URL": f"ws://127.0.0.1:{GATEWAY_PORT}",
                "ARCON_GATEWAY_TOKEN": token,
                "ARCON_VOICE_PORT": str(VOICE_PORT),
                "ARCON_OLLAMA_URL": OLLAMA,
                "ARCON_LOCAL_MODEL": LOCAL_MODEL,
                # reminders.py asks the cloud model itself, for exact times.
                "ARCON_CLOUD_URL": f"http://127.0.0.1:{RELAY_PORT}/v1" if cloud else "",
                "ARCON_CLOUD_MODEL": CLOUD_MODEL.removeprefix("nvidia/"),
                "PYTHONUTF8": "1",
            },
        )
        wait_for(f"http://127.0.0.1:{GATEWAY_PORT}/healthz", "OpenClaw", brain)
        wait_for(f"http://127.0.0.1:{VOICE_PORT}/", "The voice server", proc, 600)
        print(f"ARCON is ready: http://localhost:{VOICE_PORT}   (Ctrl+C to stop)", flush=True)
        family, seconds = Family(), 0
        while all(p.poll() is None for p in procs):
            if seconds % 30 == 0:
                family.look()  # the local model runs in a program that Ollama starts when it is needed
            seconds += 1
            time.sleep(1)
        if proc.poll() == 0:
            print("ARCON was stopped.")  # from its window or its icon
        else:
            print("One part stopped. See the logs folder.")
    except KeyboardInterrupt:
        pass
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                if not ON_PC:
                    p.terminate()
                    continue
                # /T also ends the helpers each program started itself.
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)


if __name__ == "__main__":
    main()
