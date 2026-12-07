# Antigravity CLI integration

Family Health Hub can use the local Antigravity CLI (`agy`) as its text and vision AI provider alongside Codex App Server, llama.cpp, and OpenAI-compatible cloud endpoints.

## What this integration does

- keeps one initialized `agy acp --sandbox --disable-telemetry --include-default-customizations=false` JSON-RPC subprocess for the app lifetime and reuses it across requests;
- uses the Antigravity CLI session already signed in for the current user;
- accepts text output and inline base64 image inputs natively over ACP (`promptCapabilities.image`);
- isolates each session in an empty temporary directory with restrictive tool-deny rules;
- rejects `session/request_permission` and `tool_call` events so the model cannot execute commands, browse, or read/write vault files;
- closes the temporary ACP session after every request and closes the server when the app exits;
- preserves the existing Family Health Hub evidence, proposal, revision, and user-acceptance gates.

## Setup

1. Install the Antigravity CLI (`agy`) so `agy` is callable and supports `agy acp`.
2. Run `agy` once in a terminal to complete sign-in.
3. In Family Health Hub, open **Settings → AI Providers & Models**.
4. Activate **Antigravity CLI** (or add a new provider using the **Antigravity CLI** template). Existing vaults receive this provider automatically on the next database initialization, inactive by default.
5. Use **Test Text** and **Test Vision** to verify connectivity.

If `agy` is not on `PATH` (or installed outside `%LOCALAPPDATA%\agy\bin\agy.exe`), set `FHH_ANTIGRAVITY_COMMAND` (`AGY_COMMAND` is also accepted) to the full path of `agy.exe` and restart Family Health Hub.

## Model & thinking effort selection

- `antigravity-default` uses the current default model advertised by `agy acp`.
- You can also choose any model variant exposed by `/api/ai/antigravity/models` (such as `gemini-4-hydrogen-low`, `gemini-4-hydrogen-medium`, `gemini-4-hydrogen-high`, or `gemini-4-hydrogen-xhigh`).
- Selecting a **Reasoning level** (`low`, `medium`, `high`, `xhigh`) updates ACP's `thought_level` config option for that session.
