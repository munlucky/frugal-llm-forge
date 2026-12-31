# neutrino2-agent-kit

English · [한국어](README.ko.md)

Powered by Neutrino, Fermion Research

Use Neutrino-2 for file analysis, Git reviews, patch drafts and questions from an MCP client. The stdio worker can run alongside your existing assistant. An optional isolated Codex launcher uses Neutrino-2 as its primary model.

## Install from a checkout

Use Python 3.11 or newer, [uv](https://docs.astral.sh/uv/) and Git. From the repository root, run

```sh
uv tool install .
uv tool update-shell
```

Open a fresh terminal so your client can find the executables. For a GUI client with its own PATH, replace the command in the printed configuration with the full path to `neutrino2-mcp` in `uv tool dir --bin`.

```sh
neutrino2-kit --help
neutrino2-kit setup claude
neutrino2-kit status
neutrino2-kit doctor
```

Status probes local health without starting a server. Doctor checks for Git and Fermion and exits nonzero if either is missing. Printing configuration and running the tests require no weights.

### Choose a backend

The Python worker, proxy and configuration tools target macOS, Linux and Windows. The [recorded M4 Pro results](docs/m4-pro-24gb-benchmark-notes.md) cover macOS and Metal 4 only. Check runtime and hardware support separately. On a supported Mac, review the [runtime terms](#licensing) before installing Fermion and downloading the model.

```sh
uv tool install fermion-research
fermion pull neutrino-2
neutrino2-kit serve start
neutrino2-kit serve status
neutrino2-kit serve stop
```

The local worker wakes Fermion on demand at `http://127.0.0.1:8000/v1`. Set `FERMION_BIN` to override executable discovery. Serving uses `--ctx 131k --kv auto --effort low --temperature 0 --max-new-ceiling 16384`. The watchdog only stops its own child. Idle shutdown is off unless you set `NEUTRINO2_IDLE_STOP_SEC` to a positive duration. Stop a separately managed server through its own manager.

Servers started by the kit run Fermion through `pinned_serve.py`. It keeps one more prompt snapshot, just before the last user message, so a new question about the same files, or a new `codex exec` in the same directory, does not read them again. `/health` then reports `"prompt_pins": true`. The launcher needs a `fermion` script with a plain Python interpreter line and falls back to unmodified Fermion otherwise. Prompts, including file contents, may be written to Fermion's own cache under `~/.fermion/studio/prefix_cache`, as before. The four newest large snapshots stay there in `kit_pins_*` across restarts, at about 8 KB per token. Delete that directory to remove them, or set `COLLIDER_NO_PREFIX_CACHE=1` for the server to turn this off.

On any client machine you can set `NEUTRINO2_BASE_URL` in the worker environment to a trusted, already running compatible endpoint. Use `NEUTRINO2_HEALTH_URL` for a custom health route and `NEUTRINO2_API_KEY` for credentials. A different host requires independent startup. The worker sends selected text and diffs to that endpoint. Check for secrets before sharing and set `workspace_root` for file tools. Filename checks cannot detect secrets inside files or Git diffs.

## Connect a client

`neutrino2-kit setup CLIENT` prints the same snippet as `--print`. Merge it into your client and restart the client. Only the first four targets accept `--write`. A changed existing file gets a timestamped sibling backup. Repeating an unchanged write creates no new backup.

| Target | Default file or example |
| --- | --- |
| [claude](examples/claude.json) | `~/.claude.json` |
| [codex](examples/codex.toml) | `~/.codex/config.toml` |
| [antigravity](examples/antigravity.json) | `~/.gemini/antigravity/mcp_config.json` |
| codex-isolated | `~/.fermion/codex-home/config.toml` for the local provider |
| [cursor](examples/cursor.json), [windsurf](examples/windsurf.json), [generic](examples/generic.json) | Copy the `mcpServers` entry |
| [opencode](examples/opencode.json) | Copy the local `mcp` entry |

```sh
neutrino2-kit setup codex --print
neutrino2-kit setup codex --write
```

Start with `neutrino2_health` (optional `auto_wake=true`). Use `neutrino2_analyze_files` for bounded reads. For large Python inputs its default `detail="auto"` reads only the definitions named in the task and their direct dependencies, and lists them in the Coverage Notice. Use `detail="full"` for complete files. File analysis defaults to `reasoning_effort="none"`. Legacy `"auto"` has the same effect regardless of question wording. For arithmetic or complex control flow, choose `"low"` or `"medium"` and check the cited lines. Use `neutrino2_review_diff` for working tree, staged or range reviews, `neutrino2_draft_patch` for proposed edits, and `neutrino2_ask` for questions. The worker never applies patches. Check **Coverage Notice** for omissions. Conversation history lasts only for the current worker process. See the [worker skill](adapters/skills/neutrino2-worker/SKILL.md).

## Optional adapters

For isolated Codex, install the Codex CLI and use a POSIX shell with curl and Python 3. Run `sh adapters/codex-isolated/codex-neutrino2 --sync`, then run the same launcher without arguments or with `exec "Explain this project"`. Use `--status` for backend telemetry. The launcher starts the Responses proxy on loopback port 8001 and forwards to 8000. To run it separately, use `neutrino2-proxy` and check `http://127.0.0.1:8001/_proxy_health`. Keep the unauthenticated proxy on loopback.

Each launch regenerates the isolated config from compatible settings in `PRIMARY_CODEX_HOME` (default `~/.codex`). It links skills, rules, agents, instruction files and hooks. Review these and inherited MCP servers before use. Linked file edits affect the primary home. Primary sessions and account credentials stay separate. HOME is untrusted, agents are disabled and the worker excludes itself. Set `NEUTRINO2_CODEX_HOME` to a separate absolute directory and `NEUTRINO2_CODEX_EXCLUDED_MCPS` to additional comma-separated server names. The default `NEUTRINO2_CODEX_PROFILE=coding` leaves out the Playwright MCP server, whose tool definitions add about 5,900 tokens to every prompt. Set it to `browser` to include Playwright.

For always-on macOS serving, first stop the on-demand instance. Preview with `neutrino2-kit service --print` or `neutrino2-kit service install --dry-run`. The template expects `~/.local/bin/fermion`. Use `service install --reload` to load it, then `service status`, `service stop` or `service uninstall` under the same CLI. Other platforms should use a native service manager.

### Migrate an existing checkout

Close isolated sessions and back up the old `codex-home/` first. Run `sh scripts/apply-local.sh --dry-run` from the checkout holding that directory. After reviewing the plan, run `sh scripts/apply-local.sh` to replace the tool installation with an editable one. Keep this checkout in place. The script moves legacy state into the isolated home, retains conflicting files as timestamped backups, installs `~/.local/bin/codex-neutrino2` and compatibility scripts in `~/.fermion`, copies the skill to Claude, Codex and Antigravity, syncs config and writes the macOS plist. Add `--reload` only to reload the LaunchAgent. To recover, stop active processes and restore your saved directories and affected configuration backups.

## Development

Run `uv run --extra dev ruff check src tests scripts`, `uv run --extra dev pytest -v` and `uv run python scripts/verify-install.py`. The last command builds and installs a wheel in a temporary environment. The [benchmark profiles](bench-profiles/) use a managed server on 8441 or an existing server on 8000. Tests do not repeat the hardware benchmarks.

## Licensing

The kit's original code is [MIT licensed](LICENSE). This independent project has no affiliation with Fermion Research or the client vendors. It distributes no model, tokenizer, draft weights, native runtime or vendor SDK.

[Fermion Research 0.3.46](https://pypi.org/project/fermion-research/0.3.46/) distinguishes Apache-2.0 Python code from materials covered by Fermion Community License 1.1. Read the release's `LICENSE-NEUTRINO-2.md` and notices before use. Commercial use may require [registration](https://fermionresearch.com/phonon/register) or a [commercial license](https://fermionresearch.com/deploy). SDKs and NVIDIA serving have separate terms. The MIT license grants no rights to vendor trademarks. See the [publication review](docs/publication-review.md).
