# docmost-agent-cli

Agent-safe helper CLI for Docmost. It wraps the existing PowerShell/Python automation surface with a small npm binary, keeps session state local, and avoids exposing passwords or bearer tokens to AI agents.

## Install

```powershell
npm install -g docmost-agent-cli
docmost-agent -Action Status -Json
```

Windows first-login helper:

```cmd
Docmost-First-Login.cmd
```

Or run setup directly:

```powershell
docmost-agent -Action SetupSession -DocmostUrl https://docmost.example.com -DocmostEmail user@example.com
```

`DOCMOST_URL` and `DOCMOST_EMAIL` can be provided as environment variables. Runtime state stays under `.poc/` in the selected repository/root path and is ignored by default.

## Usage

```powershell
docmost-agent -Action Status -Json
docmost-agent -Action Search -Queries onboarding,runbook -TitleOnly -AllPages -Json
docmost-agent -Action UploadMarkdown -MarkdownPath .\docs\runbook.md -Title Runbook -SpaceSlug docs -ParentTitle Guides -DryRun -Json
docmost-agent -Action UploadMarkdown -MarkdownPath .\notes\design.md -Title Design -SpaceSlug general -ParentTitle AI -UploadLocalImages -ImageRoot 'C:\Users\me\Documents\Obsidian Vault' -DryRun -Json
docmost-agent -Action AddLinksJson -LinksJson .\poc\examples\docmost-links.example.json -DryRun -Json
```

`-UploadLocalImages` uploads local Markdown images (`![](./a.png)`) and Obsidian embeds (`![[a.png]]`) through `/api/files/upload`, then rewrites the page body to Docmost `/api/files/...` URLs. Use `-ImageRoot` when attachments live outside the note folder (typical Obsidian vault root).

Read-only search can refresh an expired session once. Write actions do not automatically retry non-idempotent operations after authorization failure.

## Safety

- Passwords are not stored in plaintext.
- Windows uses DPAPI CurrentUser protection for the optional credential cache.
- `.poc/cache/docmost-cli/session.json` and `credentials.dpapi.json` are local-only and must not be shared.
- JSON output is designed for agents to consume without seeing tokens.

## Development

```powershell
npm test
npm pack --dry-run
```
