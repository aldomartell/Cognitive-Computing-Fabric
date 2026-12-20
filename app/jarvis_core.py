"""Small, interface-independent request lifecycle. Standard library only.

This tracks serialized foreground work; it does not execute tools, store prompts,
start threads, persist missions or authorize concurrent legacy tool access.
"""
from collections import deque
from dataclasses import dataclass, field
import threading
import time
import uuid


@dataclass(frozen=True)
class RequestContext:
    request_id: str
    origin: str
    started: float
    cancellation: threading.Event = field(default_factory=threading.Event, repr=False, compare=False)

    @property
    def cancelled(self):
        return self.cancellation.is_set()


class RequestManager:
    def __init__(self, history_limit=64, clock=time.monotonic):
        if isinstance(history_limit, bool) or not isinstance(history_limit, int) or history_limit < 1:
            raise ValueError('History limit must be a positive integer.')
        self._lock = threading.RLock()
        self._active = None
        self._history = deque(maxlen=history_limit)
        self._clock = clock

    def start(self, origin):
        if origin not in {'local', 'telegram'}:
            raise ValueError('Unknown request origin.')
        with self._lock:
            if self._active is not None:
                raise RuntimeError('A foreground request is already active.')
            context = RequestContext(uuid.uuid4().hex, origin, self._clock())
            self._active = context
            return context

    def cancel(self, origin, request_id=None):
        with self._lock:
            context = self._active
            if context is None or context.origin != origin:
                return False
            if request_id is not None and request_id != context.request_id:
                return False
            context.cancellation.set()
            return True

    def cancel_active(self):
        with self._lock:
            if self._active is None:
                return False
            self._active.cancellation.set()
            return True

    def _snapshot(self, context, state):
        return {'request_id': context.request_id, 'origin': context.origin, 'state': state,
                'elapsed_seconds': max(0.0, self._clock() - context.started),
                'stop_requested': context.cancelled}

    def finish(self, request_id, *, cancelled=False, failed=False):
        with self._lock:
            context = self._active
            if context is None or context.request_id != request_id:
                return None
            if cancelled:
                context.cancellation.set()
            state = 'cancelled' if context.cancelled else 'failed' if failed else 'finished'
            summary = self._snapshot(context, state)
            self._history.append(summary)
            self._active = None
            return dict(summary)

    def active(self):
        with self._lock:
            if self._active is None:
                return None
            return self._snapshot(self._active, 'cancel_requested' if self._active.cancelled else 'running')

    def recent(self):
        with self._lock:
            return [dict(item) for item in self._history]


@dataclass
class ConversationState:
    history: list = field(default_factory=list)
    evidence: list = field(default_factory=list)


class ConversationStore:
    """Own channel state; context binding is separate from UI and transport.

    Callers must still serialize legacy tool/history consumers. This class does
    not make mutable conversation lists safe for simultaneous writes.
    """
    def __init__(self):
        from contextvars import ContextVar
        self._lock = threading.RLock()
        self._states = {'local': ConversationState(), 'telegram': ConversationState()}
        self._binding = ContextVar('jarvis_conversation_binding', default=('local', None))

    def state(self, origin):
        with self._lock:
            if origin not in self._states:
                raise ValueError('Unknown conversation origin.')
            return self._states[origin]

    def origin(self):
        return self._binding.get()[0]

    def reply_target(self):
        return self._binding.get()[1]

    def replace(self, origin, history, evidence):
        if not isinstance(history, list) or not isinstance(evidence, list):
            raise ValueError('Conversation history and evidence must be lists.')
        with self._lock:
            current = self.state(origin)
            for other_origin, other in self._states.items():
                if other_origin != origin and (history is other.history or history is other.evidence
                                              or evidence is other.history or evidence is other.evidence):
                    raise ValueError('Conversation lists must not be shared between origins.')
            current.history, current.evidence = history, evidence
            return current

    def reset(self, origin):
        with self._lock:
            current = self.state(origin)
            current.history.clear()
            current.evidence.clear()

    def activate(self, origin, reply_target=None):
        from contextlib import contextmanager
        @contextmanager
        def bound():
            state = self.state(origin)
            token = self._binding.set((origin, reply_target))
            try:
                yield state
            finally:
                self._binding.reset(token)
        return bound()


@dataclass(frozen=True)
class ToolTurnContext:
    request_id: str
    origin: str
    turn: int
    user_text: str = field(repr=False)
    has_untrusted_content: bool = False


class ToolRuntimeState:
    """Explicit state for the serialized legacy tool adapter, not a scheduler.

    Each channel has its own current request. One shared approval slot preserves
    the existing cross-channel approval exclusion rule. No state is persisted.
    """
    def __init__(self):
        self.lock = threading.RLock()
        self.origin = 'local'
        self._turns = {origin: ToolTurnContext('', origin, 0, '') for origin in ('local', 'telegram')}
        self.pending = None
        self.file_pending = None
        self.recent_app_checks = {}
        self._last_replies = {'local': '', 'telegram': ''}

    @property
    def current(self):
        if self.origin not in self._turns:
            raise ValueError('Unknown tool conversation origin.')
        return self._turns[self.origin]

    @property
    def turn(self):
        return self.current.turn

    @property
    def user_text(self):
        return self.current.user_text

    @property
    def has_untrusted_content(self):
        return self.current.has_untrusted_content

    @has_untrusted_content.setter
    def has_untrusted_content(self, value):
        from dataclasses import replace
        with self.lock:
            self._turns[self.origin] = replace(self.current, has_untrusted_content=bool(value))

    def begin_turn(self, text, request_id=None):
        if not isinstance(text, str):
            raise ValueError('A tool request must be text.')
        if request_id is not None and (not isinstance(request_id, str) or not request_id):
            raise ValueError('Request identity must be a nonempty string.')
        with self.lock:
            context = ToolTurnContext(request_id or uuid.uuid4().hex, self.origin, self.turn + 1, text)
            self._turns[self.origin] = context
            return context

    def summary(self):
        with self.lock:
            context = self.current
            return {'origin': context.origin, 'request_id': context.request_id, 'turn': context.turn,
                    'has_untrusted_content': context.has_untrusted_content,
                    'pending_tool': self.pending.get('name') if self.pending else None,
                    'pending_origin': self.pending.get('origin', 'local') if self.pending else None}

    @property
    def last_reply(self):
        with self.lock:
            return self._last_replies[self.current.origin]

    @last_reply.setter
    def last_reply(self, value):
        if not isinstance(value, str):
            raise ValueError('Last reply must be text.')
        with self.lock:
            self._last_replies[self.current.origin] = value
