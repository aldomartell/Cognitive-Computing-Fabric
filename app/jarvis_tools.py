"""
JARVIS Tools Module
====================
Defines tool schemas (for Claude's tool-calling) and their handler functions.
Import TOOLS and execute_tool() into your main jarvis script.

Usage in main script:
    from jarvis_tools import TOOLS, execute_tool

    response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=CLAUDE_MAX_TOKENS,
        system=SYSTEM_PROMPT,
        tools=TOOLS,
        messages=history,
    )

    for block in response.content:
        if block.type == "tool_use":
            result = execute_tool(block.name, block.input)
            # then send result back to Claude as a tool_result message
"""

import os
import shutil
import subprocess
import psutil
import requests
import glob
from datetime import datetime
from urllib.parse import quote_plus, urlsplit
from pathlib import Path
import time
import pyperclip
import threading
from jarvis_core import ToolRuntimeState
_tool_state = ToolRuntimeState()
_mission_tools = None
_operating_controls = None

def register_operating_controls(controls):
    global _operating_controls
    _operating_controls = controls

_memory_tools = None
_analysis_tools = None
_camera_tools = None
import re
from datetime import datetime, timedelta
# Set this to wherever your Spotify app has local API access set up (optional, see note below)
from jarvis_paths import DATA_DIR, SETTINGS_DIR
BASE_DIR = str(DATA_DIR)
SPOTIFY_ENABLED = True  # flip False if you ever want to disable Spotify control without removing code

HOME_LOCATION = os.environ.get("JARVIS_HOME_LOCATION", "")
SAFE_FILE_ROOTS = [
    Path.home() / "Desktop",
    Path.home() / "Documents",
    Path.home() / "Downloads",
]

CONFIRMATION_TIMEOUT_SECONDS = 45


# ============================================================
# SPOTIFY CLIENT (lazy-loaded so the app doesn't need Spotify
# credentials to run if SPOTIFY_ENABLED is False)
# ============================================================
_spotify_client = None


def _get_spotify_client():
    global _spotify_client
    if _spotify_client is not None:
        return _spotify_client

    import spotipy
    from spotipy.oauth2 import SpotifyOAuth

    _spotify_client = spotipy.Spotify(retries=0, status_retries=0, requests_timeout=8, auth_manager=SpotifyOAuth(
        client_id=os.environ.get("SPOTIPY_CLIENT_ID"),
        client_secret=os.environ.get("SPOTIPY_CLIENT_SECRET"),
        redirect_uri=os.environ.get("SPOTIPY_REDIRECT_URI"),
        scope="user-modify-playback-state user-read-playback-state",
        cache_path=str(SETTINGS_DIR / ".spotify_token_cache"),
    ))
    return _spotify_client

COMMON_SEARCH_DIRS = [
    os.path.join(os.path.expanduser("~"), "Desktop"),
    os.path.join(os.path.expanduser("~"), "Documents"),
    os.path.join(os.path.expanduser("~"), "Downloads"),
]


# ============================================================
# TOOL SCHEMAS (sent to Claude so it knows what it can call)
# ============================================================

TOOLS = [
    {
        "name": "open_app",
        "description": "Open an application by name (e.g. 'chrome', 'notepad', 'word', 'spotify'). Uses the system's default handler to find and launch it.",
        "input_schema": {
            "type": "object",
            "properties": {
                "app_name": {"type": "string", "description": "Name of the app, e.g. 'chrome', 'spotify', 'notepad', 'word'"}
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "open_url",
        "description": "Open a specific URL in the default browser, optionally in a new window.",
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Full URL to open, e.g. 'https://gmail.com'"},
                "new_window": {"type": "boolean", "description": "Whether to open in a new browser window instead of a new tab. Default false."}
            },
            "required": ["url"]
        }
    },
    {
        "name": "close_app",
        "description": "Prepare a normal close of the approved application's visible windows. Requires a fresh user confirmation; never force quits or answers save prompts.",
        "input_schema": {
            "type": "object",
            "properties": {
                "app_name": {"type": "string", "description": "Name of the process/app to close"}
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "open_path",
        "description": "Open a folder or file on the local filesystem using the default associated app.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute or ~-relative path to a folder or file"}
            },
            "required": ["path"]
        }
    },
    {
        "name": "find_file",
        "description": "Search for a file by name (or partial name) across Desktop, Documents, and Downloads.",
        "input_schema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "Full or partial filename to search for, e.g. 'budget' or 'report.docx'"}
            },
            "required": ["filename"]
        }
    },
    {
        "name": "create_folder",
        "description": "Create a new folder at the given path.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Full path of the folder to create"}
            },
            "required": ["path"]
        }
    },
   
    {
        "name": "spotify_control",
        "description": "Control Spotify playback or read current status. For a specific song, supply its title and artist name when known. The tool checks the selected track and reads playback state after commands.",
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["play", "pause", "resume", "next", "previous", "status"], "description": "Playback action; status reads current playback"},
                "query": {"type": "string", "description": "Song, artist, or playlist name to search for and play. Only used when action is 'play'."}
            },
            "required": ["action"]
        }
    },
    {
        "name": "system_volume",
        "description": "Set the system speaker volume to an exact percentage, or mute/unmute.",
        "input_schema": {
            "type": "object",
            "properties": {
                "level": {"type": "integer", "description": "Volume percentage 0-100. Omit if muting/unmuting."},
                "mute": {"type": "boolean", "description": "Set true to mute, false to unmute. Omit if setting a level."}
            }
        }
    },
    {
        "name": "take_screenshot",
        "description": "Take a screenshot of the full screen and save it to the Desktop.",
        "input_schema": {"type": "object", "properties": {}}
    },
    {
        "name": "get_weather",
        "description": "Get the current weather for a city. Defaults to the user's home location if no city given.",
        "input_schema": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "City name, e.g. 'New York'. Optional."}
            }
        }
    },
    {
        "name": "system_status",
        "description": "Get current CPU, RAM, disk usage, and battery level (if applicable).",
        "input_schema": {"type": "object", "properties": {}}
    },
    {
        "name": "lock_screen",
        "description": "Lock the computer screen immediately.",
        "input_schema": {"type": "object", "properties": {}}
    },
    {
        "name": "power_control",
        "description": "Shut down, restart, or sleep the computer.",
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["shutdown", "restart", "sleep"]}
            },
            "required": ["action"]
        }
    },
    {
        "name": "empty_recycle_bin",
        "description": "Empty the Windows recycle bin.",
        "input_schema": {"type": "object", "properties": {}}
    },

    {
        "name": "search_google",
        "description": "Search Google in Chrome for a topic. Use this whenever the user asks to search, look up, research, or find information online.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What the user wants to search for on Google."
                },
                "images": {
                    "type": "boolean",
                    "description": "Open Google Images instead of normal Google results."
                }
            },
            "required": ["query"]
        }
    },

        {
        "name": "create_text_file",
        "description": "Create a new text file in Desktop, Documents, or Downloads.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"}
            },
            "required": ["path"]
        }
    },
    {
        "name": "create_document",
        "description": "Create a new Word document (.docx) in Desktop, Documents, or Downloads.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "title": {"type": "string"},
                "content": {"type": "string"}
            },
            "required": ["path"]
        }
    },
    {
        "name": "copy_file",
        "description": "Copy a file. Does not overwrite existing files.",
        "input_schema": {
            "type": "object",
            "properties": {
                "source": {"type": "string"},
                "destination": {"type": "string"}
            },
            "required": ["source", "destination"]
        }
    },
    {
        "name": "move_file",
        "description": "Prepare a file move. Requires the user's spoken confirmation before moving.",
        "input_schema": {
            "type": "object",
            "properties": {
                "source": {"type": "string"},
                "destination": {"type": "string"}
            },
            "required": ["source", "destination"]
        }
    },
    {
        "name": "delete_file",
        "description": "Prepare a file deletion to the Recycle Bin. Requires the user's spoken confirmation.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"}
            },
            "required": ["path"]
        }
    },
    {
        "name": "confirm_file_action",
        "description": "Complete the pending file move or Recycle Bin action only after the user explicitly says yes.",
        "input_schema": {"type": "object", "properties": {}}
    },
    {
        "name": "cancel_file_action",
        "description": "Cancel a pending file move or deletion when the user says no or cancel.",
        "input_schema": {"type": "object", "properties": {}}
    },

    {
        "name": "copy_last_reply",
        "description": "Copy Jarvis's most recently spoken response to the clipboard, only when the user explicitly asks.",
        "input_schema": {"type": "object", "properties": {}}
    },

        {
        "name": "set_timer",
        "description": "Set a countdown timer for a duration (e.g. '10 minutes', '1 hour 30 minutes'). Speaks aloud when it goes off, regardless of what else is happening.",
        "input_schema": {
            "type": "object",
            "properties": {
                "duration": {"type": "string", "description": "How long the timer should run, e.g. '10 minutes', '1 hour', '45 seconds'"},
                "label": {"type": "string", "description": "Optional short label for what the timer is for, e.g. 'the oven' or 'laundry'"}
            },
            "required": ["duration"]
        }
    },
    {
        "name": "set_reminder",
        "description": "Set a reminder that speaks a specific message aloud after a given number of minutes.",
        "input_schema": {
            "type": "object",
            "properties": {
                "minutes_from_now": {"type": "number", "description": "How many minutes from now to fire the reminder"},
                "message": {"type": "string", "description": "What JARVIS should say when the reminder fires, e.g. 'check the oven'"}
            },
            "required": ["minutes_from_now", "message"]
        }
    },
    {
        "name": "list_timers",
        "description": "List all currently active timers and reminders with time remaining.",
        "input_schema": {"type": "object", "properties": {}}
    },
    {
        "name": "cancel_timer",
        "description": "Cancel an active timer or reminder. If no label is given, cancels the one closest to firing.",
        "input_schema": {
            "type": "object",
            "properties": {
                "label": {"type": "string", "description": "Optional label or partial text matching the timer/reminder to cancel"}
            }
        }
    },
    
]


# ============================================================
# APP NAME -> LAUNCH PATH MAPPING
# Explicit owner-maintained application allowlist. No arbitrary PATH fallback.
# ============================================================

from jarvis_app_catalog import (APP_PATHS, PROCESS_NAMES, APP_ALIASES, PACKAGED_APPS,
    OPEN_PROCESS_NAMES, _canonical_app_name, _app_launch_args, _app_window_probe, _resolve_app_path)


def tool_open_app(app_name):
    proc_name = PROCESS_NAMES.get(app_name.lower().strip())
    if proc_name:
        for proc in psutil.process_iter(['name']):
            try:
                if proc.info['name'] and proc.info['name'].lower() == proc_name.lower():
                    return f"{app_name} is already open, sir."
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

    path = _resolve_app_path(app_name)
    if not path:
        return f"I couldn't find {app_name} on this machine, sir."
    try:
        subprocess.Popen(_app_launch_args(app_name, path))
        return f"Opening {app_name}, sir."
    except Exception as e:
        return f"Failed to open {app_name}, sir: {e}"


def tool_open_url(url, new_window=False):
    try:
        if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
            raise ValueError('invalid characters')
        parsed = urlsplit(url)
        if (parsed.scheme.lower() not in {'http', 'https'} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            raise ValueError('only HTTP and HTTPS web links without credentials are allowed')
        parsed.port  # Validate malformed/out-of-range ports before dispatch.
    except (ValueError, TypeError):
        return "Cannot open that link: use a valid HTTP or HTTPS address without embedded credentials, sir."
    chrome_path = APP_PATHS.get("chrome")
    try:
        if chrome_path and os.path.exists(chrome_path):
            flag = "--new-window" if new_window else ""
            args = [chrome_path] + ([flag] if flag else []) + [url]
            subprocess.Popen(args)
        else:
            os.startfile(url)
        return f"Opening {url}, sir."
    except Exception as e:
        return f"Couldn't open that URL, sir: {e}"


def tool_close_app(app_name):
    # Closing is reachable only through the fresh-user confirmation gate below.
    return "Cannot close an app without a prepared, confirmed window target, sir."


def _prepare_app_close(app_name):
    from jarvis_action_checks import WindowsCloseBackend, prepare_app_close
    try:
        return prepare_app_close(app_name, PROCESS_NAMES, WindowsCloseBackend(psutil))
    except Exception:
        return _result('close_app', 'I could not inspect the application safely. Nothing was closed.', False, 'blocked')


def _complete_app_close(proposal):
    from jarvis_action_checks import WindowsCloseBackend, complete_app_close
    import jarvis_desktop as desktop
    try:
        return complete_app_close(proposal, WindowsCloseBackend(psutil), cancelled=desktop.cancel_turn.is_set)
    except Exception:
        return _result('close_app', 'I could not safely request closing. No retry was attempted.', False, 'uncertain')


def tool_open_path(path):
    try:
        path = _safe_path(path, must_exist=True)
        if not path.is_dir() and path.suffix.lower() not in {
                '.txt', '.md', '.pdf', '.docx', '.xlsx', '.pptx', '.csv',
                '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp',
                '.wav', '.mp3', '.mp4', '.m4a', '.ogg'}:
            raise ValueError('This file type is not approved for opening. Scripts, shortcuts and executables are blocked.')
        os.startfile(path)
        return f"Opening {path}, sir."
    except Exception as e:
        return f"Failed to open that, sir: {e}"


def tool_find_file(filename):
    matches = []
    for directory in COMMON_SEARCH_DIRS:
        pattern = os.path.join(directory, "**", f"*{filename}*")
        matches.extend(glob.glob(pattern, recursive=True))
    if not matches:
        return f"I couldn't find anything matching '{filename}', sir."
    top = matches[:5]
    listing = "; ".join(top)
    return f"Found {len(matches)} match(es), sir. Top results: {listing}"


def tool_create_folder(path):
    try:
        path = _safe_path(path)
        path.mkdir(parents=True, exist_ok=True)
        return f"Created folder at {path}, sir."
    except Exception as e:
        return f"Couldn't create that folder, sir: {e}"


def tool_run_program(command, args=None):
    try:
        subprocess.Popen([command] + (args or []))
        return f"Running {command}, sir."
    except Exception as e:
        return f"Failed to run that, sir: {e}"


def tool_spotify_control(action, query=None):
    if not SPOTIFY_ENABLED:
        return ("Spotify control needs the Spotify Web API set up with OAuth first, sir — "
                "I can only launch the app right now, not control playback directly.")

    try:
        sp = _get_spotify_client()

        # Spotify's API needs an active device (the app open and running) to target.
        devices = sp.devices().get("devices", [])
        if not devices:
            return ("I don't see an active Spotify device, sir. Please make sure Spotify "
                    "is open on this computer, then try again.")
        device_id = devices[0]["id"]

        if action == "play":
            if not query:
                sp.start_playback(device_id=device_id)
                return "Resuming playback, sir."

            results = sp.search(q=query, type="track", limit=1)
            tracks = results.get("tracks", {}).get("items", [])
            if not tracks:
                return f"I couldn't find anything matching '{query}' on Spotify, sir."
            track = tracks[0]
            sp.start_playback(device_id=device_id, uris=[track["uri"]])
            artist = track["artists"][0]["name"] if track["artists"] else ""
            return f"Now playing {track['name']} by {artist}, sir."

        elif action == "pause":
            sp.pause_playback(device_id=device_id)
            return "Paused, sir."

        elif action == "resume":
            sp.start_playback(device_id=device_id)
            return "Resuming playback, sir."

        elif action == "next":
            sp.next_track(device_id=device_id)
            return "Skipping to the next track, sir."

        elif action == "previous":
            sp.previous_track(device_id=device_id)
            return "Going back a track, sir."

        return f"Unknown Spotify action: {action}, sir."

    except Exception as e:
        return f"Spotify control error, sir: {e}"


def tool_system_volume(level=None, mute=None):
    try:
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        from ctypes import cast, POINTER
        from comtypes import CLSCTX_ALL

        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        volume = cast(interface, POINTER(IAudioEndpointVolume))

        if mute is not None:
            volume.SetMute(1 if mute else 0, None)
            return f"{'Muted' if mute else 'Unmuted'}, sir."

        if level is not None:
            level = max(0, min(100, level))
            volume.SetMasterVolumeLevelScalar(level / 100, None)
            return f"Volume set to {level} percent, sir."

        return "I need either a level or a mute setting, sir."
    except Exception as e:
        return f"Volume control error, sir: {e}"


def tool_take_screenshot():
    try:
        import pyautogui

        # Uses the OneDrive Desktop if Windows redirects your Desktop there.
        normal_desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        onedrive = os.environ.get("OneDrive")
        onedrive_desktop = os.path.join(onedrive, "Desktop") if onedrive else ""

        folder = (
            onedrive_desktop
            if os.path.isdir(onedrive_desktop)
            else normal_desktop
        )

        if not os.path.isdir(folder):
            raise RuntimeError("I could not find the Desktop folder.")

        filename = f"jarvis_{datetime.now():%Y-%m-%d_%H-%M-%S}.png"
        path = os.path.join(folder, filename)

        screenshot = pyautogui.screenshot()
        screenshot.save(path)

        if not os.path.isfile(path) or os.path.getsize(path) < 1000:
            raise RuntimeError("The screenshot file was not created correctly.")

        return f"Screenshot saved to your Desktop: {path}"

    except Exception as e:
        print(f"Screenshot error: {e}")
        return "I could not save the screenshot, sir."


def tool_get_weather(city=None):
    city = city or HOME_LOCATION
    try:
        geo = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1}, timeout=5
        ).json()
        if not geo.get("results"):
            return f"I couldn't find a location called {city}, sir."
        loc = geo["results"][0]
        wx = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={"latitude": loc["latitude"], "longitude": loc["longitude"],
                    "current": "temperature_2m,weather_code"},
            timeout=5
        ).json()
        temp_f = round(wx["current"]["temperature_2m"] * 9 / 5 + 32)
        return f"It's currently {temp_f} degrees in {loc['name']}, sir."
    except Exception as e:
        return f"I couldn't reach the weather service, sir: {e}"


def tool_system_status():
    try:
        cpu = psutil.cpu_percent(interval=0.5)
        ram = psutil.virtual_memory().percent
        disk = psutil.disk_usage('/').percent
        battery_info = ""
        battery = psutil.sensors_battery()
        if battery:
            battery_info = f", battery at {round(battery.percent)} percent"
        return f"CPU at {round(cpu)} percent, RAM at {round(ram)} percent, disk at {round(disk)} percent{battery_info}, sir."
    except Exception as e:
        return f"Couldn't read system status, sir: {e}"


def tool_lock_screen():
    try:
        os.system("rundll32.exe user32.dll,LockWorkStation")
        return "Screen locked, sir."
    except Exception as e:
        return f"Couldn't lock the screen, sir: {e}"


def tool_power_control(action):
    try:
        if action == "shutdown":
            os.system("shutdown /s /t 5")
            return "Shutting down your system, sir."
        elif action == "restart":
            os.system("shutdown /r /t 5")
            return "Restarting your system, sir."
        elif action == "sleep":
            os.system("rundll32.exe powrprof.dll,SetSuspendState 0,1,0")
            return "Putting the system to sleep, sir."
        return "Unknown power action, sir."
    except Exception as e:
        return f"Power control error, sir: {e}"


def tool_empty_recycle_bin():
    try:
        import winshell
        winshell.recycle_bin().empty(confirm=False, show_progress=False, sound=True)
        return "Recycle bin emptied, sir."
    except ImportError:
        return "The winshell package isn't installed, sir — run 'pip install winshell' first."
    except Exception as e:
        return f"Couldn't empty the recycle bin, sir: {e}"


# ============================================================
# DISPATCH TABLE
# ============================================================
def _safe_path(raw_path, must_exist=False):
    path = Path(os.path.expanduser(raw_path)).resolve()

    allowed = False
    for root in SAFE_FILE_ROOTS:
        try:
            path.relative_to(root.resolve())
            allowed = True
            break
        except ValueError:
            continue

    if not allowed:
        raise ValueError("Jarvis can only manage files in Desktop, Documents, or Downloads.")

    if must_exist and not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    return path


def _get_destination(source, destination):
    destination = _safe_path(destination)

    if destination.is_dir():
        destination = destination / source.name

    if not destination.parent.exists():
        raise FileNotFoundError("The destination folder does not exist.")

    if destination.exists():
        raise FileExistsError("A file with that name already exists at the destination.")

    return destination


def tool_create_text_file(path, content=""):
    try:
        path = _safe_path(path)

        if not path.suffix:
            path = path.with_suffix(".txt")

        if path.exists():
            return "That file already exists, sir. I will not overwrite it."

        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('x', encoding='utf-8', newline='') as output:
            output.write(content)
        if path.read_text(encoding='utf-8') != content.replace('\r\n', '\n'):
            return 'The file was written, but its contents could not be verified.' 
        return f"Text file created: {path}, sir."

    except Exception as e:
        print(f"Text-file error: {e}")
        return "I could not create that text file, sir."


def tool_create_document(path, title="", content=""):
    try:
        from docx import Document

        path = _safe_path(path)

        if path.suffix.lower() != ".docx":
            path = path.with_suffix(".docx")

        if path.exists():
            return "That document already exists, sir. I will not overwrite it."

        path.parent.mkdir(parents=True, exist_ok=True)

        document = Document()

        if title:
            document.add_heading(title, level=1)

        for paragraph in content.splitlines():
            if paragraph.strip():
                document.add_paragraph(paragraph)

        with path.open('xb') as output:
            document.save(output)
        reopened = Document(path)
        expected = ([title] if title else []) + [line for line in content.splitlines() if line.strip()]
        if [paragraph.text for paragraph in reopened.paragraphs] != expected:
            return 'The document was saved, but its contents could not be verified.'
        return f"Word document created: {path}, sir."

    except Exception as e:
        print(f"Document error: {e}")
        return "I could not create that Word document, sir."


def tool_copy_file(source, destination):
    try:
        source = _safe_path(source, must_exist=True)

        if not source.is_file():
            return "I can only copy files at the moment, sir."

        destination = _get_destination(source, destination)
        shutil.copy2(source, destination)

        return f"Copied {source.name} to {destination}, sir."

    except Exception as e:
        print(f"Copy error: {e}")
        return "I could not copy that file, sir."


def tool_move_file(source, destination):

    try:
        source = _safe_path(source, must_exist=True)

        if not source.is_file():
            return "I can only move files at the moment, sir."

        destination = _get_destination(source, destination)

        if (_tool_state.file_pending
                and _tool_state.file_pending["action"] == "move"
                and _tool_state.file_pending["source"] == source
                and time.time() - _tool_state.file_pending["created_at"] <= CONFIRMATION_TIMEOUT_SECONDS):
            return f"I'm already waiting on your confirmation to move {source.name}, sir. Say yes or no."

        _tool_state.file_pending = {
            "action": "move",
            "source": source,
            "destination": destination,
            "created_at": time.time(),
        }

        return (
            f"Ready to move {source.name} to {destination}. "
            "Please say yes to confirm, or no to cancel, sir."
        )

    except Exception as e:
        print(f"Move preparation error: {e}")
        return "I could not prepare that move, sir."


def tool_delete_file(path):

    try:
        path = _safe_path(path, must_exist=True)

        if not path.is_file():
            return "I can only delete files at the moment, sir."

        if (_tool_state.file_pending
                and _tool_state.file_pending["action"] == "delete"
                and _tool_state.file_pending["source"] == path
                and time.time() - _tool_state.file_pending["created_at"] <= CONFIRMATION_TIMEOUT_SECONDS):
            return f"I'm already waiting on your confirmation for {path.name}, sir. Say yes or no."

        _tool_state.file_pending = {
            "action": "delete",
            "source": path,
            "created_at": time.time(),
        }

        return (
            f"Ready to move {path.name} to the Recycle Bin. "
            "Please say yes to confirm, or no to cancel, sir."
        )

    except Exception as e:
        print(f"Delete preparation error: {e}")
        return "I could not prepare that deletion, sir."


def tool_confirm_file_action():

    if not _tool_state.file_pending:
        return "There is no file action waiting for confirmation, sir."

    if time.time() - _tool_state.file_pending["created_at"] > CONFIRMATION_TIMEOUT_SECONDS:
        _tool_state.file_pending = None
        return "That confirmation expired, sir."

    try:
        action = _tool_state.file_pending["action"]
        source = _tool_state.file_pending["source"]

        if action == "delete":
            from send2trash import send2trash
            send2trash(str(source))
            _tool_state.file_pending = None
            return f"Moved {source.name} to the Recycle Bin, sir."

        if action == "move":
            destination = _tool_state.file_pending["destination"]
            shutil.move(str(source), str(destination))
            _tool_state.file_pending = None
            return f"Moved {source.name} to {destination}, sir."

        _tool_state.file_pending = None
        return "That file action was not recognized, sir."

    except Exception as e:
        print(f"File confirmation error: {e}")
        return "I could not complete that file action, sir."


def tool_cancel_file_action():

    if not _tool_state.file_pending:
        return "There is no file action waiting to be cancelled, sir."

    _tool_state.file_pending = None
    return "File action cancelled, sir."

def set_last_jarvis_reply(text):
    _tool_state.last_reply = text


def tool_copy_last_reply():
    try:
        if not _tool_state.last_reply:
            return "There is no recent reply to copy, sir."

        pyperclip.copy(_tool_state.last_reply)
        return "My last response has been copied to your clipboard, sir."

    except Exception as e:
        print(f"Clipboard error: {e}")
        return "I could not copy that response, sir."

_HANDLERS = {
    "open_app": lambda i: tool_open_app(i["app_name"]),
    "open_url": lambda i: tool_open_url(i["url"], i.get("new_window", False)),
    "close_app": lambda i: tool_close_app(i["app_name"]),
    "open_path": lambda i: tool_open_path(i["path"]),
    "find_file": lambda i: tool_find_file(i["filename"]),
    "create_folder": lambda i: tool_create_folder(i["path"]),
    "spotify_control": lambda i: tool_spotify_control(i["action"], i.get("query")),
    "system_volume": lambda i: tool_system_volume(i.get("level"), i.get("mute")),
    "take_screenshot": lambda i: tool_take_screenshot(),
    "get_weather": lambda i: tool_get_weather(i.get("city")),
    "system_status": lambda i: tool_system_status(),
    "lock_screen": lambda i: tool_lock_screen(),
    "power_control": lambda i: tool_power_control(i["action"]),
    "empty_recycle_bin": lambda i: tool_empty_recycle_bin(),
    "search_google": lambda i: tool_search_google(i["query"], i.get("images", False)),
    "create_text_file": lambda i: tool_create_text_file(i["path"], i.get("content", "")),
    "create_document": lambda i: tool_create_document(i["path"], i.get("title", ""), i.get("content", "")),
    "copy_file": lambda i: tool_copy_file(i["source"], i["destination"]),
    "move_file": lambda i: tool_move_file(i["source"], i["destination"]),
    "delete_file": lambda i: tool_delete_file(i["path"]),
    "confirm_file_action": lambda i: tool_confirm_file_action(),
    "cancel_file_action": lambda i: tool_cancel_file_action(),
    "copy_last_reply": lambda i: tool_copy_last_reply(),
    "set_timer": lambda i: tool_set_timer(i["duration"], i.get("label", "")),
    "set_reminder": lambda i: tool_set_reminder(i["minutes_from_now"], i["message"]),
    "list_timers": lambda i: tool_list_timers(),
    "cancel_timer": lambda i: tool_cancel_timer(i.get("label", "")),
}


def execute_tool(name, tool_input):
    """Call this from your main loop when Claude returns a tool_use block."""
    handler = _HANDLERS.get(name)
    if not handler:
        return f"Unknown tool requested: {name}"
    try:
        return handler(tool_input)
    except KeyError as e:
        return f"Missing required argument {e} for tool {name}, sir."
    except Exception as e:
        return f"Error running {name}, sir: {e}"



def tool_search_google(query, images=False):
    try:
        if not query.strip():
            return "I need something to search for, sir."

        if images:
            url = f"https://www.google.com/search?tbm=isch&q={quote_plus(query)}"
            opened = tool_open_url(url)
            if not isinstance(opened, str) or not opened.startswith("Opening "):
                return "I could not open that Google search, sir."
            return f"Opening Google Images for {query}, sir."

        url = f"https://www.google.com/search?q={quote_plus(query)}"
        opened = tool_open_url(url)
        if not isinstance(opened, str) or not opened.startswith("Opening "):
            return "I could not open that Google search, sir."
        return f"Searching Google for {query}, sir."

    except Exception as e:
        print("Google search error: details withheld.")
        return "I could not open that Google search, sir."

# ============================================================
# TIMERS & REMINDERS
# ============================================================
_active_timers = {}
_timer_id_counter = 0
_timer_lock = threading.Lock()
_speak_callback = None


def register_speak_callback(fn):
    """Call once from your main script at startup: register_speak_callback(speak)"""
    global _speak_callback
    _speak_callback = fn


def _fire_timer(timer_id):
    with _timer_lock:
        entry = _active_timers.pop(timer_id, None)
    if not entry:
        return  # cancelled before it fired

    if entry["kind"] == "timer":
        message = f"Sir, your timer{(' for ' + entry['label']) if entry['label'] else ''} is up."
    else:
        message = f"Sir, reminder: {entry['label']}."

    if _speak_callback:
        _speak_callback(message)
    else:
        print(f"[TIMER FIRED, no speak callback registered]: {message}")


def _parse_duration_to_seconds(duration_text):
    duration_text = duration_text.lower()
    total_seconds = 0

    hour_match = re.search(r"(\d+)\s*hour", duration_text)
    minute_match = re.search(r"(\d+)\s*min", duration_text)
    second_match = re.search(r"(\d+)\s*sec", duration_text)

    if hour_match:
        total_seconds += int(hour_match.group(1)) * 3600
    if minute_match:
        total_seconds += int(minute_match.group(1)) * 60
    if second_match:
        total_seconds += int(second_match.group(1))

    if total_seconds == 0:
        bare_number = re.search(r"(\d+)", duration_text)
        if bare_number:
            total_seconds = int(bare_number.group(1)) * 60

    return total_seconds


def tool_set_timer(duration, label=""):
    global _timer_id_counter

    seconds = _parse_duration_to_seconds(duration)
    if seconds <= 0:
        return "I couldn't understand that duration, sir. Try something like '10 minutes' or '1 hour'."
    if seconds > 12 * 3600:
        return "That's longer than 12 hours, sir — please set something shorter."

    with _timer_lock:
        _timer_id_counter += 1
        timer_id = _timer_id_counter
        fires_at = datetime.now() + timedelta(seconds=seconds)
        _active_timers[timer_id] = {"id": timer_id, "label": label, "fires_at": fires_at, "kind": "timer"}

    t = threading.Timer(seconds, _fire_timer, args=(timer_id,))
    t.daemon = True
    t.start()

    mins, secs = divmod(seconds, 60)
    hrs, mins = divmod(mins, 60)
    parts = []
    if hrs:
        parts.append(f"{hrs} hour{'s' if hrs != 1 else ''}")
    if mins:
        parts.append(f"{mins} minute{'s' if mins != 1 else ''}")
    if secs and not hrs:
        parts.append(f"{secs} second{'s' if secs != 1 else ''}")
    human_duration = " ".join(parts) if parts else f"{seconds} seconds"

    label_text = f" for {label}" if label else ""
    return f"Timer set{label_text}: {human_duration}, sir."


def tool_set_reminder(minutes_from_now, message):
    global _timer_id_counter

    try:
        minutes_from_now = float(minutes_from_now)
    except (TypeError, ValueError):
        return "I need a number of minutes for that reminder, sir."

    if minutes_from_now <= 0:
        return "That reminder time needs to be in the future, sir."
    if minutes_from_now > 24 * 60:
        return "That's more than 24 hours out, sir — I can only set reminders within a day for now."

    seconds = minutes_from_now * 60

    with _timer_lock:
        _timer_id_counter += 1
        timer_id = _timer_id_counter
        fires_at = datetime.now() + timedelta(seconds=seconds)
        _active_timers[timer_id] = {"id": timer_id, "label": message, "fires_at": fires_at, "kind": "reminder"}

    t = threading.Timer(seconds, _fire_timer, args=(timer_id,))
    t.daemon = True
    t.start()

    fires_at_str = fires_at.strftime("%I:%M %p").lstrip("0")
    return f"Reminder set for {fires_at_str}, sir: {message}"


def tool_list_timers():
    with _timer_lock:
        if not _active_timers:
            return "You have no active timers or reminders, sir."

        lines = []
        now = datetime.now()
        for entry in sorted(_active_timers.values(), key=lambda e: e["fires_at"]):
            remaining = (entry["fires_at"] - now).total_seconds()
            mins_left = max(0, int(remaining // 60))
            secs_left = max(0, int(remaining % 60))
            kind_word = "Timer" if entry["kind"] == "timer" else "Reminder"
            label = f" ({entry['label']})" if entry["label"] else ""
            lines.append(f"{kind_word}{label}: {mins_left}m {secs_left}s remaining")

    return " | ".join(lines) + ", sir."


def tool_cancel_timer(label=""):
    with _timer_lock:
        if not _active_timers:
            return "You have no active timers or reminders to cancel, sir."

        if not label:
            soonest_id = min(_active_timers, key=lambda k: _active_timers[k]["fires_at"])
            removed = _active_timers.pop(soonest_id, None)
            return f"Cancelled your {'timer' if removed['kind']=='timer' else 'reminder'}, sir." if removed else "Nothing to cancel, sir."

        matches = [k for k, v in _active_timers.items() if label.lower() in (v["label"] or "").lower()]
        if not matches:
            return f"I couldn't find a timer or reminder matching '{label}', sir."
        for k in matches:
            _active_timers.pop(k, None)
        return f"Cancelled {len(matches)} matching timer(s)/reminder(s), sir."



def get_available_tools():
    if _tool_state.file_pending is not None:
        # Only allow resolving the pending action — nothing else destructive can be queued
        blocked = {"delete_file", "move_file"}
        return [t for t in TOOLS if t["name"] not in blocked]
    return TOOLS

# Runtime policy: confirmations are authorized by a new user turn, never by the model.
_legacy_execute_tool = execute_tool


def _result(name, message, ok=False, status="unknown", verified=False):
    return {"tool": name, "ok": ok, "status": status,
            "verified": verified, "message": message}


def _expire_pending():
    if _tool_state.pending and time.monotonic() > _tool_state.pending["expires"]:
        _tool_state.pending = None
        _tool_state.file_pending = None


def begin_user_turn(text):
    with _tool_state.lock:
        import sys
        bridge = sys.modules.get('jarvis_desktop')
        active = getattr(bridge, '_active_request', None)
        request_id = getattr(active, 'request_id', None)
        active_origin = getattr(active, 'origin', None)
        if isinstance(active_origin, str) and active_origin != _tool_state.origin:
            raise ValueError('Tool origin does not match the active Core request.')
        _tool_state.begin_turn(text, request_id=request_id if isinstance(request_id, str) else None)
        _expire_pending()


def resolve_confirmation(text):
    answer = text.lower().strip().rstrip(".!?")
    with _tool_state.lock:
        _expire_pending()
        if answer in {"no", "cancel", "never mind", "no thanks"}:
            if not _tool_state.pending:
                return None
            _tool_state.pending = None
            _tool_state.file_pending = None
            return _result("cancel_file_action", "Action cancelled, sir.", True, "cancelled")
        if answer not in {"yes", "confirm", "yes please", "yes confirm"}:
            return None
        if not _tool_state.pending:
            return _result("confirm_file_action", "There is no action awaiting confirmation, sir.")
        pending = _tool_state.pending
        if _tool_state.turn <= pending["turn"]:
            return _result("confirm_file_action", "Please confirm in a new response, sir.", False, "blocked")
        _tool_state.pending = None
        try:
            if _request_cancelled():
                return _cancelled_result(pending['name'])
            if pending["name"] == "close_app":
                return _complete_app_close(pending["close_proposal"])
            if pending["name"] in {"move_file", "delete_file"}:
                source = _safe_path(pending["args"].get("source", pending["args"].get("path")), True)
                if not source.is_file() or (source.stat().st_size, source.stat().st_mtime_ns) != pending["fingerprint"]:
                    raise ValueError("The source changed; please prepare the action again.")
                if pending["name"] == "move_file":
                    _get_destination(source, str(pending["destination"]))
                if _request_cancelled():
                    return _cancelled_result(pending['name'])
                message = tool_confirm_file_action()
                if pending["name"] == "move_file":
                    verified = not source.exists() and pending["destination"].is_file()
                else:
                    verified = not source.exists()
                return _result(pending["name"], message, verified, "completed" if verified else "failed", verified)
            if _request_cancelled():
                return _cancelled_result(pending['name'])
            message = _legacy_execute_tool(pending["name"], pending["args"])
            return _classify_result(pending["name"], message)
        except Exception as error:
            return _result(pending["name"], f"Action not completed, sir: {error}", False, "failed")
        finally:
            _tool_state.file_pending = None


def _classify_result(name, message):
    # Legacy tools have text-only results. Do not present them as independently verified.
    failure = any(word in message.lower() for word in (
        "couldn't", "could not", "failed", "error", "unknown", "missing",
        "not installed", "don't see", "could not", "cannot", "need", "already exists"))
    return _result(name, message, not failure, "failed" if failure else "reported", False)


def execute_tool(name, tool_input):
    with _tool_state.lock:
        _expire_pending()
        if name == "confirm_file_action":
            return _result(name, "Confirmation must come from your next explicit yes or confirm, sir.", False, "blocked")
        if name == "cancel_file_action":
            return _result(name, "Please say cancel to cancel the pending action, sir.", False, "blocked")
        if name in {"move_file", "delete_file", "power_control", "empty_recycle_bin", "close_app"}:
            if _tool_state.pending:
                return _result(name, "Please confirm or cancel the pending action first, sir.", False, "blocked")
            if name == "power_control" and tool_input.get("action") not in {"shutdown", "restart", "sleep"}:
                return _result(name, "Unknown power action, sir.", False, "failed")
            if name == "close_app" and tool_input.get("app_name", "").lower().strip() not in PROCESS_NAMES:
                return _result(name, "Cannot close an application outside your approved application list, sir.", False, "blocked")
            close_result = None
            if name == "close_app":
                close_result = _prepare_app_close(tool_input["app_name"])
                if close_result.get('status') != 'pending_confirmation':
                    return close_result
            message = close_result['message'] if close_result else None
            if name in {"move_file", "delete_file"}:
                message = _legacy_execute_tool(name, tool_input)
                if not _tool_state.file_pending:
                    return _classify_result(name, message)
            pending = {"name": name, "args": dict(tool_input), "turn": _tool_state.turn,
                       "expires": time.monotonic() + CONFIRMATION_TIMEOUT_SECONDS}
            if close_result:
                pending["close_proposal"] = close_result["close_proposal"]
            if _tool_state.file_pending:
                source = _tool_state.file_pending["source"]
                pending["fingerprint"] = (source.stat().st_size, source.stat().st_mtime_ns)
                pending["destination"] = _tool_state.file_pending.get("destination")
            _tool_state.pending = pending
            if message is None:
                description = ("normally close " + tool_input["app_name"] + "; unsaved-work prompts are left for you" if name == "close_app" else "permanently empty the Recycle Bin" if name == "empty_recycle_bin" else tool_input["action"] + " the computer")
                message = f"Ready to {description}. Say yes to confirm or no to cancel, sir."
            return _result(name, message, True, "pending_confirmation")
        return _classify_result(name, _legacy_execute_tool(name, tool_input))


def get_available_tools():
    with _tool_state.lock:
        _expire_pending()
        blocked = {"confirm_file_action", "cancel_file_action"}
        if _tool_state.pending:
            blocked.update({"move_file", "delete_file", "power_control", "empty_recycle_bin", "close_app"})
        return [tool for tool in TOOLS if tool["name"] not in blocked]

# Durable reminders: SQLite stores deadlines; one worker delivers due entries.
import sqlite3
import math
_timer_worker_started = False
_TIMER_DB = os.path.join(BASE_DIR, "jarvis_timers.db")


from contextlib import contextmanager

@contextmanager
def _timer_db():
    conn = sqlite3.connect(_TIMER_DB, timeout=10)
    conn.execute("CREATE TABLE IF NOT EXISTS timers (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, label TEXT NOT NULL, deadline REAL NOT NULL)")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _durable_timer_worker():
    while True:
        if _speak_callback:
            with _timer_lock:
                with _timer_db() as conn:
                    due = conn.execute("SELECT id, kind, label FROM timers WHERE deadline <= ? ORDER BY deadline", (time.time(),)).fetchall()
                for timer_id, kind, label in due:
                    message = f"Sir, reminder: {label}." if kind == "reminder" else f"Sir, your timer{(' for ' + label) if label else ''} is up."
                    try:
                        _speak_callback(message)
                    except Exception as error:
                        print(f"Reminder delivery failed: {error}")
                        continue
                    with _timer_db() as conn:
                        conn.execute("DELETE FROM timers WHERE id = ?", (timer_id,))
        time.sleep(0.5)


def register_speak_callback(fn):
    global _speak_callback, _timer_worker_started
    with _timer_lock:
        _speak_callback = fn
        if not _timer_worker_started:
            _timer_worker_started = True
            threading.Thread(target=_durable_timer_worker, daemon=True).start()


def _save_timer(seconds, label, kind):
    if not math.isfinite(seconds) or seconds <= 0:
        return "I need a positive finite duration, sir."
    with _timer_lock:
        with _timer_db() as conn:
            conn.execute("INSERT INTO timers(kind, label, deadline) VALUES (?, ?, ?)", (kind, label, time.time() + seconds))
    return f"{'Reminder' if kind == 'reminder' else 'Timer'} set for {seconds:g} seconds{(': ' + label) if label else ''}, sir."


def tool_set_timer(duration, label=""):
    # Reject partially parsed or ambiguous input instead of silently guessing.
    normalized = str(duration).lower().strip()
    matches = list(re.finditer(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", normalized))
    remainder = normalized
    for match in reversed(matches):
        remainder = remainder[:match.start()] + remainder[match.end():]
    if not matches or remainder.replace("and", "").replace(",", "").strip():
        return "I couldn't understand that duration, sir. Include units, such as 10 minutes or 1.5 hours."
    seconds = sum(float(m[1]) * (3600 if m[2].startswith('h') else 60 if m[2].startswith('m') else 1) for m in matches)
    if seconds > 43200:
        return "I need a timer no longer than 12 hours, sir."
    return _save_timer(seconds, label, "timer")


def tool_set_reminder(minutes_from_now, message):
    try:
        seconds = float(minutes_from_now) * 60
    except (ValueError, TypeError):
        return "I need a number of minutes, sir."
    if not message.strip() or seconds > 86400:
        return "I need a reminder message and a duration within 24 hours, sir."
    return _save_timer(seconds, message, "reminder")


def tool_list_timers():
    with _timer_lock:
        with _timer_db() as conn:
            rows = conn.execute("SELECT id, kind, label, deadline FROM timers ORDER BY deadline").fetchall()
    if not rows:
        return "You have no active timers or reminders, sir."
    return " | ".join(f"{kind} #{tid} ({label}): {max(0, math.ceil(deadline-time.time()))} seconds remaining" for tid, kind, label, deadline in rows) + ", sir."


def tool_cancel_timer(label=""):
    with _timer_lock:
        with _timer_db() as conn:
            rows = conn.execute("SELECT id, label FROM timers ORDER BY deadline").fetchall()
            ids = [tid for tid, text in rows if label.lower() in text.lower()] if label else [row[0] for row in rows[:1]]
            if not ids:
                return "I couldn't find a matching timer or reminder, sir."
            conn.executemany("DELETE FROM timers WHERE id = ?", [(tid,) for tid in ids])
    return f"Cancelled {len(ids)} timer(s) or reminder(s), sir."


def tool_power_control(action):
    commands = {
        "shutdown": ["shutdown", "/s", "/t", "5"],
        "restart": ["shutdown", "/r", "/t", "5"],
        "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
    }
    if action not in commands:
        return "Unknown power action, sir."
    try:
        subprocess.run(commands[action], check=True, capture_output=True, timeout=10)
        return f"Windows accepted the {action} request, sir."
    except Exception as error:
        return f"Power control error, sir: {error}"

# Read-only intelligence tools retain structured evidence for the language model.
_intelligence = None
_UNTRUSTED_READ_TOOLS = frozenset({'observe_network_traffic','consult_sentinel','analyze_camera_snapshot','get_camera_analysis_status','capture_camera_snapshot','get_report_delivery_status','get_analysis_report','recall_notes',
    'research_web', 'read_document', 'analyze_screen', 'analyze_image', 'find_file',
    'get_calendar_events', 'list_outlook_calendars', 'get_calendar_event_details',
    'browser_read_page', 'browser_list_tabs', 'browser_status', 'browser_download_status', 'get_weather', 'get_mission_status', 'list_missions',
})


def mark_untrusted_content():
    _tool_state.has_untrusted_content = True

_base_begin_user_turn = begin_user_turn
_base_execute_tool = execute_tool


def register_intelligence(engine):
    global _intelligence
    _intelligence = engine
    from jarvis_intelligence import SCHEMAS
    existing = {tool["name"] for tool in TOOLS}
    TOOLS.extend(tool for tool in SCHEMAS if tool["name"] not in existing)


def begin_user_turn(text):
    _base_begin_user_turn(text)


def execute_tool(name, tool_input):
    if _intelligence and name in _intelligence.handlers:
        if name == "analyze_screen" and not re.search(
            r"screen|window|look at (?:this|that)|see (?:this|that)|this error|what.*looking at", _tool_state.user_text, re.I):
            return _result(name, "Please explicitly ask me to inspect your screen or active window, sir.", False, "blocked")
        return _intelligence.execute(name, tool_input)
    return _base_execute_tool(name, tool_input)

_calendar = None
_pre_calendar_execute_tool = execute_tool


def register_calendar(engine):
    global _calendar, _calendar_actions
    _calendar = engine
    from jarvis_calendar_actions import CalendarActions, SCHEMAS as ACTION_SCHEMAS
    _calendar_actions = CalendarActions(engine)
    from jarvis_calendar import SCHEMAS
    SCHEMAS = SCHEMAS + ACTION_SCHEMAS
    existing = {tool["name"] for tool in TOOLS}
    TOOLS.extend(tool for tool in SCHEMAS if tool["name"] not in existing)


def execute_tool(name, tool_input):
    if _calendar and name in _calendar.handlers:
        return _calendar.execute(name, tool_input)
    return _pre_calendar_execute_tool(name, tool_input)


# Calendar writes share the existing confirmation gate with file and power actions.
_calendar_actions = None
_calendar_read_execute = execute_tool
_calendar_base_confirmation = resolve_confirmation
_calendar_base_available = get_available_tools


def execute_tool(name, tool_input):
    if _calendar_actions and name in _calendar_actions.handlers:
        from jarvis_calendar_actions import WRITE_TOOLS
        if name not in WRITE_TOOLS:
            return _calendar_actions.execute(name, tool_input)
        with _tool_state.lock:
            _expire_pending()
            if _tool_state.pending:
                return _result(name, "Confirm or cancel the pending action first, sir.", False, "blocked")
            result = _calendar_actions.execute(name, tool_input)
            proposal = result.pop("proposal", None)
            if proposal:
                _tool_state.pending = {"name": name, "args": dict(tool_input), "turn": _tool_state.turn,
                    "expires": time.monotonic() + 120, "calendar_proposal": proposal}
            return result
    return _calendar_read_execute(name, tool_input)


def resolve_confirmation(text):
    with _tool_state.lock:
        _expire_pending()
        if _tool_state.pending and "calendar_proposal" in _tool_state.pending:
            answer = text.lower().strip().rstrip(".!?")
            if answer in {"no", "cancel", "never mind", "no thanks"}:
                _tool_state.pending = None
                return _result("cancel_calendar_action", "Calendar change cancelled, sir.", True, "cancelled")
            if answer not in {"yes", "confirm", "yes please", "yes confirm"}:
                return None
            if _tool_state.turn <= _tool_state.pending["turn"]:
                return _result(_tool_state.pending["name"], "Please confirm in a new response, sir.", False, "blocked")
            pending = _tool_state.pending
            _tool_state.pending = None
            if _request_cancelled():
                return _cancelled_result(pending['name'])
            return _calendar_actions.commit(pending["calendar_proposal"], cancelled=_request_cancelled)
    return _calendar_base_confirmation(text)


def get_available_tools():
    with _tool_state.lock:
        _expire_pending()
        available = _calendar_base_available()
        if _tool_state.pending:
            from jarvis_calendar_actions import WRITE_TOOLS
            available = [tool for tool in available if tool["name"] not in WRITE_TOOLS]
        return available


_browser = None
_pre_browser_execute = execute_tool
_pre_browser_confirmation = resolve_confirmation
_pre_browser_available = get_available_tools


def register_browser(engine):
    global _browser
    _browser = engine
    from jarvis_browser import SCHEMAS
    existing = {tool["name"] for tool in TOOLS}
    TOOLS.extend(tool for tool in SCHEMAS if tool["name"] not in existing)


def execute_tool(name, tool_input):
    if _browser and name in _browser.handlers:
        if name == "browser_read_page" and re.search(
                r"\b(?:don't|do not|never)\b.{0,30}\b(?:read|summari[sz]e|explain|describe|analy[sz]e)\b", _tool_state.user_text, re.I):
            return _result(name, "I will not read that browser page, sir.", False, "blocked")
        if name == "browser_read_page" and not re.search(
                r"page|tab|website|browser|chrome|article|read (?:this|that)|summari[sz]e (?:this|that)|compare (?:these|those)", _tool_state.user_text, re.I):
            return _result(name, "Please explicitly ask me to read the browser page, sir.", False, "blocked")
        from jarvis_browser import CONFIRMED_TOOLS
        if name in CONFIRMED_TOOLS:
            with _tool_state.lock:
                _expire_pending()
                if _tool_state.pending:
                    return _result(name, "Confirm or cancel the pending action first, sir.", False, "blocked")
                result = _browser.execute(name, tool_input)
                proposal = result.pop("proposal", None)
                if proposal:
                    _tool_state.pending = {"name": name, "turn": _tool_state.turn,
                        "expires": time.monotonic() + 120, "browser_proposal": proposal}
                return result
        return _browser.execute(name, tool_input)
    return _pre_browser_execute(name, tool_input)


def resolve_confirmation(text):
    with _tool_state.lock:
        _expire_pending()
        if _tool_state.pending and "browser_proposal" in _tool_state.pending:
            answer = text.lower().strip().rstrip(".!?")
            if answer in {"no", "cancel", "never mind", "no thanks"}:
                _tool_state.pending = None
                return _result("cancel_browser_action", "Chrome action cancelled, sir.", True, "cancelled")
            if answer not in {"yes", "confirm", "yes please", "yes confirm"}:
                return None
            if _tool_state.turn <= _tool_state.pending["turn"]:
                return _result(_tool_state.pending["name"], "Please confirm in a new response, sir.", False, "blocked")
            pending = _tool_state.pending
            _tool_state.pending = None
            if _request_cancelled():
                return _cancelled_result(pending['name'])
            return _browser.commit(pending["browser_proposal"], cancelled=_request_cancelled)
    return _pre_browser_confirmation(text)


def get_available_tools():
    with _tool_state.lock:
        available = _pre_browser_available()
        if _tool_state.pending:
            from jarvis_browser import CONFIRMED_TOOLS
            available = [tool for tool in available if tool["name"] not in CONFIRMED_TOOLS]
        return available


# The serial main loop selects the conversation origin before processing a turn.
# A "yes" on the desktop cannot authorize a Telegram proposal, or vice versa.


def _request_cancelled():
    # Main imports the desktop bridge first; do not start/import it from a tool.
    import sys
    bridge = sys.modules.get('jarvis_desktop')
    for name in ('cancel_turn', 'shutdown'):
        event = getattr(bridge, name, None)
        if event is not None and event.is_set() is True:
            return True
    return False


def _cancelled_result(name):
    cancel_origin_pending()
    return _result(name, 'Stopped before starting this step. Previously started actions may have completed.', False, 'cancelled')


# Shared permission registry: adding a schema alone never grants execution.
_PERMISSION_READ = frozenset({'observe_network_traffic','consult_sentinel','get_camera_analysis_status','get_report_delivery_status','get_analysis_report',
    'recall_notes', 'get_app_status', 'find_file', 'get_weather', 'system_status', 'list_timers',
    'research_web', 'list_outlook_calendars', 'get_calendar_events',
    'find_calendar_free_time', 'get_calendar_event_details',
    'browser_status', 'browser_list_tabs', 'browser_download_status', 'get_mission_status', 'list_missions',
})
_PERMISSION_ACTION = frozenset({'discard_camera_snapshot','cancel_analysis_report',
    'remember_note', 'open_app', 'open_url', 'open_path', 'create_folder', 'spotify_control',
    'system_volume', 'lock_screen', 'search_google', 'create_text_file',
    'create_document', 'copy_file', 'copy_last_reply', 'set_timer',
    'set_reminder', 'cancel_timer', 'browser_open_tab', 'browser_new_window',
    'browser_search', 'browser_switch_tab', 'browser_google_doc', 'start_read_report_mission', 'start_collection_report_mission', 'cancel_mission', 'pause_mission', 'resume_mission',
})
_PERMISSION_CONFIRM = frozenset({'analyze_camera_snapshot','send_report_telegram','start_analysis_report', 'export_analysis_report','correct_note', 'forget_note', 'export_notes',
    'close_app', 'move_file', 'delete_file', 'power_control', 'empty_recycle_bin',
    'create_calendar_event', 'reschedule_calendar_event', 'cancel_calendar_event',
    'browser_close_tabs', 'browser_download',
})
_PERMISSION_EXPLICIT = {
    'capture_camera_snapshot': r'\b(?:camera|webcam)\b',
    'take_screenshot': r'screenshot|screen\s*(?:shot|capture)|capture.{0,30}screen',
    'analyze_screen': r'screen|window|look at (?:this|that)|see (?:this|that)|this error|what.*looking at',
    'read_document': r'read|summari[sz]e|analy[sz]e|review|document|pdf|file|report',
    'analyze_image': r'image|photo|picture|diagram|look at|analy[sz]e|describe|what.*(?:this|that)',
    'browser_read_page': r'page|tab|website|browser|chrome|article|read (?:this|that)|summari[sz]e (?:this|that)|compare (?:these|those)',
}
TOOL_PERMISSIONS = dict.fromkeys(_PERMISSION_READ, 'read')
TOOL_PERMISSIONS.update(dict.fromkeys(_PERMISSION_ACTION, 'action'))
TOOL_PERMISSIONS.update(dict.fromkeys(_PERMISSION_CONFIRM, 'confirm'))
TOOL_PERMISSIONS.update(dict.fromkeys(_PERMISSION_EXPLICIT, 'explicit_request'))
TOOL_PERMISSIONS.update({'confirm_file_action':'internal_only', 'cancel_file_action':'internal_only'})


def _permission_denial(name, arguments, phase='dispatch'):
    if _tool_state.origin not in {'local', 'telegram'}:
        return 'This request has no recognized conversation origin.'
    if not isinstance(arguments, dict):
        return 'Tool arguments must be a structured object.'
    category = TOOL_PERMISSIONS.get(name) if isinstance(name, str) else None
    if category is None:
        return 'This tool has no approved permission rule and cannot run.'
    if _operating_controls is not None:
        denial = _operating_controls.tool_denial(name, category)
        if denial:return denial
        if phase == 'confirm' and _tool_state.pending and _tool_state.pending.get('operating_revision',0) != _operating_controls.snapshot()['revision']:
            return 'Operating controls changed since the preview. Cancel and prepare a fresh action.'
    if name in {'start_read_report_mission','start_collection_report_mission'} and phase == 'dispatch':
        paths = arguments.get('paths') if name == 'start_collection_report_mission' else [arguments.get('path')]
        if arguments.get('start_paused') is True and not re.search(r'\b(?:pause|paused|hold)\b', _tool_state.user_text, re.I):
            return 'Please explicitly request preparing the mission paused.'
        if (not re.search(r'\b(?:mission|background|persistent|checkpoint)\b', _tool_state.user_text, re.I)
                or not isinstance(paths, list) or not paths or len(paths)>5
                or any(not isinstance(path,str) or not path or not re.search(r'(?<![\w./\\])'+re.escape(path)+r'(?![\w./\\])',_tool_state.user_text,re.I) for path in paths)):
            return 'Please explicitly request a report mission and supply every exact source path.'
        if name == 'start_collection_report_mission' and (len(paths)<2 or re.search(r"\b(?:don't|do not|never)\b",_tool_state.user_text,re.I)):
            return 'Please explicitly select two to five source files for the collection mission.'
    if name == 'get_mission_status' and arguments.get('include_excerpt') is True and phase == 'dispatch':
        if not re.search(r'excerpt|contents|read.{0,30}report|show.{0,30}report|summari[sz]e.{0,30}report', _tool_state.user_text, re.I):
            return 'Please explicitly ask to read the saved report excerpt before I send its contents to the AI.'
    if name in {'pause_mission', 'resume_mission'} and phase == 'dispatch':
        verb = r'\b(?:pause|hold)\b' if name == 'pause_mission' else r'\b(?:resume|continue)\b'
        if (not re.search(verb, _tool_state.user_text, re.I)
                or re.search(r"\b(?:don't|do not|never)\b", _tool_state.user_text, re.I)):
            return 'Please explicitly ask to pause or resume the saved mission.'
    if name == 'cancel_mission' and phase == 'dispatch' and not re.search(r'\b(?:cancel|stop)\b', _tool_state.user_text, re.I):
        return 'Please explicitly ask to cancel that mission.'

    if _tool_state.has_untrusted_content and phase == 'dispatch':
        # Reads that send a new query/image/document externally can leak content too.
        if category in {'action', 'confirm'} or name in {'research_web', 'read_document', 'analyze_image', 'analyze_screen', 'take_screenshot', 'browser_read_page'}:
            from jarvis_decisions import untrusted_action_denial
            if name in {'read_document', 'analyze_image'}:
                target = arguments.get('path')
                if not isinstance(target, str) or not target or target.casefold() not in _tool_state.user_text.casefold():
                    return 'Please supply the exact file path in your request before I inspect another file from outside content.'
            elif name == 'research_web':
                query = arguments.get('query')
                if not isinstance(query, str) or not query or query.casefold() not in _tool_state.user_text.casefold():
                    return 'Please specify the next research query yourself; outside content cannot authorize a new external query.'
            elif name in {'correct_note', 'forget_note', 'export_notes', 'start_analysis_report', 'export_analysis_report', 'send_report_telegram', 'analyze_camera_snapshot'}:
                pass  # Preview only; adapter requires exact user text, then a new human confirmation.
            elif category in {'action', 'confirm'}:
                denial = untrusted_action_denial(_tool_state.user_text, name, arguments)
                if denial:
                    return denial
            else:
                return 'Please request that additional inspection in a separate turn.'
    if category == 'internal_only':
        return 'Confirmation and cancellation must come from your own reply, not a model tool call.'
    if phase == 'confirm' and category != 'confirm':
        return 'This tool is not approved for confirmation dispatch.'
    if phase != 'confirm' and _tool_state.pending and category in {'action', 'confirm'}:
        return 'Please confirm or cancel the pending action before starting another action.'
    camera_repeat=(name=='capture_camera_snapshot' and _camera_tools is not None and not _tool_state.has_untrusted_content
                   and _camera_tools.allows_repeat(_tool_state.user_text,_tool_state.origin,_tool_state.turn))
    if name == 'capture_camera_snapshot':
        if _tool_state.origin != 'local':
            return 'Local camera capture is available on the desktop; use the paired Telegram /camera workflow remotely.'
        if os.environ.get('JARVIS_CAMERA_ENABLED','1') != '1':
            return 'Camera access is disabled by the local owner setting.'
        # Discovery describes capabilities. Execution still needs a direct human request.
        if phase == 'discovery':
            return None
        from jarvis_camera import is_capture_request
        if not camera_repeat and not is_capture_request(_tool_state.user_text):
            return 'No new photo was taken. I could not confirm a current camera request from that wording. If you are asking about an earlier look, I can only use its actual result.'
        return None
    if category == 'explicit_request' and not camera_repeat:
        if (re.search(r"\b(?:don't|do not|never)\b", _tool_state.user_text, re.I)
                or not re.search(_PERMISSION_EXPLICIT[name], _tool_state.user_text, re.I)):
            return 'Please explicitly request that screen, image, document or page inspection first.'
    return None




def _read_app_status(app_name):
    from jarvis_action_checks import app_status
    return app_status(_canonical_app_name(app_name), OPEN_PROCESS_NAMES, psutil,
                      window_probe=lambda pids: _app_window_probe(app_name, pids))


def verify_recent_app(text):
    # Only an immediate, unambiguous follow-up may reuse the previous app target.
    normalized = re.sub(r'[^a-z0-9 ]', '', str(text).lower())
    normalized = ' '.join(normalized.split())
    if normalized not in {'are you sure', 'are u sure', 'u sure', 'you sure',
                          'check again', 'double check', 'double check that',
                          'is it open', 'is it still open', 'really'}:
        return None
    with _tool_state.lock:
        _expire_pending()
        prior = _tool_state.recent_app_checks.get(_tool_state.origin)
        if _tool_state.pending or not prior or prior['turn'] != _tool_state.turn - 1:
            return None
        checked = _read_app_status(prior['app_name'])
        _tool_state.recent_app_checks[_tool_state.origin] = dict(prior, turn=_tool_state.turn)
        return checked

_origin_execute = execute_tool
_origin_confirmation = resolve_confirmation


def set_conversation_origin(origin):
    if origin not in {'local', 'telegram'}:
        raise ValueError('Unknown conversation origin.')
    _tool_state.origin = origin


def cancel_origin_pending(origin=None):
    with _tool_state.lock:
        if _tool_state.pending and _tool_state.pending.get('origin', 'local') == (origin or _tool_state.origin):
            _tool_state.pending = None
            _tool_state.file_pending = None


def execute_tool(name, tool_input):
    if os.environ.get('JARVIS_TRIAL') == '1' and (
            name.startswith('browser_') or 'calendar' in name
            or name in {'spotify_control', 'power_control', 'empty_recycle_bin'}):
        return _result(name, 'That integration is disabled in this isolated trial, sir.', False, 'blocked')
    with _tool_state.lock:
        if _request_cancelled():
            return _cancelled_result(name)
        _expire_pending()
        _tool_state.recent_app_checks.pop(_tool_state.origin, None)
        denial = _permission_denial(name, tool_input)
        if denial:
            return _result(name, denial, False, 'blocked')
        if _tool_state.pending and _tool_state.pending.get('origin', 'local') != _tool_state.origin:
            return _result(name, 'A confirmation is waiting in the other conversation. Confirm or cancel it there first, sir.', False, 'blocked')
        if name == 'observe_network_traffic':
            global _sentinel_sample
            callback = globals().get('_sentinel_observer')
            if _tool_state.origin != 'local' or callback is None:
                return _result(name, 'Local network observation is available in desktop chat.', False, 'blocked')
            request_id = _tool_state.current.request_id
            cached = globals().get('_sentinel_sample')
            if cached is not None and cached['request_id'] == request_id:
                result = dict(cached['result'])
            else:
                result = callback()
                _sentinel_sample = {'request_id': request_id, 'result': dict(result)}
        elif name == 'consult_sentinel':
            callback = globals().get('_sentinel_consult')
            if callback is None:
                return _result(name, 'Sentinel is unavailable.', False, 'failed')
            question = tool_input.get('question')
            if not isinstance(question, str) or not question.strip() or len(question) > 2000:
                return _result(name, 'Please ask a short network-analysis question.', False, 'blocked')
            message = callback(question)
            result = _result(name, message, bool(message), 'reported')
        elif _mission_tools is not None and name in _mission_tools.handlers:
            result = _mission_tools.execute(name, tool_input, origin=_tool_state.origin, cancelled=_request_cancelled)
        elif _camera_tools is not None and name in _camera_tools.handlers:
            camera_input = dict(tool_input)
            if name == 'analyze_camera_snapshot':
                camera_input['question'] = _tool_state.user_text.strip()
            result = _camera_tools.execute(name, camera_input, origin=_tool_state.origin, user_text=_tool_state.user_text, cancelled=_request_cancelled, turn=_tool_state.turn)
            proposal = result.pop('proposal',None)
            if proposal is not None:
                _tool_state.pending={'name':name,'args':dict(tool_input),'turn':_tool_state.turn,'expires':time.monotonic()+120,'origin':_tool_state.origin,'request_id':_tool_state.current.request_id,'camera_proposal':proposal}
        elif _analysis_tools is not None and name in _analysis_tools.handlers:
            analysis_input = dict(tool_input)
            if name == 'start_analysis_report':
                # The user's current words define the approved objective, not model-generated text.
                analysis_input['objective'] = _tool_state.user_text.strip()
            result = _analysis_tools.execute(name, analysis_input, origin=_tool_state.origin, user_text=_tool_state.user_text, cancelled=_request_cancelled)
            proposal = result.pop('proposal', None)
            if proposal is not None:
                _tool_state.pending = {'name':name, 'args':dict(tool_input), 'turn':_tool_state.turn,
                                       'expires':time.monotonic()+120, 'origin':_tool_state.origin,
                                       'request_id':_tool_state.current.request_id, 'analysis_proposal':proposal}
        elif _memory_tools is not None and name in _memory_tools.handlers:
            result = _memory_tools.execute(name, tool_input, origin=_tool_state.origin, user_text=_tool_state.user_text, untrusted=_tool_state.has_untrusted_content, cancelled=_request_cancelled)
            proposal = result.pop('proposal', None)
            if proposal is not None:
                _tool_state.pending = {'name':name, 'args':dict(tool_input), 'turn':_tool_state.turn,
                                       'expires':time.monotonic()+120, 'origin':_tool_state.origin,
                                       'request_id':_tool_state.current.request_id, 'memory_proposal':proposal}
        elif name == 'get_app_status':
            result = _read_app_status(tool_input.get('app_name', ''))
        elif name == 'open_app':
            from jarvis_action_checks import open_app
            import jarvis_desktop as desktop
            app_name = _canonical_app_name(tool_input['app_name'])
            result = open_app(app_name, OPEN_PROCESS_NAMES, _resolve_app_path,
                              psutil, lambda args: subprocess.Popen(_app_launch_args(app_name, args[0])),
                              cancelled=desktop.cancel_turn.is_set,
                              window_probe=lambda pids: _app_window_probe(app_name, pids))
        elif name == 'spotify_control':
            from jarvis_action_checks import spotify_action
            import jarvis_desktop as desktop
            if not SPOTIFY_ENABLED:
                result = _result(name, 'Spotify playback control is not configured. I can open the app.', False, 'failed')
            else:
                result = spotify_action(_get_spotify_client(), tool_input['action'], tool_input.get('query'),
                                        cancelled=desktop.cancel_turn.is_set)
        else:
            result = _origin_execute(name, tool_input)
        if name in _UNTRUSTED_READ_TOOLS:
            mark_untrusted_content()
        if name in {'open_app', 'get_app_status'} and result.get('ok') is True:
            _tool_state.recent_app_checks[_tool_state.origin] = {
                'app_name': tool_input.get('app_name', ''), 'turn': _tool_state.turn}
        if _tool_state.pending:
            if _operating_controls is not None:
                _tool_state.pending.setdefault('operating_revision', _operating_controls.snapshot()['revision'])
            _tool_state.pending['origin'] = _tool_state.origin
            _tool_state.pending.setdefault('request_id', _tool_state.current.request_id)
        return result


def resolve_confirmation(text):
    with _tool_state.lock:
        if _request_cancelled():
            return _cancelled_result('confirmation')
        _expire_pending()
        answer = text.lower().strip().rstrip('.!?')
        if _tool_state.pending and 'camera_proposal' in _tool_state.pending:
            from jarvis_edith import confirms_camera_upload
            if confirms_camera_upload(text):
                answer = 'yes'
        if _tool_state.pending and answer in {'yes', 'confirm', 'yes please', 'yes confirm'}:
            denial = _permission_denial(_tool_state.pending['name'], _tool_state.pending.get('args', {}), phase='confirm')
            if denial:
                return _result(_tool_state.pending['name'], denial, False, 'blocked')
        if (_tool_state.pending and _tool_state.pending.get('origin', 'local') != _tool_state.origin
                and answer in {'yes', 'confirm', 'yes please', 'yes confirm', 'no', 'cancel', 'never mind', 'no thanks'}):
            return _result('confirmation', 'Please confirm or cancel in the conversation that requested the action, sir.', False, 'blocked')
        if _tool_state.pending and ('memory_proposal' in _tool_state.pending or 'analysis_proposal' in _tool_state.pending or 'camera_proposal' in _tool_state.pending):
            is_camera='camera_proposal' in _tool_state.pending
            is_analysis = 'analysis_proposal' in _tool_state.pending
            if answer in {'no', 'cancel', 'never mind', 'no thanks'}:
                _tool_state.pending = None
                return _result('cancel_camera_analysis' if is_camera else ('cancel_analysis_action' if is_analysis else 'cancel_memory_action'), 'Camera upload cancelled.' if is_camera else ('Analysis proposal cancelled.' if is_analysis else 'Memory change cancelled.'), True, 'cancelled')
            if answer not in {'yes', 'confirm', 'yes please', 'yes confirm'}:
                return None
            if _tool_state.turn <= _tool_state.pending['turn']:
                return _result(_tool_state.pending['name'], 'Please confirm in a new response.', False, 'blocked')
            pending = _tool_state.pending
            _tool_state.pending = None
            engine = _camera_tools if is_camera else (_analysis_tools if is_analysis else _memory_tools)
            return engine.commit(pending['camera_proposal' if is_camera else ('analysis_proposal' if is_analysis else 'memory_proposal')], origin=_tool_state.origin, cancelled=_request_cancelled)
        return _origin_confirmation(text)


# Read-only status remains available in the isolated trial.
TOOLS.append({"name": "get_app_status",
    "description": "Check whether a configured app is running and has a visible window. Read-only; does not launch apps or check media playback. Use to verify app-open claims.",
    "input_schema": {"type": "object", "properties": {"app_name": {"type": "string"}}, "required": ["app_name"]}})


_permission_base_available = get_available_tools


def get_available_tools():
    with _tool_state.lock:
        _expire_pending()
        return [tool for tool in _permission_base_available()
                if not _permission_denial(tool['name'], {}, phase='discovery')]


def register_missions(engine):
    global _mission_tools
    _mission_tools = engine
    from jarvis_mission_service import SCHEMAS
    existing = {tool['name'] for tool in TOOLS}
    TOOLS.extend(tool for tool in SCHEMAS if tool['name'] not in existing)


def register_memory(engine):
    global _memory_tools
    _memory_tools = engine
    from jarvis_memory_tools import SCHEMAS
    existing = {tool['name'] for tool in TOOLS}
    TOOLS.extend(tool for tool in SCHEMAS if tool['name'] not in existing)


def register_analysis(engine):
    global _analysis_tools
    _analysis_tools = engine
    from jarvis_analysis_tools import SCHEMAS
    existing = {tool['name'] for tool in TOOLS}
    TOOLS.extend(tool for tool in SCHEMAS if tool['name'] not in existing)


def register_camera(engine):
    global _camera_tools
    _camera_tools=engine
    from jarvis_camera import SCHEMAS
    existing={tool['name'] for tool in TOOLS}
    TOOLS.extend(tool for tool in SCHEMAS if tool['name'] not in existing)


def repeat_recent_camera(text):
    """Deterministic immediate follow-up, authorized by a fresh successful receipt."""
    with _tool_state.lock:
        if (_camera_tools is None or _tool_state.has_untrusted_content
                or not _camera_tools.allows_repeat(text,_tool_state.origin,_tool_state.turn)):
            return None
        return execute_tool('capture_camera_snapshot',{})


def prepare_requested_camera_analysis(text):
    """Explicit user analysis is a new consent preview, never a stale-status lookup."""
    with _tool_state.lock:
        vision=getattr(_camera_tools,'vision',None)
        if vision is None or not vision.is_direct_request(text,_tool_state.origin,_tool_state.turn):
            return None
        return execute_tool('analyze_camera_snapshot',{'question':text})


def register_sentinel(callback, observer=None):
    """Register a bounded conversational specialist in the existing tool loop."""
    global _sentinel_consult, _sentinel_observer
    _sentinel_consult = callback
    _sentinel_observer = observer
    if not any(tool['name'] == 'consult_sentinel' for tool in TOOLS):
        TOOLS.append({
            'name': 'consult_sentinel',
            'description': 'Ask Sentinel for defensive network analysis using its recent observations and relevant question context. Read-only advice. Can explain the last local traffic sample. Cannot run tools, scan networks, or control apps. Use ordinary tools for app actions and keep the conversation flowing across topics.',
            'input_schema': {'type': 'object', 'properties': {'question': {'type': 'string', 'maxLength': 2000}}, 'required': ['question'], 'additionalProperties': False},
        })
    if observer is not None and not any(tool['name'] == 'observe_network_traffic' for tool in TOOLS):
        TOOLS.append({
            'name': 'observe_network_traffic',
            'description': 'Collect a fresh five-second local Windows network sample when the user asks to analyze/check their current network traffic. Read-only interface byte counters/rates, application socket ownership, listening bindings, and Windows Defender/firewall configuration. Also use for local security posture checks. Protection inspection may add up to eight seconds. Available in desktop chat. Explain the measured results, then consult Sentinel for deeper analysis if useful. Use this instead of requesting pasted command output. No active network scan or packet payload collection.',
            'input_schema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
        })
