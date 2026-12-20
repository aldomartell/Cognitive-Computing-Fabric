"""Candidate paths: private data is separate; existing account configuration stays in place."""
from pathlib import Path
APP_DIR=Path(__file__).resolve().parent
RELEASE_DIR=APP_DIR.parent
DATA_DIR=RELEASE_DIR/'runtime'
SETTINGS_DIR=DATA_DIR/'config'
CAMERA_DEPS=RELEASE_DIR/'camera-deps'
