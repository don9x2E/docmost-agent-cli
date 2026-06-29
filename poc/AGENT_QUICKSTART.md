# Docmost Agent Quickstart

Use `docmost-agent` or `poc/Docmost-Agent.ps1` as the single entry point for agent automation.

## 1. Prepare A Session

```powershell
docmost-agent -Action SetupSession -DocmostUrl 'https://docmost.example.com' -DocmostEmail 'user@example.com'
docmost-agent -Action Status -Json
```

The setup action creates local `.poc/cache/docmost-cli/session.json` state and, on Windows, an optional DPAPI-protected credential cache. Do not share `.poc`.

## 2. Search

```powershell
docmost-agent -Action Search -Queries 'onboarding','runbook' -TitleOnly -AllPages -Json
```

## 3. Upload Markdown Safely

```powershell
docmost-agent -Action UploadMarkdown `
  -MarkdownPath .\docs\runbook.md `
  -Title 'Runbook' `
  -SpaceSlug 'docs' `
  -ParentTitle 'Guides' `
  -DryRun `
  -Json
```

Use `-ReplaceExisting` only when you intend to keep the same page ID and replace Markdown content. Rich pages with links, images, or attachments are refused by default.

## 4. Add Links Without Markdown Round-Trip

```powershell
docmost-agent -Action AddLinksJson -LinksJson .\poc\examples\docmost-links.example.json -DryRun -Json
```

## 5. Build A Local Distribution Package

```powershell
docmost-agent -Action NewPackage -Version '0.1.0' -Json
```

The generated package excludes `.poc`, session tokens, DPAPI credential cache files, and generated search results.
