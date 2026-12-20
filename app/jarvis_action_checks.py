"""Read-back checks for app launch and Spotify; no blind side-effect retries."""
import ctypes
import os
import re
import time


def result(tool, message, ok=False, verified=False, status='uncertain', **extra):
    return dict(tool=tool, message=message, ok=ok, verified=verified, status=status, **extra)


def normalized(text):
    return re.sub(r'[^a-z0-9]+', ' ', str(text).lower()).strip()


def running_pids(psutil, executable):
    found = []
    for proc in psutil.process_iter(['name', 'pid']):
        try:
            if str(proc.info.get('name') or '').lower() == executable.lower():
                found.append(proc.info.get('pid', getattr(proc, 'pid', 0)))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return found


def visible_window(pids, class_names=None):
    """None means the Windows inspection itself was unavailable."""
    if os.name != 'nt':
        return None
    try:
        from ctypes import wintypes
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        if class_names:
            user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            user32.GetClassNameW.restype = ctypes.c_int
        found = []
        @callback_type
        def visit(hwnd, param):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids and user32.IsWindowVisible(hwnd):
                if class_names:
                    name = ctypes.create_unicode_buffer(256)
                    if user32.GetClassNameW(hwnd, name, len(name)) and name.value in class_names:
                        found.append(True)
                else:
                    found.append(True)
            return True
        if not user32.EnumWindows(visit, 0):
            return None
        return bool(found)
    except Exception:
        return None


def open_app(app_name, process_names, resolve_path, psutil, popen, cancelled=lambda: False,
             window_probe=visible_window, sleep=time.sleep):
    app_name = str(app_name).strip()
    executable = process_names.get(app_name.lower())
    before = running_pids(psutil, executable) if executable else []
    if before and window_probe(before) is True:
        return result('open_app', f'{app_name.title()} is open.', True, True, 'completed', verification='visible_window')
    path = resolve_path(app_name)
    if not path:
        return result('open_app', f"I couldn't find {app_name} on this computer.", status='failed')
    if cancelled():
        return result('open_app', 'Stopped before opening the app.', status='cancelled')
    try:
        popen([path])
    except Exception:
        return result('open_app', f"I couldn't launch {app_name}.", status='failed')
    seen = []
    for attempt in range(12):
        if cancelled():
            return result('open_app', f'Stopped checking {app_name}. It may already have opened.', status='uncertain')
        seen = running_pids(psutil, executable) if executable else []
        if seen and window_probe(seen) is True:
            return result('open_app', f'{app_name.title()} is open.', True, True, 'completed', verification='visible_window')
        if attempt < 11:
            sleep(0.2)
    if seen:
        return result('open_app', f'{app_name.title()} is running, but its window is not visible.', True, True,
                      'completed', verification='process_running')
    return result('open_app', f'I requested {app_name} to open, but could not confirm it started.',
                  status='uncertain')


def select_track(query, tracks):
    """Do not silently substitute a different title for a requested title."""
    query = str(query).strip()
    title_filter = re.search(r'track:\s*"([^"]+)"', query, re.I)
    artist_filter = re.search(r'artist:\s*"([^"]+)"', query, re.I)
    q = normalized(query)
    matched = []
    for track in tracks:
        title = normalized(track.get('name', ''))
        artists = [normalized(a.get('name', '')) for a in track.get('artists', [])]
        if not title or not track.get('uri'):
            continue
        if title_filter:
            exact_title = normalized(title_filter.group(1))
            title_match = title == exact_title
        else:
            title_match = f' {title} ' in f' {q} '
            if title_match:
                remainder = normalized(q.replace(title, '', 1))
                remainder = re.sub(r'\b(?:play|song|track|by|please|the)\b', '', remainder).strip()
                if remainder and not any(set(remainder.split()).issubset(set(artist.split())) for artist in artists):
                    title_match = False
        if artist_filter and normalized(artist_filter.group(1)) not in artists:
            continue
        artist_only = q in artists
        if title_match or artist_only:
            matched.append(track)
    return matched[0] if matched else None


def spotify_action(sp, action, query=None, cancelled=lambda: False, sleep=time.sleep):
    tool = 'spotify_control'
    if action not in {'play', 'pause', 'resume', 'next', 'previous', 'status'}:
        return result(tool, 'That Spotify action is not supported.', status='failed')
    def describe(state):
        item = (state or {}).get('item') or {}
        artist = ', '.join(a.get('name', '') for a in item.get('artists', []))
        return f"{item.get('name', 'an unknown track')} by {artist}" if artist else item.get('name', 'an unknown track')
    try:
        if action == 'status':
            state = sp.current_playback()
            if not state:
                return result(tool, 'Spotify has no active playback.', True, True, 'completed')
            return result(tool, ('Playing ' if state.get('is_playing') else 'Paused on ') + describe(state) + '.',
                          True, True, 'completed', actual=state.get('item'))
        devices = [d for d in sp.devices().get('devices', []) if d.get('id') and not d.get('is_restricted')]
        active = [d for d in devices if d.get('is_active')]
        if len(active) == 1:
            device = active[0]
        elif len(devices) == 1:
            device = devices[0]
        else:
            return result(tool, 'Which Spotify device should I use? ' + ', '.join(d.get('name', 'Unnamed') for d in devices)
                          if devices else 'Open Spotify so I can find a playback device.', status='needs_clarification')
        device_id = device['id']
        selected = None
        previous = None
        if action in {'next', 'previous'}:
            previous = sp.current_playback()
        if action == 'play' and query:
            tracks = sp.search(q=query, type='track', limit=10).get('tracks', {}).get('items', [])
            selected = select_track(query, tracks)
            if selected is None:
                return result(tool, f'I could not find a matching track for "{query}". Which song and artist did you mean?',
                              status='needs_clarification')
        if cancelled():
            return result(tool, 'Stopped before changing playback.', status='cancelled')
        # Exactly one write. Reads below can poll; they never replay this command.
        if action == 'play' and selected:
            sp.start_playback(device_id=device_id, uris=[selected['uri']])
        elif action in {'play', 'resume'}:
            sp.start_playback(device_id=device_id)
        elif action == 'pause':
            sp.pause_playback(device_id=device_id)
        elif action == 'next':
            sp.next_track(device_id=device_id)
        else:
            sp.previous_track(device_id=device_id)
        state = None
        for attempt in range(4):
            if cancelled():
                return result(tool, 'Stopped checking Spotify. The playback request may have completed.', status='uncertain')
            state = sp.current_playback()
            if state and (state.get('device') or {}).get('id') == device_id:
                item = state.get('item') or {}
                actual_uris = {item.get('uri'), (item.get('linked_from') or {}).get('uri')}
                target_matches = selected is None or selected['uri'] in actual_uris
                changed = action not in {'next', 'previous'} or (previous and (previous.get('item') or {}).get('uri') != item.get('uri'))
                if action == 'pause' and not state.get('is_playing'):
                    return result(tool, 'Spotify is paused.', True, True, 'completed')
                if action != 'pause' and state.get('is_playing') and item and target_matches and changed:
                    return result(tool, 'Playing ' + describe(state) + '.', True, True, 'completed', actual=item)
            if attempt < 3:
                sleep(0.3)
        if selected and state and state.get('item') and selected['uri'] not in {
                state['item'].get('uri'), (state['item'].get('linked_from') or {}).get('uri')}:
            return result(tool, f'Spotify is on {describe(state)}, not {selected["name"]}. I have not retried the change.',
                          status='mismatch', actual=state.get('item'), expected=selected)
        return result(tool, 'I sent the playback request, but Spotify has not confirmed the requested state.', status='uncertain')
    except Exception:
        return result(tool, 'Spotify could not complete or confirm that request. I have not retried it.', status='uncertain')

# App closing uses normal WM_CLOSE only. No process termination or blind retries.
class WindowsCloseBackend:
    def __init__(self, psutil_module):
        if os.name != 'nt':
            raise RuntimeError('Windows window inspection is unavailable.')
        from ctypes import wintypes
        self.psutil = psutil_module
        self.w = wintypes
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.user.EnumWindows.argtypes = [self.callback, wintypes.LPARAM]
        self.user.EnumWindows.restype = wintypes.BOOL
        self.user.IsWindow.argtypes = [wintypes.HWND]
        self.user.IsWindow.restype = wintypes.BOOL
        self.user.IsWindowVisible.argtypes = [wintypes.HWND]
        self.user.IsWindowVisible.restype = wintypes.BOOL
        self.user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user.PostMessageW.restype = wintypes.BOOL

    def identity(self, handle):
        if not self.user.IsWindow(handle):
            return None
        pid = self.w.DWORD()
        if not self.user.GetWindowThreadProcessId(handle, ctypes.byref(pid)):
            raise RuntimeError('Could not inspect window owner.')
        try:
            process = self.psutil.Process(pid.value)
            return (pid.value, process.create_time(), process.name().lower())
        except self.psutil.NoSuchProcess:
            return None

    def visible(self, handle):
        return bool(self.user.IsWindowVisible(handle))

    def snapshot(self, executable):
        windows, errors = {}, []
        targets = set()
        for process in self.psutil.process_iter(['pid', 'name']):
            if str(process.info.get('name') or '').lower() == executable.lower():
                targets.add(process.info['pid'])
        @self.callback
        def visit(handle, param):
            try:
                if self.user.IsWindowVisible(handle):
                    pid = self.w.DWORD()
                    self.user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
                    if pid.value in targets:
                        identity = self.identity(handle)
                        if identity is not None:
                            windows[int(handle)] = identity
            except self.psutil.NoSuchProcess:
                pass
            except Exception:
                errors.append(True)
            return True
        if not self.user.EnumWindows(visit, 0) or errors:
            raise RuntimeError('Window inspection was incomplete; no close request sent.')
        return windows

    def request_close(self, handle):
        if not self.user.PostMessageW(handle, 0x0010, 0, 0):  # WM_CLOSE
            raise RuntimeError('Windows did not accept the close request.')


def prepare_app_close(app_name, process_names, backend):
    executable = process_names.get(str(app_name).strip().lower())
    if not executable:
        return result('close_app', 'That application is not approved for closing.', status='blocked')
    try:
        windows = backend.snapshot(executable)
        if not windows:
            return result('close_app', 'No visible windows were found for that application. Nothing was closed.', status='blocked')
        return result('close_app',
            f'Ready to request a normal close of {len(windows)} {app_name} window(s). '
            'Any unsaved-work prompt will be left for you; I will not force quit. Say yes to confirm or no to cancel.',
            ok=True, status='pending_confirmation',
            close_proposal={'executable': executable, 'windows': windows, 'app_name': str(app_name)})
    except Exception:
        return result('close_app', 'I could not safely inspect the application windows. Nothing was closed.', status='blocked')


def complete_app_close(proposal, backend, cancelled=lambda: False, sleep=time.sleep):
    sent = 0
    try:
        if cancelled():
            return result('close_app', 'Close request cancelled. Nothing was sent.', status='cancelled')
        windows = proposal['windows']
        if not windows or backend.snapshot(proposal['executable']) != windows:
            return result('close_app', 'The application windows changed. Please request closing again.', status='blocked')
        for handle, identity in windows.items():
            if cancelled():
                return result('close_app', f'Cancelled after {sent} close request(s). Earlier requests cannot be undone.', status='cancelled')
            if backend.identity(handle) != identity:
                return result('close_app', f'A window changed; remaining requests stopped. {sent} request(s) were already sent.', status='uncertain')
            backend.request_close(handle)
            sent += 1
        # Only inspect after dispatch. Never repeat the close message or press Save/Discard.
        for attempt in range(11):
            if cancelled():
                return result('close_app', 'Stopped checking. Close requests already sent cannot be undone.', status='cancelled')
            states = []
            for handle, identity in windows.items():
                if backend.identity(handle) != identity:
                    states.append('closed')
                else:
                    visibility = backend.visible(handle)
                    if visibility not in (True, False):
                        raise RuntimeError('Window visibility could not be inspected.')
                    states.append('visible' if visibility else 'hidden')
            if 'visible' not in states:
                message = (f'The approved {proposal["app_name"]} windows closed. Background processes may remain.'
                           if all(state == 'closed' for state in states)
                           else f'The approved {proposal["app_name"]} windows are no longer visible. The app may still be running in the background.')
                return result('close_app', message, ok=True, verified=True, status='completed',
                              window_outcome='closed' if all(state == 'closed' for state in states) else 'hidden')
            if attempt < 10:
                sleep(0.1)
        return result('close_app', 'The close request was sent, but a window remains open. It may need your attention or a save decision. I did not force quit.',
                      ok=True, status='accepted_unverified')
    except Exception:
        return result('close_app', f'I could not verify closing. {sent} close request(s) were sent; I did not retry or force quit.', status='uncertain')

def app_status(app_name, process_names, psutil, window_probe=visible_window):
    """Fresh read-only check. Never launches an app or accesses playback/accounts."""
    name = str(app_name).strip().lower()
    executable = process_names.get(name)
    if not executable:
        return result('get_app_status', 'That application is not in your configured application list.', status='blocked')
    try:
        pids = running_pids(psutil, executable)
        if not pids:
            return result('get_app_status', f'{name.title()} is not running now.', True, True, 'completed', app_name=name, state='not_running')
        visible = window_probe(pids)
        if visible is True:
            return result('get_app_status', f'{name.title()} has a visible window right now.', True, True, 'completed', app_name=name, state='visible')
        if visible is False:
            return result('get_app_status', f'{name.title()} is running in the background; no visible window was found.', True, True, 'completed', app_name=name, state='background')
        return result('get_app_status', f'{name.title()} is running, but I could not inspect its window.', status='uncertain')
    except Exception:
        return result('get_app_status', f'I could not check {name} right now.', status='uncertain')
