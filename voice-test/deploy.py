"""Sends ARCON's code to the home server and starts it again there.

Run:  uv run deploy.py            only the code
      uv run deploy.py --secrets  also the keys in .env and the password for the connection

It never touches what ARCON remembers there: memory, chats, reminders, the user's voice.
"""

import io
import subprocess
import sys
import tarfile
from pathlib import Path

import link
import share

ROOT = Path(__file__).resolve().parent
LEAVE = {"window.py", "deploy.py", "mail_login.py", "home_feed.py"}  # only for the PC


def ssh(command: str, data: bytes = b"") -> str:
    done = subprocess.run([*link.reach(), command], input=data, capture_output=True)  # through Tailscale when the PC is not at home
    if done.returncode:
        sys.exit(done.stderr.decode(errors="replace")[-800:])
    return done.stdout.decode(errors="replace").strip()


def main():
    files = [f for f in ROOT.glob("*.py") if f.name not in LEAVE] + [ROOT / "requirements-server.txt"]
    files += [f for f in (ROOT / "web").rglob("*") if f.is_file()]
    files += [f for f in (ROOT / "brain").glob("package*.json")]
    files += [f for f in (ROOT / "brain" / "workspace").glob("*.md") if f.name != "MEMORY.md"]
    files += [f for f in [ROOT / "home.json"] if f.is_file()]  # the addresses of the user's server and website
    if "--secrets" in sys.argv:
        files += [ROOT / ".env", share.TOKEN if share.token() else share.TOKEN]
    pack = io.BytesIO()
    with tarfile.open(fileobj=pack, mode="w:gz") as tar:
        for file in files:
            entry = tar.gettarinfo(file, file.relative_to(ROOT).as_posix())
            entry.mode, entry.uid, entry.gid, entry.uname, entry.gname = 0o600, 0, 0, "", ""
            with open(file, "rb") as f:
                tar.addfile(entry, f)
    ssh("mkdir -p ~/arcon/brain/state ~/arcon/logs && tar xzf - -C ~/arcon --no-same-owner", pack.getvalue())
    print(f"{len(files)} files sent")
    # If ARCON ever fills the server's memory, it alone is ended and started again, and the rest of the machine goes on.
    ssh("mkdir -p ~/.config/systemd/user/arcon.service.d && cat > ~/.config/systemd/user/arcon.service.d/memory.conf", b"[Service]\nMemoryMax=3000M\nMemorySwapMax=200M\nEnvironment=MALLOC_ARENA_MAX=2\n")
    print(ssh("export XDG_RUNTIME_DIR=/run/user/$(id -u); systemctl --user daemon-reload; systemctl --user try-restart arcon.service; systemctl --user is-active arcon.service || true"))


if __name__ == "__main__":
    main()
