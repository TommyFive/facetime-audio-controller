# v3.2.3 — permissions and AX reliability

- Require read-only microphone authorization in the caller process tree before dialing.
- Report Full Keyboard Access and independent UI/audio diagnostics through MCP and doctor.
- Prefer AX on an accessible unlocked desktop; use configured NanoKVM on an inaccessible AX path, with no second URL on explicit no-click fallback.
- Verify native idle in recovery and hangup; preserve asynchronous permission failure codes.
- Document the macOS notification AX regression and workaround.

See [AX regression and microphone authorization](facetime-ax-microphone-recovery.md). Existing local credentials, TCC grants and settings are not automatically modified by installing this release.
