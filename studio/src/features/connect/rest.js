/*
 * The REST API, as a request and ten ways to write it. Each operation (list rows, create, sign in, upload…) is one plain request:
 * a method, an address, headers and maybe a body. A renderer turns that request into code for a language. Nothing here touches
 * the network or React, so every combination can be tested.
 *
 * Wire facts (the SDKs make exactly these calls): the key goes in `apikey`, the project in `x-project-id`, the environment (optional)
 * a signed-in person's token in `Authorization: Bearer`. Rows live at `/rest/v1/<table>[/<id>]`; sign-up and
 * sign-in at `/auth/v1/signup` and `/auth/v1/token`; objects at `PUT /storage/v1/object/<bucket>/<key>`.
 */

export const OPERATIONS = [
  { id: "list", icon: "database", label: "List rows", hint: "A page of rows, with filters and sorting" },
  { id: "get", icon: "eye", label: "Get one", hint: "One row by its id" },
  { id: "create", icon: "plus", label: "Create", hint: "Add a row" },
  { id: "update", icon: "refresh", label: "Update", hint: "Change some fields of a row" },
  { id: "delete", icon: "trash", label: "Delete", hint: "Remove a row" },
  { id: "signup", icon: "users", label: "Sign up", hint: "Make an account" },
  { id: "signin", icon: "enter", label: "Sign in", hint: "Trade a password for a token" },
  { id: "upload", icon: "upload", label: "Upload", hint: "Put a file in a bucket" },
];

export const LANGUAGES = [
  { id: "curl", label: "cURL", mark: "$_", logo: "curl", code: "bash" },
  { id: "js", label: "JavaScript", mark: "JS", logo: "javascript", code: "js" },
  { id: "python", label: "Python", mark: "Py", logo: "python", code: "python" },
  { id: "go", label: "Go", mark: "Go", logo: "go", code: "go" },
  { id: "php", label: "PHP", mark: "Ph", logo: "php", code: "php" },
  { id: "ruby", label: "Ruby", mark: "Rb", logo: "ruby", code: "ruby" },
  { id: "dart", label: "Dart", mark: "Da", logo: "dart", code: "dart" },
  { id: "swift", label: "Swift", mark: "Sw", logo: "swift", code: "swift" },
  { id: "kotlin", label: "Kotlin", mark: "Kt", logo: "kotlin", code: "kotlin" },
  { id: "csharp", label: "C#", mark: "C#", code: "csharp" },
];

const trim = (url) => String(url || "").replace(/\/+$/, "");

/** The fields of a table worth sending when making a row: the required ones, then the first few, with a sample value of the right kind. */
export function sampleRow(fields = []) {
  const today = new Date().toISOString();
  const value = (field) => {
    switch (field.type) {
      case "string": case "text": return field.name === "email" ? "ada@example.com" : "Hello";
      case "email": return "ada@example.com";
      case "url": return "https://example.com";
      case "integer": return 1;
      case "number": return 9.99;
      case "boolean": return true;
      case "datetime": return today;
      case "date": return today.slice(0, 10);
      case "json": case "object": return {};
      case "array": return [];
      case "choice": return Array.isArray(field.choices) && field.choices.length ? (field.choices[0].value ?? field.choices[0]) : undefined;
      default: return undefined; // ids, references, vectors: the platform fills or the app chooses them
    }
  };
  // Not the platform's own columns (ids, timestamps, soft-delete) and not links to other tables (`store_id`): an example should make a row, not break one.
  const skip = (name) => ["id", "created_at", "updated_at", "deleted_at"].includes(name) || /_id$/.test(name);
  const usable = fields.filter((f) => f?.name && !skip(f.name) && value(f) !== undefined);
  const chosen = [...usable.filter((f) => f.required), ...usable.filter((f) => !f.required)].slice(0, 3);
  const row = Object.fromEntries(chosen.map((f) => [f.name, value(f)]));
  return Object.keys(row).length ? row : { title: "Hello" };
}

/**
 * The request for an operation.
 * ctx: `{ url, project, env, table, fields, bucket, key, asUser }` — `env` empty means "the project's default environment".
 */
export function requestFor(operation, ctx) {
  const base = trim(ctx.url) || "https://your-api.example.com";
  const table = ctx.table || "posts";
  const row = sampleRow(ctx.fields);
  const firstKey = Object.keys(row)[0] || "title";
  const headers = [["apikey", ctx.key || "pb_pk_your_key"], ["x-project-id", ctx.project || "YOUR_PROJECT_ID"]];
  const authed = () => ctx.asUser && headers.push(["authorization", "Bearer ACCESS_TOKEN"]);
  const json = (value) => ({ kind: "json", value });

  switch (operation) {
    case "list":
      authed();
      return { method: "GET", url: `${base}/rest/v1/${table}`, query: [["per_page", "20"], ["page", "1"]], headers, body: null };
    case "get":
      authed();
      return { method: "GET", url: `${base}/rest/v1/${table}/ROW_ID`, query: [], headers, body: null };
    case "create":
      authed();
      return { method: "POST", url: `${base}/rest/v1/${table}`, query: [], headers: [...headers, ["content-type", "application/json"]], body: json(row) };
    case "update":
      authed();
      return { method: "PATCH", url: `${base}/rest/v1/${table}/ROW_ID`, query: [], headers: [...headers, ["content-type", "application/json"]], body: json({ [firstKey]: row[firstKey] === "Hello" ? "Hello, world" : row[firstKey] }) };
    case "delete":
      authed();
      return { method: "DELETE", url: `${base}/rest/v1/${table}/ROW_ID`, query: [], headers, body: null };
    case "signup":
      return { method: "POST", url: `${base}/auth/v1/signup`, query: [], headers: [...headers, ["content-type", "application/json"]], body: json({ email: "ada@example.com", password: "a-long-password" }) };
    case "signin":
      return { method: "POST", url: `${base}/auth/v1/token`, query: [], headers: [...headers, ["content-type", "application/json"]], body: json({ grant_type: "password", email: "ada@example.com", password: "a-long-password" }) };
    case "upload":
      authed();
      return { method: "PUT", url: `${base}/storage/v1/object/${ctx.bucket || "avatars"}/hello.png`, query: [], headers: [...headers, ["content-type", "image/png"]], body: { kind: "file", file: "hello.png", type: "image/png" } };
    default:
      throw new Error(`unknown operation ${operation}`);
  }
}

/** The request's full address, with its query string. */
export function fullUrl(request) {
  const query = request.query.map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  return query ? `${request.url}?${query}` : request.url;
}

const compact = (value) => JSON.stringify(value);
const pretty = (value) => JSON.stringify(value, null, 2);
const quote = (text) => JSON.stringify(String(text));
/** A JSON document as a Python literal (`true` is `True`, `null` is `None`). */
function py(value, depth = 0) {
  if (value === null) return "None";
  if (value === true) return "True";
  if (value === false) return "False";
  if (typeof value === "string") return quote(value);
  if (typeof value === "number") return String(value);
  const pad = "    ".repeat(depth + 1);
  const end = "    ".repeat(depth);
  if (Array.isArray(value)) return value.length ? `[\n${value.map((v) => `${pad}${py(v, depth + 1)}`).join(",\n")}\n${end}]` : "[]";
  const entries = Object.entries(value);
  return entries.length ? `{\n${entries.map(([k, v]) => `${pad}${quote(k)}: ${py(v, depth + 1)}`).join(",\n")}\n${end}}` : "{}";
}

const RENDER = {
  curl(r) {
    const lines = [`curl${r.method === "GET" ? "" : ` -X ${r.method}`} ${quote(fullUrl(r))}`];
    for (const [k, v] of r.headers) lines.push(`-H ${quote(`${k}: ${v}`)}`);
    if (r.body?.kind === "json") lines.push(`-d '${compact(r.body.value).replace(/'/g, "'\\''")}'`);
    if (r.body?.kind === "file") lines.push(`--data-binary @${r.body.file}`);
    return lines.join(" \\\n  ");
  },

  js(r) {
    const headers = r.headers.map(([k, v]) => `    ${/^[a-z]+$/i.test(k) ? k : quote(k)}: ${quote(v)},`).join("\n");
    const body = r.body?.kind === "json" ? `\n  body: JSON.stringify(${pretty(r.body.value).replace(/\n/g, "\n  ")}),` : r.body?.kind === "file" ? "\n  body: file, // a File or Blob" : "";
    return `const response = await fetch(${quote(fullUrl(r))}, {\n  method: ${quote(r.method)},\n  headers: {\n${headers}\n  },${body}\n});\nconst data = await response.json();\nconsole.log(response.status, data);`;
  },

  python(r) {
    const headers = `{\n${r.headers.map(([k, v]) => `        ${quote(k)}: ${quote(v)},`).join("\n")}\n    }`;
    const params = r.query.length ? `\n    params={${r.query.map(([k, v]) => `${quote(k)}: ${quote(v)}`).join(", ")}},` : "";
    const body = r.body?.kind === "json" ? `\n    json=${py(r.body.value, 1)},` : r.body?.kind === "file" ? `\n    data=open(${quote(r.body.file)}, "rb"),` : "";
    return `import requests\n\nresponse = requests.${r.method.toLowerCase()}(\n    ${quote(r.url)},${params}\n    headers=${headers},${body}\n    timeout=30,\n)\nprint(response.status_code, response.json())`;
  },

  go(r) {
    const bodyCode = r.body?.kind === "json" ? `strings.NewReader(\`${compact(r.body.value)}\`)` : r.body?.kind === "file" ? "file" : "nil";
    const imports = ["fmt", "io", "net/http", ...(r.body?.kind === "json" ? ["strings"] : []), ...(r.body?.kind === "file" ? ["os"] : [])].sort();
    const open = r.body?.kind === "file" ? `\tfile, err := os.Open(${quote(r.body.file)})\n\tif err != nil {\n\t\tpanic(err)\n\t}\n\tdefer file.Close()\n\n` : "";
    return `package main\n\nimport (\n${imports.map((i) => `\t${quote(i)}`).join("\n")}\n)\n\nfunc main() {\n${open}\treq, _ := http.NewRequest(${quote(r.method)}, ${quote(fullUrl(r))}, ${bodyCode})\n${r.headers.map(([k, v]) => `\treq.Header.Set(${quote(k)}, ${quote(v)})`).join("\n")}\n\n\tres, err := http.DefaultClient.Do(req)\n\tif err != nil {\n\t\tpanic(err)\n\t}\n\tdefer res.Body.Close()\n\n\tdata, _ := io.ReadAll(res.Body)\n\tfmt.Println(res.StatusCode, string(data))\n}`;
  },

  php(r) {
    const body = r.body?.kind === "json" ? `\n    CURLOPT_POSTFIELDS => '${compact(r.body.value).replace(/\\/g, "\\\\").replace(/'/g, "\\'")}',` : r.body?.kind === "file" ? `\n    CURLOPT_POSTFIELDS => file_get_contents(${quote(r.body.file)}),` : "";
    return `<?php\n$ch = curl_init(${quote(fullUrl(r))});\ncurl_setopt_array($ch, [\n    CURLOPT_CUSTOMREQUEST => ${quote(r.method)},\n    CURLOPT_RETURNTRANSFER => true,\n    CURLOPT_HTTPHEADER => [\n${r.headers.map(([k, v]) => `        ${quote(`${k}: ${v}`)},`).join("\n")}\n    ],${body}\n]);\n$response = curl_exec($ch);\necho curl_getinfo($ch, CURLINFO_HTTP_CODE), " ", $response;`;
  },

  ruby(r) {
    const klass = r.method[0] + r.method.slice(1).toLowerCase();
    const body = r.body?.kind === "json" ? `\nrequest.body = '${compact(r.body.value).replace(/\\/g, "\\\\").replace(/'/g, "\\'")}'` : r.body?.kind === "file" ? `\nrequest.body = File.binread(${quote(r.body.file)})` : "";
    return `require "net/http"\n\nuri = URI(${quote(fullUrl(r))})\nrequest = Net::HTTP::${klass}.new(uri)\n${r.headers.map(([k, v]) => `request[${quote(k)}] = ${quote(v)}`).join("\n")}${body}\n\nresponse = Net::HTTP.start(uri.hostname, uri.port, use_ssl: uri.scheme == "https") { |http| http.request(request) }\nputs response.code, response.body`;
  },

  dart(r) {
    const headers = `{\n${r.headers.map(([k, v]) => `      '${k}': '${v}',`).join("\n")}\n    }`;
    const body = r.body?.kind === "json" ? `\n    body: '${compact(r.body.value).replace(/'/g, "\\'")}',` : r.body?.kind === "file" ? `\n    body: await File('${r.body.file}').readAsBytes(),` : "";
    const io = r.body?.kind === "file" ? "import 'dart:io';\n" : "";
    return `${io}import 'package:http/http.dart' as http;\n\nFuture<void> main() async {\n  final response = await http.${r.method.toLowerCase()}(\n    Uri.parse('${fullUrl(r)}'),\n    headers: ${headers},${body}\n  );\n  print('\${response.statusCode} \${response.body}');\n}`;
  },

  swift(r) {
    const body = r.body?.kind === "json" ? `\nrequest.httpBody = Data(#"${compact(r.body.value)}"#.utf8)` : r.body?.kind === "file" ? `\nrequest.httpBody = try Data(contentsOf: URL(fileURLWithPath: ${quote(r.body.file)}))` : "";
    return `import Foundation\n\nvar request = URLRequest(url: URL(string: ${quote(fullUrl(r))})!)\nrequest.httpMethod = ${quote(r.method)}\n${r.headers.map(([k, v]) => `request.setValue(${quote(v)}, forHTTPHeaderField: ${quote(k)})`).join("\n")}${body}\n\nlet (data, response) = try await URLSession.shared.data(for: request)\nprint((response as! HTTPURLResponse).statusCode, String(decoding: data, as: UTF8.self))`;
  },

  kotlin(r) {
    const media = (type) => `${quote(type)}.toMediaType()`;
    const bodyArg = r.body?.kind === "json" ? `"""${compact(r.body.value)}""".toRequestBody(${media("application/json")})` : r.body?.kind === "file" ? `File(${quote(r.body.file)}).asRequestBody(${media(r.body.type)})` : "";
    const verb = { GET: ".get()", DELETE: ".delete()", POST: `.post(${bodyArg})`, PUT: `.put(${bodyArg})`, PATCH: `.patch(${bodyArg})` }[r.method];
    const imports = ["okhttp3.MediaType.Companion.toMediaType", "okhttp3.OkHttpClient", "okhttp3.Request", ...(r.body?.kind === "json" ? ["okhttp3.RequestBody.Companion.toRequestBody"] : []), ...(r.body?.kind === "file" ? ["okhttp3.RequestBody.Companion.asRequestBody", "java.io.File"] : [])];
    return `${[...new Set(imports)].sort().map((i) => `import ${i}`).join("\n")}\n\nval client = OkHttpClient()\n\nval request = Request.Builder()\n    .url(${quote(fullUrl(r))})\n${r.headers.map(([k, v]) => `    .addHeader(${quote(k)}, ${quote(v)})`).join("\n")}\n    ${verb}\n    .build()\n\nclient.newCall(request).execute().use { response ->\n    println("\${response.code} \${response.body?.string()}")\n}`;
  },

  csharp(r) {
    const method = r.method[0] + r.method.slice(1).toLowerCase();
    const content = r.body?.kind === "json" ? `\nrequest.Content = new StringContent(${quote(compact(r.body.value))}, Encoding.UTF8, "application/json");` : r.body?.kind === "file" ? `\nrequest.Content = new ByteArrayContent(await File.ReadAllBytesAsync(${quote(r.body.file)}));\nrequest.Content.Headers.ContentType = new MediaTypeHeaderValue(${quote(r.body.type)});` : "";
    const headers = r.headers.filter(([k]) => k !== "content-type");
    const usings = ["System.Net.Http", ...(r.body?.kind === "json" ? ["System.Text"] : []), ...(r.body?.kind === "file" ? ["System.Net.Http.Headers", "System.IO"] : [])];
    return `${usings.map((u) => `using ${u};`).join("\n")}\n\nvar client = new HttpClient();\nvar request = new HttpRequestMessage(HttpMethod.${method}, ${quote(fullUrl(r))});\n${headers.map(([k, v]) => `request.Headers.Add(${quote(k)}, ${quote(v)});`).join("\n")}${content}\n\nvar response = await client.SendAsync(request);\nConsole.WriteLine($"{(int)response.StatusCode} {await response.Content.ReadAsStringAsync()}");`;
  },
};

/** The code for an operation in a language. */
/** Any request (a route of your own, say) as code in *language*: `{ method, url, query, headers, body }` as requestFor makes them. */
export function renderRequest(request, language) {
  const render = RENDER[language];
  if (!render) throw new Error(`unknown language ${language}`);
  return render(request);
}

/** The headers every call carries: the key, the project, the environment, and a signed-in person's token when *asUser*. */
export function baseHeaders(ctx, { asUser = false } = {}) {
  const headers = [["apikey", ctx.key || "pb_pk_your_key"], ["x-project-id", ctx.project || "YOUR_PROJECT_ID"]];
  if (asUser) headers.push(["authorization", "Bearer ACCESS_TOKEN"]);
  return headers;
}

export function restCode(operation, language, ctx) {
  const render = RENDER[language];
  if (!render) throw new Error(`unknown language ${language}`);
  return render(requestFor(operation, ctx));
}

/** The query parameters every list accepts, for the reference under a list request. */
export const QUERY_PARAMETERS = [
  ["filter[status]", "eq.paid", "One filter per column: eq, neq, gt, gte, lt, lte, like, ilike, in, is"],
  ["sort", "-created_at", "Newest first; a minus sign means descending"],
  ["select", "id,title", "Only these columns"],
  ["per_page", "20", "Rows per page, up to 200"],
  ["page", "2", "Which page"],
  ["count", "true", "Fill total on every page"],
  ["q", "search words", "Full-text search where the table has it"],
];
