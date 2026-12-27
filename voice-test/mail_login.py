"""Lets ARCON read the user's mail. The user runs this once, on the PC, and types everything themself:

    .venv\\Scripts\\python.exe mail_login.py

It asks for the address and an app password, tries them, and puts them on the home server, into a file that only ARCON's own
account there can open. Nothing is shown, logged, or kept on this PC. ARCON only reads: it marks, moves, sends and deletes nothing.

    mail_login.py --forget    takes the login away again
"""

import getpass
import json
import re
import sys

import deploy
import mailroom

WHERE = "~/arcon/brain/state/mail.json"
HOW = """
ARCON needs an "app password". That is a password only for ARCON, which you can take back at any time.

  1. Open  https://myaccount.google.com/apppasswords  in your browser and sign in.
     (Google shows that page only if 2-Step Verification is on.)
  2. Type ARCON as the name, press Create, and copy the 16 letters.
  3. Paste them here. You will not see anything while you paste; that is meant to be so.
"""


def main():
    if "--forget" in sys.argv:
        deploy.ssh(f"rm -f {WHERE}")
        print("ARCON can no longer read your mail. You can also delete its app password on Google's page.")
        return
    address = input("Your e-mail address: ").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]+", address, re.I):
        sys.exit("That is no e-mail address.")
    host = mailroom.host_of(address)
    if re.search(r"@(?:outlook|hotmail|live)\.", address, re.I):
        sys.exit("Microsoft no longer lets programs in with a password, so ARCON can't read this mailbox. Let your mail be forwarded to a Gmail address instead.")
    if host == "imap.gmail.com":
        print(HOW)
    host = host or input("The mail server for reading, like imap.example.com: ").strip()
    password = getpass.getpass("App password (you see nothing while typing): ").replace(" ", "") if host == "imap.gmail.com" else getpass.getpass("Password (you see nothing while typing): ")
    who = {"address": address, "password": password, "host": host}
    print("Trying it ...")
    try:
        box = mailroom.connect(who)
        box.select("INBOX", readonly=True)
        box.logout()
    except PermissionError:
        sys.exit("The mailbox did not accept that. Please check that it is the app password, not your normal one.")
    except OSError as e:
        sys.exit(f"I could not reach {host}: {type(e).__name__}")
    deploy.ssh(f"umask 077; cat > {WHERE}", json.dumps(who).encode())
    print("Done. ARCON reads the last two months once now, and looks for new mail every three minutes.")


if __name__ == "__main__":
    main()
