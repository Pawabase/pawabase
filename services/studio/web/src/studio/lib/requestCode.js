/** One API request written as code a developer can paste: JavaScript (fetch) or Python (requests). The same pieces as the cURL copy. */

const js = (value) => JSON.stringify(value, null, 2).replace(/\n/g, "\n  ");

/** `request` is { method, url, headers: {name: value}, body } (a body is a string or a value that becomes JSON). */
export function requestCode(language, { method, url, headers = {}, body }) {
  const verb = String(method || "get").toUpperCase();
  const withBody = body !== undefined && body !== null && body !== "" && verb !== "GET" && verb !== "HEAD";
  const json = withBody && typeof body !== "string";
  const all = { ...headers, ...(json && !Object.keys(headers).some((k) => k.toLowerCase() === "content-type") ? { "Content-Type": "application/json" } : {}) };
  if (language === "python") {
    const lines = [`import requests`, ``, `response = requests.request(`, `    ${JSON.stringify(verb)},`, `    ${JSON.stringify(url)},`];
    if (Object.keys(all).length) lines.push(`    headers=${JSON.stringify(all)},`);
    if (withBody) lines.push(json ? `    json=${JSON.stringify(body)},` : `    data=${JSON.stringify(body)},`);
    lines.push(`)`, `print(response.status_code, response.text)`);
    return lines.join("\n");
  }
  const options = [`  method: ${JSON.stringify(verb)},`];
  if (Object.keys(all).length) options.push(`  headers: ${js(all)},`);
  if (withBody) options.push(`  body: ${json ? `JSON.stringify(${js(body)})` : JSON.stringify(body)},`);
  return [`const response = await fetch(${JSON.stringify(url)}, {`, ...options, `});`, `console.log(response.status, await response.text());`].join("\n");
}
