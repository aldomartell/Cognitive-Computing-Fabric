"""Shared test paths and fake dependencies; never import the live startup script."""
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock
import sys

PROJECT = Path(__file__).absolute().parent.parent
APP_DIR = PROJECT / 'app'
TEST_TEMP = PROJECT / '.test-tmp'
TEST_TEMP.mkdir(exist_ok=True)
sys.path.insert(0, str(APP_DIR))

def main_dependencies():
    import jarvis_decisions as decisions
    return dict(desktop=SimpleNamespace(cancel_turn=threading.Event(), message=Mock(), emit=Mock()),
                conversational_only=decisions.conversational_only,
                use_previous_evidence=decisions.use_previous_evidence,
                SPEAKING_POLICY=decisions.SPEAKING_POLICY,
                claims_completed_action=decisions.claims_completed_action)
