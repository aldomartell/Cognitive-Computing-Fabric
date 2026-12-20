"""Run manually to sign in to Outlook; never shares Microsoft tokens with Claude."""
import json
import uuid
from jarvis_calendar import CONFIG_PATH, SCOPES, OutlookCalendar, build_auth, load_config


def main():
    print("JARVIS Outlook connection -- calendar access with confirmed changes")
    if CONFIG_PATH.exists():
        config = load_config()
        entered = input("Application (client) ID [Enter to keep the saved ID]: ").strip()
    else:
        config = {"timezone": "America/New_York", "account_type": "personal"}
        entered = input("Paste your Microsoft Application (client) ID: ").strip()
    if entered:
        config["client_id"] = str(uuid.UUID(entered))
    print("A Microsoft sign-in page will open. Use your personal Outlook account and approve calendar access with confirmed changes.")
    print("Using the isolated calendar-write-v4 encrypted sign-in cache.")
    app = build_auth(config)
    reply = app.acquire_token_interactive(scopes=SCOPES, prompt="consent", timeout=180)
    if "access_token" not in reply:
        raise RuntimeError("Sign-in did not complete: " + reply.get("error", "cancelled or expired"))
    claims = reply.get("id_token_claims", {})
    accounts = app.get_accounts()
    matches = [account for account in accounts if
        (claims.get("oid") and account.get("local_account_id") == claims["oid"])
        or (claims.get("preferred_username") and account.get("username", "").lower() == claims["preferred_username"].lower())]
    if len(matches) == 1:
        account = matches[0]
    elif len(accounts) == 1:
        account = accounts[0]
    else:
        raise RuntimeError("Could not identify the selected account safely; no account was connected.")
    config["account_id"] = account["home_account_id"]
    CONFIG_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")
    check = OutlookCalendar(auth=app).execute("list_outlook_calendars", {})
    if not check["ok"]:
        raise RuntimeError(check["message"])
    print("Outlook connected successfully. Microsoft tokens are encrypted by Windows.")
    print("Calendars: " + ", ".join(item["name"] for item in check["calendars"]))
    print("Restart JARVIS and ask: What's on my calendar today?")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Outlook setup did not complete:", error)
        raise SystemExit(1)
