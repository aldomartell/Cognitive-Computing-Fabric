"""Early startup guard for isolated restores; standard library only."""
from pathlib import Path

def require_live_runtime(filename):
    folder=Path(filename).resolve().parent
    if any((root/'RESTORE_LOCK').exists() for root in (folder,folder.parent)):
        raise SystemExit('Restored JARVIS copy is locked for inspection. No live startup. Review recovery instructions before activation.')


def require_candidate_ready():
    import json, os
    from jarvis_paths import RELEASE_DIR
    marker=RELEASE_DIR/'STATE_ADOPTION_APPROVED.json'
    if os.environ.get('JARVIS_V6_LAUNCH')!='native-candidate' or not marker.is_file():
        raise SystemExit('Use start_v6.py for the guarded candidate trial; saved-data preparation is required first.')
    try:
        state=json.loads(marker.read_text(encoding='utf-8'))
        if state.get('version')!=1 or state.get('status')!='prepared-for-supervised-trial' or not (RELEASE_DIR/'runtime').is_dir():
            raise ValueError('Invalid state receipt')
    except (OSError, ValueError):
        raise SystemExit('Candidate state receipt could not be verified. No live startup.') from None
