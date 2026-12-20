"""Floating JARVIS + chat. Launch with the same Python used by your assistant."""
import argparse
import json
import os
import sys
import uuid
from pathlib import Path

from jarvis_restore_guard import require_live_runtime
require_live_runtime(__file__)
from jarvis_restore_guard import require_candidate_ready
require_candidate_ready()

from PySide6.QtCore import QObject, QProcess, QSettings, QTemporaryDir, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QSystemTrayIcon, QMessageBox
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

BASE = Path(__file__).resolve().parent
ALLOWED = {'.pdf', '.docx', '.txt', '.md', '.csv', '.png', '.jpg', '.jpeg', '.webp'}
PREFIX = '@@JARVIS_UI@@'


class LocalPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        return url.scheme() == 'file' and Path(url.toLocalFile()).resolve() == BASE / 'jarvis_ui' / 'index.html'


class Surface(QWebEngineView):
    def __init__(self, controller, mode):
        super().__init__()
        self.controller, self.mode = controller, mode
        self.setWindowTitle('JARVIS companion' if mode == 'floating' else 'JARVIS chat')
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        if mode == 'floating':
            flags |= Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet('background: transparent;')
        self.setPage(LocalPage(self))
        self.page().setBackgroundColor(QColor(0, 0, 0, 0))
        self.page().renderProcessTerminated.connect(lambda status, code: self.renderer_failed(code))
        self.page().settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        self.page().settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        self.channel = QWebChannel(self.page())
        self.bridge = Bridge(controller, self)
        self.channel.registerObject('jarvis', self.bridge)
        self.page().setWebChannel(self.channel)
        self.setAcceptDrops(mode == 'chat')
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.resize(290, 350) if mode == 'floating' else self.resize(760, 860)
        url = QUrl.fromLocalFile(str(BASE / 'jarvis_ui' / 'index.html'))
        url.setQuery('mode=' + mode)
        self.load(url)

    def renderer_failed(self, code):
        if not self.controller.closing:
            print(f'The desktop renderer stopped (code {code}). Try --software-rendering or update your graphics driver.', flush=True)
            if not getattr(self.controller, 'renderer_error_shown', False):
                self.controller.renderer_error_shown = True
                dialog = QMessageBox(self)
                dialog.setWindowTitle('JARVIS graphics renderer')
                dialog.setText('The graphics renderer could not start. Close JARVIS from its tray icon, then try adding --software-rendering to your launch command. If it still fails, update your graphics driver.')
                dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
                self.controller.renderer_dialog = dialog
                dialog.show()

    def dragEnterEvent(self, event):
        if self.mode == 'chat' and event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if self.mode == 'chat':
            self.controller.add_files([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
            event.acceptProposedAction()

    def closeEvent(self, event):
        if self.controller.closing:
            event.accept()
        else:
            self.hide()
            event.ignore()


class Bridge(QObject):
    dataReceived = Signal(str)

    def __init__(self, controller, surface):
        super().__init__(surface)
        self.controller, self.surface = controller, surface

    @Slot()
    def ready(self):
        self.surface.ui_ready = True
        self.controller.broadcast_snapshot(self)

    @Slot()
    def openChat(self):
        self.controller.chat.show()
        self.controller.chat.raise_()
        self.controller.chat.activateWindow()

    @Slot()
    def closeChat(self):
        self.controller.chat.hide()

    @Slot()
    def moveWindow(self):
        handle = self.surface.windowHandle()
        if handle:
            handle.startSystemMove()

    @Slot(str)
    def selectModel(self, mode):
        if mode in {'auto', 'haiku', 'sonnet', 'opus', 'fable'}:
            self.controller.command({'action': 'select_model', 'model': mode})

    @Slot(str)
    def send(self, raw):
        try:
            payload = json.loads(raw)
            text = str(payload.get('text', '')).strip()[:8000]
            ids = payload.get('attachments', [])
            if not isinstance(ids, list) or len(ids) > 4 or any(i not in self.controller.files for i in ids):
                raise ValueError('Reselect the attachments and try again.')
            if not text and not ids:
                return
            if not self.controller.demo and not self.controller.available:
                raise ValueError('JARVIS is still starting or disconnected.')
            paths = [self.controller.files[i]['path'] for i in ids]
            self.controller.command({'action': 'chat', 'text': text, 'attachments': paths,
                                     'speak': payload.get('speak') is True})
            self.controller.files.clear()
            self.controller.publish({'type': 'attachments', 'files': []})
        except Exception as error:
            self.controller.publish({'type': 'error', 'message': str(error)})

    @Slot()
    def attach(self):
        files, _ = QFileDialog.getOpenFileNames(self.surface, 'Attach to JARVIS', '',
            'Supported files (*.pdf *.docx *.txt *.md *.csv *.png *.jpg *.jpeg *.webp)')
        self.controller.add_files(files)

    @Slot(str)
    def removeAttachment(self, key):
        self.controller.files.pop(key, None)
        self.controller.send_files()

    @Slot()
    def pasteImage(self):
        image = QApplication.clipboard().image()
        if not image.isNull():
            path = Path(self.controller.cache.path()) / ('screenshot-' + uuid.uuid4().hex[:8] + '.png')
            if image.save(str(path), 'PNG'):
                self.controller.add_files([str(path)])

    @Slot()
    def stop(self):
        self.controller.command({'action': 'stop'})

    @Slot(bool)
    def microphone(self, enabled):
        self.controller.command({'action': 'mute', 'enabled': enabled})

    @Slot()
    def wake(self):
        self.controller.command({'action': 'wake'})

    @Slot(str)
    def preferences(self, raw):
        try:
            data = json.loads(raw)
            theme = data.get('theme', 'auto')
            if theme not in {'auto', 'Aurora', 'Nebula'}:
                return
            self.controller.preferences.update(theme=theme,
                motion=max(0.0, min(1.0, float(data.get('motion', .7)))),
                brightness=max(.1, min(1.0, float(data.get('brightness', .6)))),
                size=max(.75, min(1.25, float(data.get('size', 1)))))
            self.controller.settings.setValue('appearance', json.dumps(self.controller.preferences))
            scale = self.controller.preferences['size']
            self.controller.floating.resize(round(290 * scale), round(350 * scale))
            self.controller.publish({'type': 'preferences', **self.controller.preferences})
        except (ValueError, TypeError):
            pass


class Controller(QObject):
    def __init__(self, app, assistant, demo=False):
        super().__init__()
        self.app, self.demo, self.closing = app, demo, False
        self.available = demo
        self.voice_state = 'ready' if demo else 'loading'
        self.cache = QTemporaryDir()
        self.menu = None
        self.files, self.messages = {}, []
        self.latest_state = 'sleeping' if demo else 'starting'
        self.latest_detail, self.amplitude, self.mic_enabled = '', 0, True
        self.settings = QSettings('JARVIS', 'DesktopCompanionTrial' if os.environ.get('JARVIS_TRIAL') == '1' else 'DesktopCompanion')
        self.preferences = {'theme': 'auto', 'motion': .7, 'brightness': .6, 'size': 1}
        try:
            self.preferences.update(json.loads(self.settings.value('appearance', '{}')))
        except (ValueError, TypeError):
            pass
        self.floating, self.chat = Surface(self, 'floating'), Surface(self, 'chat')
        scale = float(self.preferences.get('size', 1))
        self.floating.resize(round(290*scale), round(350*scale))
        screen = app.primaryScreen().availableGeometry()
        self.floating.move(screen.right() - 320, screen.bottom() - 390)
        self.chat.resize(min(760, screen.width()-40), min(860, screen.height()-40))
        self.chat.move(screen.center() - self.chat.rect().center())
        self.floating.show()
        self.tray = QSystemTrayIcon(self)
        pixmap = QPixmap(32, 32)
        pixmap.fill(QColor('#39cfe6'))
        self.tray.setIcon(QIcon(pixmap))
        self.tray.setToolTip('JARVIS')
        menu = QMenu()
        self.menu = menu
        menu.addAction('Show robot', self.show_robot)
        menu.addAction('Open chat', self.chat.show)
        menu.addAction('Close interface (report Core continues)' if os.environ.get('JARVIS_EXTERNAL_MISSIONS')=='1' else 'Quit JARVIS', self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.show_robot() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()
        self.process = QProcess(self)
        self.prefix = PREFIX + uuid.uuid4().hex + '@@'
        self.buffer = ''
        self.diagnostics = '--diagnose' in sys.argv
        self.startup_lines = []
        self.stderr_buffer = ''
        self.heartbeat_received = False
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.readyReadStandardError.connect(self.read_errors)
        self.process.errorOccurred.connect(lambda error: self.publish({'type': 'error', 'message': 'Could not start the assistant process. Check your Python installation and file name.'}))
        self.process.finished.connect(self.process_finished)
        self.demo_generation = 0
        if not demo:
            from PySide6.QtCore import QProcessEnvironment
            env = QProcessEnvironment.systemEnvironment()
            env.insert('JARVIS_DESKTOP', '1')
            if self.diagnostics:
                env.insert('JARVIS_STOP_DIAGNOSTICS', '1')
            env.insert('JARVIS_UI_PREFIX', self.prefix)
            env.insert('PYTHONIOENCODING', 'utf-8')
            env.insert('PYTHONFAULTHANDLER', '1')
            self.process.setProcessEnvironment(env)
            self.process.setWorkingDirectory(str(assistant.parent))
            self.process.start(sys.executable, ['-u', str(assistant)])
        self.health_timer = QTimer(self)
        self.health_timer.timeout.connect(self.check_connection)
        if not demo:
            self.health_timer.start(2000)
        if self.diagnostics:
            print('JARVIS launcher: ' + assistant.name, flush=True)

    def show_robot(self):
        self.floating.show()
        self.floating.raise_()

    def publish(self, data):
        kind = data.get('type')
        if kind == 'voice_status':
            self.voice_state = data.get('state', 'loading')
        elif kind == 'status':
            self.latest_state, self.latest_detail = data.get('state', 'sleeping'), data.get('detail', '')
        elif kind == 'amplitude':
            self.amplitude = data.get('value', 0)
        elif kind == 'microphone':
            self.mic_enabled = data.get('enabled', True)
        elif kind == 'ready':
            self.available = True
            if self.latest_state == 'starting':
                self.latest_state = 'sleeping'
            if self.diagnostics:
                print('Assistant ready signal received.', flush=True)
        elif kind == 'heartbeat':
            self.heartbeat_received = True
            self.available = data.get('ready') is True
            self.latest_state = data.get('state', 'starting') if data.get('microphone') else 'mic_off'
            self.latest_detail = ''
            self.mic_enabled = data.get('microphone', True)
        elif kind == 'message':
            self.messages.append(data)
            self.messages = self.messages[-40:]
        elif kind == 'camera_snapshot':
            self.chat.show()
            self.chat.raise_()
        elif kind == 'error':
            self.chat.show()
        raw = json.dumps(data)
        for surface in (self.floating, self.chat):
            surface.bridge.dataReceived.emit(raw)

    def broadcast_snapshot(self, bridge):
        if self.diagnostics:
            print('Interface channel connected: ' + bridge.surface.mode, flush=True)
        bridge.dataReceived.emit(json.dumps({'type': 'snapshot', 'messages': self.messages,
            'state': self.latest_state, 'detail': self.latest_detail, 'available': self.available,
            'demo': self.demo, 'voice_state': self.voice_state, 'preferences': self.preferences, 'microphone': self.mic_enabled,
            'files': self.file_metadata()}))

    def read_output(self):
        self.buffer += bytes(self.process.readAllStandardOutput()).decode('utf-8', errors='replace')
        while '\n' in self.buffer:
            line, self.buffer = self.buffer.split('\n', 1)
            marker = line.find(self.prefix)
            if marker >= 0:
                try:
                    payload, _ = json.JSONDecoder().raw_decode(line[marker+len(self.prefix):])
                    self.publish(payload)
                except ValueError:
                    if self.diagnostics:
                        print('A desktop event could not be decoded.', flush=True)
            else:
                self.startup_lines.append(line)
                self.startup_lines = self.startup_lines[-20:]
                if self.diagnostics and not line.startswith(PREFIX):
                    print(line, flush=True)
                if not self.available and line.startswith(('Loading local models', 'Warming up', 'Calibrating microphone')):
                    self.publish({'type': 'status', 'state': 'starting', 'detail': line.strip('. ')})
                if line.startswith(PREFIX) and not line.startswith(self.prefix):
                    self.publish({'type': 'error', 'message': 'Desktop files are from different versions. Replace jarvis_desktop.py and start_jarvis_desktop.py together.'})
        self.buffer = self.buffer[-262144:]

    def read_errors(self):
        chunk = bytes(self.process.readAllStandardError()).decode('utf-8', errors='replace')
        self.stderr_buffer = (self.stderr_buffer + chunk)[-6000:]
        if self.diagnostics:
            print(chunk, end='', flush=True)

    def check_connection(self):
        if self.process.state() == QProcess.ProcessState.Running and not self.closing:
            self.command({'action': 'status'})

    def process_finished(self, code, status):
        self.available = False
        self.publish({'type': 'disconnected'})
        if not self.closing:
            self.publish({'type': 'error', 'message': 'JARVIS stopped. Run your assistant in a terminal to inspect its startup error.' if code else 'JARVIS has shut down.'})

    def file_metadata(self):
        return [{'id': key, 'name': entry['name'], 'size': entry['size'], 'image': entry['image']}
                for key, entry in self.files.items()]

    def send_files(self):
        self.publish({'type': 'attachments', 'files': self.file_metadata()})

    def add_files(self, paths):
        try:
            for raw in paths:
                path = Path(raw).resolve(strict=True)
                if any(item['path'] == str(path) for item in self.files.values()):
                    continue
                if not path.is_file() or path.suffix.lower() not in ALLOWED:
                    raise ValueError('Supported: photos, PDF, DOCX, TXT, MD and CSV.')
                size = path.stat().st_size
                if len(self.files) >= 4 or size > 20*1024*1024 or sum(f['size'] for f in self.files.values())+size > 30*1024*1024:
                    raise ValueError('Limit: four files, 20 MB each, 30 MB total.')
                preview = ''
                if path.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp'}:
                    from PySide6.QtCore import QByteArray, QBuffer, QIODevice
                    from PySide6.QtGui import QImageReader
                    reader = QImageReader(str(path))
                    dims = reader.size()
                    if not dims.isValid():
                        raise ValueError('The image could not be decoded.')
                    if dims.width()*dims.height() > 40_000_000:
                        raise ValueError('Image is too large to preview.')
                    reader.setScaledSize(dims.scaled(96, 64, Qt.AspectRatioMode.KeepAspectRatio))
                    image = reader.read()
                    if not image.isNull():
                        data, buffer = QByteArray(), QBuffer()
                        buffer.setBuffer(data)
                        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                        image.save(buffer, 'PNG')
                        preview = 'data:image/png;base64,' + bytes(data.toBase64()).decode('ascii')
                self.files[uuid.uuid4().hex] = {'path': str(path), 'name': path.name, 'size': size, 'image': preview}
            self.send_files()
        except Exception as error:
            self.send_files()
            self.publish({'type': 'error', 'message': str(error)})

    def command(self, data):
        if self.demo:
            self.demo_command(data)
        elif self.process.state() == QProcess.ProcessState.Running:
            self.process.write((json.dumps(data)+'\n').encode('utf-8'))
        else:
            self.publish({'type': 'error', 'message': 'The assistant is not connected.'})

    def demo_command(self, data):
        self.demo_generation += 1
        generation = self.demo_generation
        def later(ms, payload):
            QTimer.singleShot(ms, lambda: self.publish(payload) if generation == self.demo_generation else None)
        action = data['action']
        if action == 'mute':
            self.publish({'type': 'microphone', 'enabled': data['enabled']})
            self.publish({'type': 'status', 'state': 'sleeping' if data['enabled'] else 'mic_off'})
        elif action == 'stop':
            self.publish({'type': 'amplitude', 'value': 0})
            self.publish({'type': 'status', 'state': 'sleeping'})
        elif action in {'chat', 'wake'}:
            if action == 'chat':
                self.publish({'type': 'message', 'role': 'user', 'text': data['text'] or 'Summarize these attachments'})
            self.publish({'type': 'status', 'state': 'listening' if action == 'wake' else 'thinking'})
            later(1200, {'type': 'status', 'state': 'thinking'})
            later(2600, {'type': 'message', 'role': 'assistant', 'text': 'This is the interface demo, sir. Live mode uses your existing JARVIS and tools.'})
            later(2700, {'type': 'status', 'state': 'speaking'})
            later(2750, {'type': 'amplitude', 'value': .5})
            later(4700, {'type': 'amplitude', 'value': 0})
            later(4800, {'type': 'status', 'state': 'sleeping'})

    def quit(self):
        if self.closing:
            return
        self.closing = True
        if os.environ.get('JARVIS_EXTERNAL_MISSIONS')=='1':
            print('Closing interface/voice. Independent report Core remains running; use mission_core.py stop.',flush=True)
        if self.process.state() == QProcess.ProcessState.Running:
            self.command({'action': 'shutdown'})
            QTimer.singleShot(3000, self.force_quit)
        else:
            self.force_quit()

    def force_quit(self):
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)
        self.tray.hide()
        self.app.quit()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--assistant', help='Your current assistant Python file')
    parser.add_argument('--demo', action='store_true', help='UI only, no key or microphone needed')
    parser.add_argument('--diagnose', action='store_true', help='Show assistant startup progress and connection diagnostics in the terminal')
    parser.add_argument('--software-rendering', action='store_true', help='Use a CPU renderer if your graphics driver cannot render the robot')
    parser.add_argument('--smoke-test', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.software_rendering:
        existing = os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS', '')
        os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = existing + ' --use-angle=swiftshader --enable-unsafe-swiftshader'
    assistant = Path(args.assistant).resolve() if args.assistant else next(
        (BASE / name for name in ('jarvis v6.0.py',) if (BASE / name).is_file()), BASE / 'jarvis.py')
    if not args.demo and not assistant.is_file():
        parser.error('Assistant file not found. Use --assistant "your file.py".')
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    controller = Controller(app, assistant, args.demo)
    if args.smoke_test:
        controller.chat.show()
        def check():
            if getattr(controller.chat, 'ui_ready', False):
                controller.chat.grab().save(args.smoke_test)
                print('Desktop smoke test passed.', flush=True)
            else:
                print('Desktop smoke test failed: the WebChannel did not initialize.', flush=True)
            controller.quit()
        QTimer.singleShot(5000, check)
    app.aboutToQuit.connect(lambda: controller.process.kill() if controller.process.state() != QProcess.ProcessState.NotRunning else None)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
