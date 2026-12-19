<p align="center">
  <img src="assets/ponte-logo.webp" alt="Ponte logo" width="260">
</p>

<h1 align="center">Ponte</h1>

**English** | [Türkçe](README.tr.md)

Ponte is a **local, single-user** AI gateway that accepts Anthropic Messages
API requests. It forwards each request to one of two providers:

- **OpenAI OAuth (`openai/...`)**: translates the request to the Responses API
  (`POST /v1/responses`) using tokens obtained through "Sign in with ChatGPT".
- **DeepSeek (`deepseek/...`)**: passes SSE through to DeepSeek's
  Anthropic-compatible `https://api.deepseek.com/anthropic` endpoint.

Claude Code CLI, Claude Desktop's Third-Party Inference Gateway mode, and other
local clients that speak the Anthropic Messages API can use the same endpoint.

> **Important:** This project is for local and personal use only. It is not
> officially supported by Anthropic and is not affiliated with Anthropic. The
> Claude Code binary is not included in this repository. The `ponte` wrapper
> launches your existing `claude` command through `subprocess` without modifying
> it. OpenAI's, Anthropic's, and DeepSeek's own terms of service and usage
> policies apply.

## Features

- OpenAI OAuth 2.0 + PKCE with a loopback callback
  (`127.0.0.1:<port>/callback`), dynamic client registration, a persistent
  `urn:uuid:` host identity, and ID token validation.
- Responses API requests with mandatory `store: false` and `stream: true`;
  non-streaming Anthropic requests are assembled into a single Messages
  response.
- Translation of text, images, system instructions, `tool_use`/`function_call`,
  and `tool_result`/`function_call_output`.
- **namespace** format for OpenAI function tools (default).
- `GET /v1/models`, authenticated with `Authorization: Bearer` or `x-api-key`.
- `deepseek-flash` and `deepseek-v4-pro` on DeepSeek; the `claude-opus*` family
  maps to `deepseek-v4-pro`, while `claude-sonnet*` and `claude-haiku*` map to
  `deepseek-flash`.
- Provider and model routing that reloads the TOML configuration while running.
- `ponte login openai`, `ponte serve`, `ponte update`, `ponte token`, and
  `ponte [--openai|--deepseek] [claude args...]` commands, with optional
  automatic gateway startup.
- Claude Code tab logo on Warp Terminal supplied by the agent command mapping.

## Verification status

- The offline test suite can be run from this repository: `pytest`.
- OpenAI, Claude Desktop, and DeepSeek endpoint and field details were checked
  against official documentation on 2026-12-18. See
  [`docs/official-references.md`](docs/official-references.md) for details.
- **A live OpenAI tool-format probe was run on 2026-12-18 with
  `gpt-6.3-astra`.** The same `get_weather` tool returned HTTP 200 in both
  top-level and namespace formats, produced a valid `function_call`, and
  returned a final message after `function_call_output`. The main translator
  continues to use the documentation-aligned namespace format by default. The
  results table and raw recordings are in
  [`docs/tool-format-verification.md`](docs/tool-format-verification.md) and
  [`docs/probes/2026-12-18T150756Z/`](docs/probes/2026-12-18T150756Z/).
- The default namespace path was also tested end to end with a real OAuth
  account through `/v1/messages`. A turn starting with `tool_use` continued
  with `tool_result` and finished with a final `end_turn` message. Details are
  in the same verification document.
- A simple text test and a real `Read` tool turn both succeeded through
  `ponte --openai` with **Claude Code CLI 2.1.332**. Final content was returned
  after `tool_use` and `tool_result`. Details are in
  [`docs/claude-code-verification.md`](docs/claude-code-verification.md).

## Installation

Python 3.11+ is required. Claude Code CLI must already be installed on your
system; Ponte does not bundle or modify it.

```bash
git clone https://github.com/selcukemreozer/ponte.git
cd ponte
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
ponte --help
```

The `ponte` command is installed through the `[project.scripts]` entry in
`pyproject.toml`.

To use the command from any terminal without activating a virtual environment,
you can also install it at the user level:

```bash
pipx install --editable .
# or: uv tool install --editable .
ponte --version
```

Both methods link `ponte` under `~/.local/bin`; that directory must be on your
`PATH`.

If you get `ponte: command not found`, open a new terminal or run `rehash` in
your current zsh session. If it is still not found, add `~/.local/bin` to
`PATH`.

On first run, a user-specific configuration is created at
`~/.ponte/config.toml`. See [`config.example.toml`](config.example.toml) for an
example. Configuration lookup order: `PONTE_CONFIG`, `config.toml` in the
current directory, then `~/.ponte/config.toml`. `PONTE_HOME` changes the root
for all local files. Local `config.toml` files, tokens, and probe outputs are
ignored by `.gitignore`; the repository contains no hard-coded API keys,
tokens, or OAuth `client_id`.

## Updating

To compare the editable checkout with its upstream and update it:

```bash
ponte update
```

The command only works in git checkouts installed in editable mode. After
`git fetch`, if the local branch is behind its upstream, it is advanced with
`git merge --ff-only`. If the local branch is ahead or the histories have
diverged, nothing is overwritten; a diverged history makes the command fail.
Uncommitted changes that would block a merge also prevent the update. If
`pyproject.toml` changed, rerun the install command to refresh dependencies.
After updating, restart a running gateway with `ponte stop` followed by
`ponte serve` (or start a new `ponte` session).

## Quick start

### DeepSeek

```bash
export DEEPSEEK_API_KEY="<deepseek-api-key>"
ponte --deepseek
```

The API key does not have to live in the environment only. You can keep it in
a gitignored local `config.toml`:

```toml
[providers.deepseek]
api_key = "<local-only-key>"
```

The endpoint can be changed with the `DEEPSEEK_BASE_URL` environment variable
or `providers.deepseek.base_url`. The default is
`https://api.deepseek.com/anthropic`, and the request path is
`/anthropic/v1/messages`. The DeepSeek API returns an explicit 400 error for
content it does not support, such as `redacted_thinking`, `search_result`, and
MCP tool blocks. Current DeepSeek documentation (2026-12-18) says `document`
blocks in user messages are supported with `text` and `file` sources, so these
blocks are not removed.

### OpenAI: Sign in with ChatGPT

```bash
ponte login openai
```

The command opens the system browser, authorizes through PKCE, and listens on a
local callback. The first login uses `client_id=dynamic_agent_client`,
`agent_name_hint=Ponte`, and a persistent `ext_agent_host_id`; the `oaiapp_...`
client ID returned by the callback is stored. The requested scopes are
`openid profile email offline_access resource.invoke
chatgpt.tokens.use.direct`, and the resource is `https://api.openai.com/v1`.
The browser asks you to allow ChatGPT plan usage.

Tokens are stored in `~/.ponte/credentials.json` (0600), host identity in
`~/.ponte/host-id.json`, and client registration in
`~/.ponte/openai-registration.json`. Access tokens are refreshed before they
expire; the new refresh token is rotated and saved atomically, and concurrent
refreshes are serialized with a lock. Tokens are never written to source files.

OAuth endpoints can be configured in `config.toml`. The defaults were verified
against `https://auth.openai.com/.well-known/openid-configuration` on
2026-12-18:

| Purpose | Default |
|---------|---------|
| Authorize | `https://auth.openai.com/api/accounts/authorize` |
| Token | `https://auth.openai.com/api/accounts/oauth/token` |
| Revocation | `https://auth.openai.com/api/accounts/oauth/revoke` |
| JWKS | `https://auth.openai.com/.well-known/jwks.json` |

`ponte login openai` compares these values with the live OIDC document.
Gateway startup also verifies them by default; the result is available in the
`oauth_endpoints` field of `GET /healthz`. If verification cannot run because
of a network error, the gateway does not stop only for that reason; mismatched
endpoints are written to the warning log. To check the current values, see
`docs/official-references.md` and the OpenAI OIDC document.

### Claude Code CLI

> **Important:** Running `claude` directly does not route through Ponte unless
> the environment variables below are exported in this terminal; Claude Code
> keeps using the existing claude.ai account. To run through Ponte, use
> `ponte --openai` or `ponte --deepseek`, or export the variables below in the
> same terminal. Even if the stored claude.ai account is visible in the UI,
> `ANTHROPIC_AUTH_TOKEN` takes precedence in the child process started by
> `ponte`; you can verify which model is used through the `modelUsage` field in
> the `--output-format json` output.

With environment variables directly:

```bash
ponte serve  # in a separate terminal; creates the token file
ponte token  # prints the local gateway token

export ANTHROPIC_BASE_URL="http://127.0.0.1:<port>"
export ANTHROPIC_AUTH_TOKEN="<local-gateway-token>"
export CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1
claude
```

The default port is `8787`; replace `<port>` with your configured port. The
output of `ponte token` is a secret and must not be shared.

Or with the wrapper:

```bash
ponte --openai                    # OpenAI OAuth session
ponte --deepseek                  # DeepSeek API key
ponte --openai --model opus       # remaining arguments pass through to claude
ponte                             # default_provider from config.toml
```

If the gateway is not running, `ponte` starts `python -m ponte serve` in the
background and verifies readiness with `/healthz` and `/v1/auth-check`. If
startup fails, it prints the last lines of `~/.ponte/logs/gateway.log`. You can
start the gateway manually with `ponte serve`.

If you see `address already in use` while running `ponte serve`, the gateway is
already running in the background; do not start a second server. To stop the
existing gateway, run `ponte stop`, then start it again in the foreground with
`ponte serve`. Closing Claude Code sessions does not stop the background
gateway on its own.

The wrapper only adds the following to the child process's environment copy:

- `ANTHROPIC_BASE_URL=http://127.0.0.1:<port>`;
- `ANTHROPIC_AUTH_TOKEN=<local-gateway-token>`;
- `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1`;
- `ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_SONNET_MODEL`,
  `ANTHROPIC_DEFAULT_OPUS_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL`,
  `ANTHROPIC_DEFAULT_FABLE_MODEL`, and `ANTHROPIC_SMALL_FAST_MODEL` for older
  versions, routed to the selected provider. The Fable entry also maps to the
  selected provider's Opus alias, so the built-in Fable option in the menu does
  not fall back to the default provider.

For this reason, `ponte --openai` and `ponte --deepseek` sessions in different
terminals do not change each other's environment. Each child process carries
the model ID routed to its own provider: unprefixed `claude-...` for the
default provider, and an `openai/...` or `deepseek/...` prefix for the other
provider. When present, `ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, and
direct cloud provider keys are removed only from the child environment. The
original `claude` binary is located and executed unchanged through `subprocess`;
the exit code is returned unchanged by the wrapper.

### Warp Terminal tab logo

Warp chooses the tab icon for CLI agents from the first word of the command
being run. Because `ponte` is not in Warp's built-in agent list, the tab shows
the default terminal icon. Warp currently does not allow custom SVG icons per
command ([warpdotdev/warp#13519](https://github.com/warpdotdev/warp/issues/13519));
instead, map the `ponte` command to Warp's Claude Code agent. Since Ponte
already wraps the original Claude Code CLI, the tab shows the Claude Code logo
and agent toolbar.

In Warp settings, add the `^ponte(\s|$)` pattern under **Settings > Agents >
Third party CLI agents > Commands that enable the toolbar** and choose **Claude
Code**; alternatively, add these lines to `~/.warp/settings.toml` and restart
Warp:

```toml
[agents.third_party]
cli_agent_toolbar_enabled_commands = { "^ponte(\\s|$)" = "Claude" }
```

Ponte does not touch the tab title: it leaves that to Claude Code and to any
session name you assign yourself.

## Claude Desktop: Third-Party Inference (Gateway)

Start the gateway first (`ponte serve` or a `ponte` session) and get the local
gateway token with `ponte token`.

1. In Claude Desktop, choose **Help > Troubleshooting > Enable Developer Mode**
   and restart the application.
2. Open **Developer > Configure Third-Party Inference...**.
3. Choose **Gateway** as the **Inference provider**.
4. Enter `http://127.0.0.1:<port>` in the **Base URL** field. **Do not append
   `/v1`**; the application adds the `/v1/messages` path itself.
5. Choose **Static API key** for **Credential kind**. For **Gateway auth
   scheme**, choose `Bearer` (default) or `x-api-key`. Enter the local gateway
   token in the **Gateway API key** field.
6. Apply the changes with **Apply Changes** / **Save & Restart**, then quit
   Claude Desktop completely and open it again. Desktop reads this
   configuration only at startup.

In Claude Desktop, this setting routes not only the Code tab but **all desktop
sessions, including Chat and Cowork**, through the gateway.

Desktop does not accept plain HTTP on non-loopback addresses; HTTPS is
required. Ponte serves plain HTTP only on `127.0.0.1`/loopback and is not
designed for remote deployment. If you need access from outside the loopback
interface, use a separate reverse proxy that terminates HTTPS; that is outside
this project's scope.

### Model discovery and Test connection

Claude Code and Claude Desktop can use the first entry in the model list for
test connections and/or the model picker. The first entry of the
`GET /v1/models` response is the default provider's **exact** gateway ID that
Claude recognizes. Family aliases for the default provider are unprefixed:

- With `deepseek` as default, the first entry is `claude-sonnet-5-5` and maps
  to the `deepseek-flash` model.
- With `openai` as default, the first entry is again `claude-sonnet-5-5` and
  resolves to the `claude-sonnet*` target in the OpenAI model mapping.
- Claude aliases for the non-default provider remain prefixed, such as
  `openai/claude-opus-5-5` or `deepseek/claude-sonnet-5-5`. Native provider
  models (`openai/gpt-6.3-astra`, `deepseek/deepseek-flash`) are also included
  in the API response.

Claude Code only shows IDs that contain `claude` or `anthropic` in the
discovery list. Claude Desktop is stricter and also drops models whose ID
contains another provider's name (`openai`, `deepseek`, `gpt`). Native models
of the default provider are therefore offered under unprefixed
`claude-gateway-...` discovery aliases that do not contain a provider name:

- With `openai` as default, `claude-gateway-6.3-astra` resolves to
  `gpt-6.3-astra`, and `claude-gateway-6.2-sol` to `gpt-6.2-sol`. They appear
  in the model picker as `OpenAI · GPT-6.3-Astra`.
- With `deepseek` as default, `claude-gateway-flash` resolves to
  `deepseek-flash`, and `claude-gateway-v4-pro` to `deepseek-v4-pro`.
- For the non-default provider, the same discovery aliases are listed with a
  prefix, such as `openai/claude-gateway-6.3-astra` or
  `deepseek/claude-gateway-flash`.

The native `openai/gpt-6.3-astra` or `deepseek/deepseek-flash` IDs are not
removed from the API response; they can be used directly with `--model`. They
do not appear in the Desktop picker because they are caught by Claude
Desktop's automatic discovery filter.

Claude-compatible routing IDs are needed to get past these client filters. If
the list is empty or the client does not call `/v1/models`, unprefixed Claude
family names fall back to the default provider's model through `model_map`;
`default_provider` and the mappings are defined in `config.toml`. The first
model works only if credentials for the selected provider are configured, for
example `DEEPSEEK_API_KEY` for DeepSeek or `ponte login openai` for OpenAI.

Model discovery happens when Claude Code or Claude Desktop starts; close and
reopen the Claude Code session or the Desktop app to see the new list. The
OpenAI account catalog is cached on the gateway side for up to 5 minutes; if a
new model does not show up right away, wait for that period or restart the
gateway.

Short, tool-free `POST /v1/messages` requests that may arrive during
`Test connection` (with streaming on or off) return 200 OK and a valid Messages
API JSON/SSE response. The endpoint for the requested model is `/v1/messages`;
do not add `/v1` to the Base URL.

## Configuration and routing

You can change `default_provider` on one line to `"openai"` or `"deepseek"`.
The gateway checks the configuration file's mtime and size on every request and
applies a change to the next request without a restart. Model mappings are
glob patterns in the provider's table:

```toml
default_provider = "deepseek"
gateway_host = "127.0.0.1"
gateway_port = 8787

[providers.deepseek.model_map]
"claude-opus*" = "deepseek-v4-pro"
"claude-sonnet*" = "deepseek-flash"
"claude-haiku*" = "deepseek-flash"
```

The `model` field in a request:

- Requests prefixed with `deepseek/...` go directly to the DeepSeek adapter.
- Requests prefixed with `openai/...` go directly to the OpenAI Responses
  adapter.
- Without a prefix, `default_provider` is used (or the `DEFAULT_PROVIDER`
  environment variable).

After the prefix is removed, the provider's `model_map` table is applied. A
top-level `model_map` table is also supported (the provider-specific table
takes precedence if present). The `openai` mappings in the example file and
`claude_model_aliases` are used together. OpenAI model IDs are first fetched
from the account's live `GET /v1/models` response; if that fails, the
configured fallback catalog is used. Claude discovery compatibility can
optionally be changed with `claude_model_aliases`; names in that list must
contain `claude` or `anthropic`.

`tool_format` (default `"namespace"`) and `tool_namespace` (default `"ponte"`)
are configured under `[providers.openai]`. The official ChatGPT-plan preview
says function tools should be passed inside a namespace or `additional_tools`.
The live probe also accepted the `"top-level"` format; the default nevertheless
remains namespace, which matches the official documentation and has been
verified live through the gateway. For details, see
`docs/tool-format-verification.md` and `scripts/probe_tool_format.py`.

## API surface

| Endpoint | Purpose |
|----------|---------|
| `POST /v1/messages` | Anthropic Messages; SSE with `stream: true`, JSON otherwise |
| `GET /v1/models` | Unprefixed Claude discovery IDs for the default provider; prefixed for others |
| `GET /v1/auth-check` | Fast token validation for the `ponte` wrapper |
| `GET /healthz` | Unauthenticated health and OAuth verification status |
| `GET`/`HEAD /api/hello` | Optional connection warm-up probe for Claude Code |

For `/v1/messages`, `/v1/models`, and `/v1/auth-check`, the local token is
accepted from both `Authorization: Bearer <token>` and `x-api-key: <token>`
headers. A request is authorized if either header is valid. In this version,
incoming `anthropic-version` and `anthropic-beta` headers are not validated and
are not forwarded upstream; unknown beta values do not cause a 400 error. This
deliberate tolerance means that Anthropic-specific features gated by beta
headers are not enabled upstream.

The outgoing OpenAI request always carries `store: false`, `stream: true`, and
an `input` array. Anthropic request fields unsupported on this route, such as
`temperature`, `top_p`, `top_k`, `max_tokens`, `stop_sequences`, `metadata`,
and `thinking`, are removed from the request and not sent to OpenAI. The
translator emits only supported fields. Error responses are converted to the
Anthropic `{"type":"error","error":{"type":...,"message":...}}` envelope.

On the DeepSeek path, the request body stays as Anthropic Messages; only the
model name is resolved, and `model` and `stream` are updated in the outgoing
request. SSE bytes are forwarded to the client unchanged. Content blocks that
DeepSeek does not support are rejected with a clear 400 error before the
network request.

## Security and privacy

- Token files are written atomically; the directory uses mode `0700` and files
  use `0600` (POSIX). Do not share these files or the output of `ponte token`,
  and do not add them to the repository.
- `id_token_hint` in OAuth authorization URLs is not printed to the terminal.
  No token is embedded in a request, URL, or source file.
- The gateway listens only on a loopback address. Starting plain HTTP on a
  non-loopback host is refused; Claude Desktop already requires HTTPS outside
  loopback.
- The DeepSeek key is read from the `DEEPSEEK_API_KEY` environment variable or
  the gitignored local `config.toml`.
- Token rotation is serialized across concurrent requests with `filelock`; the
  old refresh token is not used concurrently by two processes. If refresh
  fails, unusable tokens are cleared based on the error code and the user is
  asked to run `ponte login openai` again.
- ChatGPT OAuth and Responses calls go only to OpenAI's official endpoints;
  ChatGPT web backends are not used. This project is not supported by or
  affiliated with OpenAI or Anthropic.

## Tests and verification

```bash
source .venv/bin/activate
pytest
python scripts/probe_tool_format.py --dry-run
```

The test suite covers the OAuth/PKCE flow, token rotation and error cleanup,
translation and the SSE state machine, OpenAI and DeepSeek providers, routing,
Desktop header tolerance, model discovery order, the `ponte` wrapper starting
a real gateway, and child-process environment isolation. The live tool-format
probe, which needs a real network call or a real OAuth account, is opt-in;
evidence from the 2026-12-18 run in this repository is under
`docs/probes/2026-12-18T150756Z/`.

For interpretation of the probe, see `docs/tool-format-verification.md`; for
official source links and values dated 2026-12-18, see
`docs/official-references.md`.

## Known limitations

- The OAuth login flow requires user interaction; the live probe needs a valid
  OpenAI OAuth session.
- There is no built-in TLS; only loopback plain HTTP is supported.
- There is no hosted multi-user mode, account selector, or central management.
- Only client-defined function tools are translated to OpenAI; server-side
  Anthropic tools such as built-in web search and code interpreter return an
  explicit error.
- Anthropic-specific beta headers are not forwarded upstream, so experimental
  client features that depend on them are unavailable.
- On the DeepSeek path, unsupported content blocks are rejected with a 400
  instead of being stripped. `document` blocks supported by the current
  DeepSeek documentation (user message, `text` or `file` source) are passed
  through.
- OpenAI model mappings can change with the account's live model catalog; the
  fixed example models in the fallback catalog may not be available in your
  account.

## Official resources

- [Sign in with ChatGPT: OpenAI Developers](https://developers.openai.com/siwc/token-sharing-open-source/)
- [Sign in with ChatGPT: Registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [Sign in with ChatGPT: Accounts and sessions](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)
- [Sign in with ChatGPT: Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [OpenAI Responses: Function calling](https://developers.openai.com/api/docs/guides/function-calling)
- [Claude Code: LLM gateway protocol](https://code.claude.com/docs/en/llm-gateway-protocol)
- [Claude Desktop: Deploy on 3P with an LLM gateway](https://claude.com/docs/third-party/claude-desktop/gateway)
- [DeepSeek: Using the Anthropic API](https://api-docs.deepseek.com/guides/anthropic_api/)

## License

[MIT](LICENSE)
