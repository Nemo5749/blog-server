# Hindsight MCP setup

The initializer generates two endpoints on an existing Hindsight server:

- `hindsight`: `http://127.0.0.1:8888/mcp/<project-bank-id>/`
- `hindsight-global`: `http://127.0.0.1:8888/mcp/global/`

The URL path selects the bank, as described in the
[Hindsight MCP documentation](https://hindsight.vectorize.io/developer/mcp-server).
The hostname and optional base path can be changed with `--hindsight-url` at initialization.
Use unique project bank IDs when unrelated repositories have the same name.
No memory is copied from the thesis project. The shared bank is for deliberately shared
preferences and reusable knowledge; store project-specific details in the project bank.

## Client configuration

- **Codex:** the initializer generates project-local `.codex/config.toml` with
  `[mcp_servers.hindsight]` and `[mcp_servers.hindsight-global]` URL entries. Open the
  generated repository as a trusted project and start a new session. Project-local
  configuration is loaded only for trusted projects. Confirm both servers in the client's
  MCP list; `codex mcp list` is also available where the CLI is installed.
- **Claude Code / compatible clients:** the initializer generates `.mcp.json` with
  `mcpServers`, HTTP transport, and the same URLs. Accept project MCP servers when prompted
  and confirm tools appear. Other clients may require importing the server entries through
  their own MCP settings; a file alone does not register a server in every client.
- The template's `.mcp.json.example` is a reference with a placeholder bank ID. Generated
  `.mcp.json` contains the actual chosen endpoint.

See [official Codex MCP configuration](https://developers.openai.com/codex/mcp/) for current
project configuration and client behavior. No user-global configuration is modified.

## Service requirements and verification

The Hindsight server must already be running and reachable from the machine/environment
where the client runs. `127.0.0.1` means that environment itself; remote containers or WSL may
need a different hostname. The initializer configures endpoints without starting the server
or creating memories. Bank creation/authorization follows your existing server's policy.

If your server requires authentication, configure the client with its supported environment
variable or credential mechanism. Do not put API keys in tracked configuration files.

After opening the project, confirm an MCP initialize handshake and that `tools/list` exposes
Hindsight tools. A configuration file passing syntax checks does not prove live connectivity.
Do not test connection by writing unwanted memories. Stop or reload the MCP connection after
changing URLs. The template verification report records the connection result at delivery;
future connectivity depends on the existing service and client configuration.
