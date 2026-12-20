# Verification — December 19, 2026

## Sanitized public export

- Credential-free demo: passed using actual memory/report components with temporary synthetic state.
- Offline regression suite: **257 tests, 16 suites, zero failures/errors/skips**.
- Exported Python source: parsed successfully.
- Application source manifest: regenerated for sanitized source.
- Public-file inventory, provider-secret patterns, private-key markers, personal-profile markers and sensitive generated-file types: checked by the included verification helper.

Tests ran on the owner's existing Windows/Python 3.14 development interpreter from an isolated source copy. No real AI, microphone, camera, account delivery, application-control or credential-store action was used. The public folder contains no raw test logs or databases.

## Interpretation

Passing tests establish specific component contracts using scripted model outputs and synthetic data. They do not establish a clean installation, complete live acceptance, dependency safety, general natural-language reliability or freedom from vulnerabilities. The example dependency versions are an environment inventory, not a resolved lockfile.

## Reproduce

```powershell
py demo.py
py run_tests.py
py scripts/verify_public_export.py
```

Install `requirements-test.txt` first if the test dependencies are absent. The public verifier checks this export against `PUBLIC_EXPORT_MANIFEST.json`; intentional source updates require review and a new manifest. Generated synthetic test output is excluded from its inventory.

The v6 export excludes credentials, account settings, voice models, personal captures, runtime databases and backups. The repository inventory also covers the existing development log and archived v1 source. The verifier checks the working files only. It does not scan commit history or author metadata.
