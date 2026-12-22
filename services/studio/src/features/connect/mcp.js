/*
 * How to connect an MCP client (an AI assistant that can work on this project). Shared by the MCP page and the Connect panel.
 * The server is Cloud's: the address names the project, and a personal token (``pbp_…``) goes in the Authorization header.
 */

export const CLIENTS = [["claude", "Claude"], ["cursor", "Cursor"], ["codex", "Codex"], ["vscode", "VS Code"], ["other", "Other"]];
export const PLACEHOLDER = "pbp_your_token";

export function snippet(client, url, token) {
  const bearer = `Bearer ${token}`;
  if (client === "claude") return `claude mcp add --transport http pawabase ${url} \\\n  --header "Authorization: ${bearer}"`;
  if (client === "cursor") return JSON.stringify({ mcpServers: { pawabase: { url, headers: { Authorization: bearer } } } }, null, 2);
  if (client === "vscode") return JSON.stringify({ servers: { pawabase: { type: "http", url, headers: { Authorization: bearer } } } }, null, 2);
  if (client === "codex") return `# ~/.codex/config.toml\n[mcp_servers.pawabase]\nurl = "${url}"\nbearer_token_env_var = "PAWABASE_TOKEN"\ndefault_tools_approval_mode = "writes"\n\n# then, where you start Codex:\nexport PAWABASE_TOKEN="${token}"`;
  return `URL:     ${url}\nHeader:  Authorization: ${bearer}\nType:    Streamable HTTP`;
}

export const WHERE = {
  claude: "Run this in the project.",
  cursor: "Save it as .cursor/mcp.json.",
  vscode: "Save it as .vscode/mcp.json.",
  codex: "Add it to the Codex config.",
  other: "Point any MCP client at this address.",
};
