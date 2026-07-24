# Docmost Agent Tools

PowerShell/Python helper scripts behind `docmost-agent-cli`. They provide session setup, read-only search, guarded Markdown upload, and JSON link updates for Docmost.

## Secrets Policy

- Passwords are not stored in plaintext.
- Windows credential caching uses DPAPI CurrentUser protection.
- `.poc/cache/docmost-cli/session.json` can contain bearer tokens and must not be committed or shared.
- Set `DOCMOST_DISABLE_CREDENTIAL_CACHE=1` to disable credential cache reads and writes.

## Setup

```powershell
./poc/Docmost-Agent.ps1 -Action SetupSession `
  -DocmostUrl 'https://docmost.example.com' `
  -DocmostEmail 'user@example.com'
```

`DOCMOST_URL` and `DOCMOST_EMAIL` environment variables are also supported. If a previous `.poc/config/docmost-cli/config.toml` exists, setup reuses that URL unless an explicit URL is provided.

## Examples

```powershell
./poc/Docmost-Agent.ps1 -Action Status -Json
./poc/Docmost-Agent.ps1 -Action Search -Queries onboarding,runbook -TitleOnly -AllPages -Json
./poc/Docmost-Agent.ps1 -Action UploadMarkdown -MarkdownPath .\docs\runbook.md -Title Runbook -SpaceSlug docs -ParentTitle Guides -DryRun -Json
./poc/Docmost-Agent.ps1 -Action UploadMarkdown -MarkdownPath .\note.md -Title Note -SpaceSlug general -ParentTitle Guides -UploadLocalImages -ImageRoot .\vault -DryRun -Json
./poc/Docmost-Agent.ps1 -Action AddLinksJson -LinksJson ./poc/examples/docmost-links.example.json -DryRun -Json
```

`-UploadLocalImages` uploads local/Obsidian image references and rewrites them to Docmost file URLs. Optional `-ImageRoot` adds search roots (for example an Obsidian vault root).

Read-only search may refresh an expired session once. Import/update/move operations do not automatically retry non-idempotent writes after authorization failure.

## Package

```powershell
./poc/Docmost-Agent.ps1 -Action NewPackage -Version '0.1.0' -Json
```

The package excludes `.poc`, `session.json`, `credentials.dpapi.json`, generated search results, and local runtime caches.
