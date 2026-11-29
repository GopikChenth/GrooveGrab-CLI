# Security Policy

## Supported versions

Only the latest release of GroveGrab CLI receives security fixes.

## Reporting a vulnerability

Please report vulnerabilities privately, not in a public issue:

1. Go to the repository's **Security** tab on GitHub.
2. Click **Report a vulnerability** and describe the issue, how to reproduce it, and its impact.

You can expect a first response within 7 days. Once a fix is released, the report is published as a
security advisory with credit to you, unless you prefer to stay anonymous.

## How GroveGrab protects your data

- Your Spotify Client Secret is stored in `config.json` with owner-only permissions
  (or supplied through `GROVEGRAB_CLIENT_ID` / `GROVEGRAB_CLIENT_SECRET`, which are never written to disk).
- Spotify access tokens are kept in memory only.
- Only real Spotify links are accepted, and they are passed to spotDL in a way that can't add command options.
- Playlist and album names are sanitized before they become folder names.
