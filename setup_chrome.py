"""Pair exactly one unpacked Chrome extension with the Windows JARVIS app."""
import json
import re
import secrets
import keyring
from jarvis_browser import CONFIG_PATH, SERVICE, USERNAME


def main():
    print("JARVIS Chrome pairing -- keep Chrome open during use")
    extension_id = input("Paste the extension ID from chrome://extensions: ").strip()
    if not re.fullmatch(r"[a-p]{32}", extension_id):
        raise ValueError("Chrome extension IDs have 32 lowercase letters from a through p. Copy the ID, not a command.")
    # A rerun rotates the token and disconnects prior pairing after JARVIS restarts.
    token = secrets.token_urlsafe(32)
    keyring.set_password(SERVICE, USERNAME, token)
    CONFIG_PATH.write_text(json.dumps({"extension_id": extension_id}, indent=2), encoding="utf-8")
    print("Pairing code (paste only into the JARVIS Chrome extension popup):")
    print(token)
    print("Do not share the pairing code or paste it into this chat.")
    print("Save it in the extension, then restart JARVIS. The extension should show Connected.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Chrome pairing did not complete:", error)
        raise SystemExit(1)
