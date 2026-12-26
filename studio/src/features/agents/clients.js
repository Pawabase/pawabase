/*
 * How to connect an agent (an AI assistant that can work on this project). Shared by the Agents page and the Connect panel.
 * There is no key to make: the agent is given the project's address, asks Pawabase Cloud how to sign in, and opens the browser for it.
 * Commands follow each product's own documentation.
 */

/** One agent: its name and mark, what to do (`run` or `config`, or `steps` in its own settings), how sign-in starts, and more ways. Text in `backticks` is shown as code. */
const claudeCode = {
  id: "claude-code", label: "Claude Code", logo: "claude",
  where: "Run this in your terminal.",
  code: (url) => `claude mcp add --transport http pawabase ${url}`,
  then: "Run `/mcp` in Claude Code, choose pawabase, then Authenticate.",
  more: (url) => [{ label: "Share it with your team, in the repository", code: `claude mcp add --scope project --transport http pawabase ${url}` }],
};
const codex = {
  id: "codex", label: "Codex", logo: "openai",
  where: "Run this in your terminal.",
  code: (url) => `codex mcp add pawabase --url ${url}`,
  then: "Your browser opens to sign in. If it doesn't, run `codex mcp login pawabase`.",
  more: (url) => [{ label: "Or in Codex's config.toml", code: `[mcp_servers.pawabase]\nurl = "${url}"` }],
};
const opencode = {
  id: "opencode", label: "OpenCode", mark: "OC",
  where: "Run this in your terminal.",
  code: (url) => `opencode mcp add pawabase --url ${url}`,
  then: "Run `opencode mcp auth pawabase` to sign in.",
};
const gemini = {
  id: "gemini", label: "Gemini CLI", logo: "gemini",
  where: "Run this in your project's folder.",
  code: (url) => `gemini mcp add --transport http pawabase ${url}`,
  then: "Run `/mcp auth pawabase` in Gemini CLI to sign in.",
  more: (url) => [{ label: "For every project on this computer", code: `gemini mcp add --scope user --transport http pawabase ${url}` }],
};
const cursor = {
  id: "cursor", label: "Cursor", logo: "cursor",
  where: "Save this as `.cursor/mcp.json` in your project.",
  language: "json",
  code: (url) => JSON.stringify({ mcpServers: { pawabase: { url } } }, null, 2),
  then: "Open MCP in Cursor's settings and sign in to pawabase.",
};
const vscode = {
  id: "vscode", label: "VS Code", icon: "code",
  where: "Save this as `.mcp.json` in your project.",
  language: "json",
  code: (url) => JSON.stringify({ mcpServers: { pawabase: { type: "http", url } } }, null, 2),
  then: "Start pawabase from the MCP servers list and choose Authenticate.",
};
const zed = {
  id: "zed", label: "Zed", mark: "Z",
  where: "Add this to your Zed settings.",
  language: "json",
  code: (url) => JSON.stringify({ context_servers: { pawabase: { url } } }, null, 2),
  then: "Zed asks you to sign in.",
};
const claude = {
  id: "claude", label: "Claude", logo: "claude", hosted: true,
  where: "In Claude, open Customize, then Connectors. Choose Add custom connector and paste this address.",
  code: (url) => url,
  then: "Choose Connect to sign in.",
};
const chatgpt = {
  id: "chatgpt", label: "ChatGPT", logo: "openai", hosted: true,
  where: "In ChatGPT, open Plugins, choose Add custom MCP server and paste this address.",
  code: (url) => url,
  then: "Choose OAuth when it asks how to sign in.",
};
const other = {
  id: "other", label: "Any other agent", icon: "mcp",
  where: "Add this address to an agent that supports MCP.",
  code: (url) => url,
  then: "It opens your browser to sign in the first time.",
};

export const GROUPS = [
  { title: "Terminal", agents: [claudeCode, codex, opencode, gemini] },
  { title: "Code editors", agents: [cursor, vscode, zed] },
  { title: "Chat apps", agents: [claude, chatgpt] },
  { title: "Other", agents: [other] },
];
export const AGENTS = GROUPS.flatMap((group) => group.agents);
export const agentOf = (id) => AGENTS.find((a) => a.id === id) || AGENTS[0];

/** Whether only this computer can open *url*: an agent that runs on someone else's servers can't. */
export function onlyHere(url) {
  try {
    return /^(localhost|127\.|\[::1\]|.*\.(localhost|test)$)/.test(new URL(url).hostname);
  } catch {
    return false;
  }
}

/** What to paste into an agent so it connects itself. It holds no secret. */
export const setupPrompt = (url, name) => `Connect yourself to my Pawabase project${name ? ` "${name}"` : ""} over MCP.

Server name: pawabase
Transport: Streamable HTTP
Address: ${url}
Sign-in: OAuth in my browser. There is no API key, so don't ask me for one and don't add an Authorization header.

1. Add the server with your own MCP command or config file. Keep the servers I already have.
2. Start the sign-in and tell me when to approve it in the browser.
3. Once connected, list the project's tables and tell me what you see. Don't change anything yet.
`;
