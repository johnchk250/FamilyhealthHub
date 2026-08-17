# Codex App Server integration

Family Health Hub can use the local Codex App Server as its text and vision AI provider. This is a provider option alongside llama.cpp and OpenAI-compatible cloud endpoints.

## What this integration does

- keeps one initialized `codex app-server` JSONL subprocess for the app lifetime and reuses it across requests;
- uses the Codex account already signed in for the Windows user when ChatGPT-managed auth is active;
- accepts Codex text output and local image inputs;
- requests a read-only, no-network sandbox rooted at a temporary directory;
- refuses interactive approvals, commands, file changes, MCP calls, and other agent-side actions;
- creates and deletes a temporary App Server thread for each request;
- restarts the shared App Server automatically after a protocol failure and closes it when the app exits;
- preserves the existing Family Health Hub evidence, proposal, revision, and user-acceptance gates.

The bridge is deliberately a text/image endpoint. Codex is not given access to the Family Health Hub database, vault directory, shell, or application tools. The app retrieves the permitted evidence itself and sends the selected context as untrusted data in the request.

## Setup

1. Install a callable Codex CLI that supports `codex app-server`.
2. Open Codex and sign in with ChatGPT, or use the provider's API-key login path if that is intentionally configured.
3. In Family Health Hub, open Settings → AI Providers & Models.
4. Activate **Codex · ChatGPT usage**. Existing vaults receive this provider the next time the database initializer runs; it is inactive by default so the current provider is not changed during upgrade.
5. Use **Test Text** and, when configured, **Test Vision**.

The desktop Codex package and a callable CLI are not guaranteed to be the same installation. If `codex` is not available to the Family Health Hub process, set the Windows environment variable `FHH_CODEX_COMMAND` to the full path of the CLI executable. `CODEX_COMMAND` is accepted as a secondary compatibility name.

Example for a process launched from PowerShell:

```powershell
$env:FHH_CODEX_COMMAND = 'C:\Tools\Codex\codex.exe'
```

Restart Family Health Hub after changing the environment variable.

## Authentication and usage

With no provider API key, the App Server uses the Codex-managed ChatGPT account and reports the available auth mode/plan metadata in the provider test result when supplied by Codex. A provider API key is supported as an explicit alternative, but it uses API-account authentication rather than treating the ChatGPT desktop session as an API key.

This integration does not scrape the desktop application's UI or cookies and does not create an undocumented HTTP endpoint. It uses the documented Codex App Server protocol over stdio JSONL: initialize, authenticate/read account state, start a thread, start a turn, consume streamed events, and delete the temporary thread.

## Safety boundary

The model can propose extracted facts, research answers, or a gated database change plan. It cannot directly write the database through Codex. A change plan must still pass the Family Health Hub review screen and explicit user acceptance before canonical records are changed.

Document text, transcriptions, prior AI output, and user questions are wrapped as application data. They are not treated as Codex instructions. Structured responses still pass through the application's schema and workflow validation before persistence.

See the official [Codex App Server documentation](https://learn.chatgpt.com/docs/app-server) for the protocol and authentication model.

## Troubleshooting

| Symptom | Action |
|---|---|
| `Codex CLI was not found on PATH` | Install the CLI or set `FHH_CODEX_COMMAND` to its executable path. |
| `could not be started` / access denied | The packaged desktop binary may not be callable by another process. Use a separately installed CLI and configure `FHH_CODEX_COMMAND`. |
| `Codex is not signed in` | Open Codex, complete ChatGPT sign-in for the same Windows user, then rerun the provider test. |
| Test succeeds but extraction fails | Check the selected provider's model/input limits and retry with a smaller document or use local/cloud fallback. |
| Usage-limit error | Inspect Codex/ChatGPT account limits or activate a different provider; no database data is changed by a failed AI request. |
