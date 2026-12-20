# Engineering boundaries

JARVIS v6 preserves the native model/tool conversation rather than substituting a rigid command interpreter. The desktop currently owns substantial orchestration; small service modules provide memory, report missions, exports, delivery, permissions and camera analysis.

- `jarvis_brain.py`: model selection, provider adapters and estimated usage.
- `jarvis_tools.py`: schemas, scoped dispatch, approvals and adapter registration. It still contains layered legacy dispatch code; simplifying it is future refactoring work.
- `jarvis_memory*.py`: approved facts with explicit correction/deletion/export.
- `jarvis_mission*.py`: bounded read-only report checkpoints and worker coordination.
- `jarvis_analysis*.py`, `jarvis_delivery.py`: approved paid analysis, exported artifacts and delivery receipts.
- `jarvis_camera*.py`: isolated snapshot capture, ephemeral image ownership and explicit AI-upload approval.
- `jarvis_telegram.py`, `jarvis_remote_camera.py`: owner pairing and remote request/delivery boundaries.
- `sentinel_capture.py`, `sentinel_history.py`: passive local evidence and optional bounded history. No general Nmap/Sysmon deployment is included.
- `jarvis_edith.py`: visual/electronics policy and explicit camera intent. A picture is not an electrical measurement.
- `jarvis_audio.py`: shared microphone/playback coordination and speech interruption.

Persistent SQLite state is local and is not automatically encrypted by these modules. Credential storage and Microsoft token protection use separate integration mechanisms. A source hash check detects deviations from the supplied manifest; it is not a signature or proof of trust in the source.

## Evidence and testing

Offline tests use actual storage and dispatch components with synthetic files, scripted model responses and mocked services. They cover specific failure/recovery and consent paths. They do not certify the model's natural-language judgment, live account integrations, all device drivers, clean installs or hardware safety.

## Public snapshot changes

Only the export changes personal paths and configuration defaults. The installed project remains untouched. Source-integrity hashes in the public manifest correspond to this sanitized snapshot. Historical baseline fixtures exist solely for source-regression comparisons and are not alternate launch targets.
