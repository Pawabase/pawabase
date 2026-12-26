const js = (url: string, key: string) => `import { createClient } from "@pawabase/client";

const pawabase = createClient({
  url: "${url}",
  apiKey: "${key}",
  project: "core",
});`;

export const connectSnippets = (url: string, key: string) => [
  { name: "JavaScript", code: `${js(url, key)}

await pawabase.auth.signInWithPassword({ email, password });
const { data } = await pawabase.from("orders").order("created_at", "desc").perPage(20);` },
  { name: "curl", code: `curl "${url}/rest/v1/orders?sort=-created_at&per_page=20" \\
  -H "apikey: ${key}"` },
  { name: "Python", code: `import requests

orders = requests.get(
    "${url}/rest/v1/orders",
    headers={"apikey": "${key}"},
    params={"sort": "-created_at", "per_page": 20},
).json()["data"]` },
];

export type Call = { method: string; path: string; query?: Record<string, string>; body?: unknown; signedIn?: boolean; js: string };
/** One request, three ways. `js` is what the client library calls it. */
export function callSnippets(url: string, key: string, { method, path, query, body, signedIn, js: line }: Call) {
  const text = Object.entries(query ?? {}).map(([name, value]) => `${name}=${value}`).join("&");
  const json = body === undefined ? "" : JSON.stringify(body, null, 2);
  const python = (value: string) => value.replace(/\btrue\b/g, "True").replace(/\bfalse\b/g, "False").replace(/\bnull\b/g, "None").replaceAll("\n", "\n    ");
  const headers = [`"apikey": "${key}"`, ...(signedIn ? ['"Authorization": f"Bearer {token}"'] : [])];
  return [
    { name: "JavaScript", code: line },
    { name: "curl", code: [`curl ${method === "GET" ? "" : `-X ${method} `}"${url}${path}${text && `?${text}`}"`, `-H "apikey: ${key}"`, signedIn && '-H "Authorization: Bearer $TOKEN"', json && '-H "Content-Type: application/json"', json && `-d '${json.replaceAll("'", "'\\''")}'`].filter(Boolean).join(" \\\n  ") },
    { name: "Python", code: `import requests

answer = requests.${method.toLowerCase()}(
    "${url}${path}",
    headers={${headers.join(", ")}},${text ? `\n    params=${JSON.stringify(query)},` : ""}${json ? `\n    json=${python(json)},` : ""}
)
print(answer.json())` },
  ];
}
