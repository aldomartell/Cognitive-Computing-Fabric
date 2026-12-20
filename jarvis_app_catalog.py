"""Shared owner-maintained application allowlist. No execution on import."""
import os

APP_PATHS = {
    "chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "word": r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
    "notepad": r"C:\Windows\notepad.exe",
    "spotify": os.environ.get("JARVIS_SPOTIFY_EXE", "Spotify.exe"),
}

# Process names as they appear in Task Manager, for close_app
PROCESS_NAMES = {
    "chrome": "chrome.exe",
    "word": "WINWORD.EXE",
    "notepad": "notepad.exe",
    "spotify": "Spotify.exe",
}


# Launch permissions are separate from the existing close-app allowlist.
APP_ALIASES = {
    'google chrome':'chrome', 'googlechrome':'chrome', 'microsoft outlook classic':'outlook classic',
    'vs code':'vscode', 'visual studio code':'vscode', 'code':'vscode',
    'file explorer':'explorer', 'windows explorer':'explorer',
    'windows settings':'settings', 'outlook classic':'outlook classic',
    'microsoft outlook':'outlook', 'whats app':'whatsapp',
}
PACKAGED_APPS = {
    'outlook':'Microsoft.OutlookForWindows_8wekyb3d8bbwe!Microsoft.OutlookforWindows',
    'whatsapp':'5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App',
    'settings':'windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel',
}
APP_PATHS.update({
    'vscode': os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Microsoft VS Code', 'Code.exe'),
    'explorer': r'C:\Windows\explorer.exe',
    'outlook classic': r'C:\Program Files\Microsoft Office\root\Office16\OUTLOOK.EXE',
    **{key:r'C:\Windows\explorer.exe' for key in PACKAGED_APPS},
})
OPEN_PROCESS_NAMES = dict(PROCESS_NAMES, **{
    'vscode':'Code.exe', 'explorer':'explorer.exe', 'outlook':'olk.exe',
    'outlook classic':'OUTLOOK.EXE', 'whatsapp':'WhatsApp.exe', 'settings':'SystemSettings.exe',
})


def _canonical_app_name(name):
    key = ' '.join(str(name).lower().split())
    return APP_ALIASES.get(key, key)


def _app_launch_args(name, path):
    key = _canonical_app_name(name)
    if key not in APP_PATHS or path != APP_PATHS[key]:
        raise ValueError('Application launch target is not approved.')
    if key in PACKAGED_APPS:
        return [path, 'shell:AppsFolder\\' + PACKAGED_APPS[key]]
    return [path]


def _app_window_probe(name, pids):
    from jarvis_action_checks import visible_window
    if _canonical_app_name(name) == 'explorer':
        return visible_window(pids, class_names={'CabinetWClass', 'ExploreWClass'})
    return visible_window(pids)



def _resolve_app_path(app_name):
    key = _canonical_app_name(app_name)
    if key in APP_PATHS and os.path.exists(APP_PATHS[key]):
        return APP_PATHS[key]
    return None

