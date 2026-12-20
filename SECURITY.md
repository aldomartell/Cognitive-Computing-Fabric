# Security and disclosure

This is an experimental personal assistant with optional access to accounts and desktop actions. Review and configure integrations locally. The absence of credentials in this export is not a guarantee that the application is vulnerability-free.

## Public data policy

Do not commit API keys, bot tokens, pairing codes, OAuth caches, account settings, device identifiers, conversations, SQLite databases (including journal/WAL files), captures, photos, downloaded models, logs or backups. `.gitignore` is a convenience, not a secret scanner or a substitute for reviewing staged files. Never copy the private installed project wholesale into this repository.

The code retrieves credentials locally at runtime; credential service names are identifiers, not secret values. Tests use synthetic inputs and mocked providers. Runtime integrations are disabled by lack of local account configuration in this export.

## Scope of this review

The export was assembled from an explicit source-file allowlist. Personal machine paths and the owner's home-location label were sanitized. Provider-token signatures, private-key markers, personal-path patterns and sensitive generated file types were checked. No provider calls, scans of other systems, or tests of real credentials were performed.

A pattern scan cannot prove there are no secrets, exploitable bugs or dependency vulnerabilities. Dependency vulnerability analysis, a clean installation rehearsal, and live integration acceptance remain separate work.

## Reporting

Use a private contact method supplied by the maintainer, or GitHub private vulnerability reporting if enabled. Do not post working credentials, sensitive logs or exploit details in public issues. For an ordinary bug, include a sanitized reproduction, Python/OS version and expected versus actual behavior.
