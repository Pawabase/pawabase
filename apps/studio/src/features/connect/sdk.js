/*
 * Using Pawabase from an app: pick where your code runs, the framework and the package manager, and get the install command,
 * the credentials file, the client and working code for the five things people do first. Pure functions, no React, so every
 * combination is tested.
 *
 * Two SDKs exist: `@pawabase/client` (JavaScript and TypeScript, in browsers, React Native and on servers) and `pawabase`
 * (Python). Everything else (Flutter, iOS, Android) uses the REST API, and says so.
 */
import { restCode, sampleRow } from "@/features/connect/rest";

export const PLATFORMS = [
  { id: "web", label: "Web", sub: "Apps in the browser", icon: "globe" },
  { id: "mobile", label: "Mobile", sub: "iOS, Android and cross-platform", icon: "phone" },
  { id: "server", label: "Server", sub: "APIs, jobs and scripts", icon: "server" },
];

export const TASKS = [
  { id: "read", label: "Read data", icon: "database" },
  { id: "write", label: "Write data", icon: "plus" },
  { id: "auth", label: "Sign in", icon: "users" },
  { id: "files", label: "Upload a file", icon: "storage" },
  { id: "realtime", label: "Live updates", icon: "realtime" },
];

const JS_MANAGERS = ["npm", "pnpm", "yarn", "bun"];
const PY_MANAGERS = ["pip", "uv", "poetry"];

export const MANAGERS = {
  npm: { label: "npm", logo: "npm", add: (p) => `npm install ${p}`, exec: "npx" },
  pnpm: { label: "pnpm", logo: "pnpm", add: (p) => `pnpm add ${p}`, exec: "pnpm exec" },
  yarn: { label: "Yarn", logo: "yarn", add: (p) => `yarn add ${p}`, exec: "yarn" },
  bun: { label: "Bun", logo: "bun", add: (p) => `bun add ${p}`, exec: "bunx" },
  pip: { label: "pip", logo: "pypi", add: (p) => `pip install ${p}` },
  uv: { label: "uv", logo: "uv", add: (p) => `uv add ${p}` },
  poetry: { label: "Poetry", logo: "poetry", add: (p) => `poetry add ${p}` },
  pub: { label: "pub", logo: "dart", add: (p) => `flutter pub add ${p}` },
  gradle: { label: "Gradle", logo: "gradle", add: (p) => p },
  builtin: { label: "Built in", add: () => "" },
};

/** `{ title: "Hello", price: 9.99 }` as JavaScript. */
const obj = (o) => `{ ${Object.entries(o).map(([k, v]) => `${/^[A-Za-z_$][\w$]*$/.test(k) ? k : JSON.stringify(k)}: ${JSON.stringify(v)}`).join(", ")} }`;
/** `title="Hello", price=9.99` as Python keyword arguments. */
const kwargs = (o) => Object.entries(o).map(([k, v]) => `${k}=${v === true ? "True" : v === false ? "False" : v === null ? "None" : JSON.stringify(v)}`).join(", ");
const ws = (ctx, key) => `${String(ctx.url || "").replace(/\/+$/, "").replace(/^http/, "ws")}/realtime/v1/socket?apikey=${key}&project=${ctx.project}${ctx.env ? `&environment=${ctx.env}` : ""}`;
const KEY = "pb_pk_your_key";
const SECRET = "pb_sk_your_key";

/** One file to create or edit: where it goes, what is in it, and (sometimes) a word about it. */
const file = (name, code, note) => ({ file: name, code, ...(note ? { note } : {}) });

function envLines(prefix, ctx, keyName = "KEY", keyValue = KEY) {
  return [`${prefix}URL=${ctx.url || "https://your-api.example.com"}`, `${prefix}PROJECT=${ctx.project || "YOUR_PROJECT_ID"}`, ...(ctx.env ? [`${prefix}ENV=${ctx.env}`] : []), `${prefix}${keyName}=${keyValue}`].join("\n");
}

/** A TypeScript client file: `expr(NAME)` reads a setting; `lead` and `trail` add imports and options. */
function tsClient({ expr, ctx, lead = "", trail = "", name = "pawabase", key = "KEY", comment = "a publishable key (pb_pk_…)" }) {
  return `import { createClient } from "@pawabase/client";\n${lead}\nexport const ${name} = createClient({\n  url: ${expr("URL")},\n  project: ${expr("PROJECT")},\n${ctx.env ? `  environment: ${expr("ENV")}, // optional: left out, the project's default\n` : ""}  apiKey: ${expr(key)}, // ${comment}\n${trail}});\n`;
}

// ── web ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

function reactTasks({ imp, directive = "", server = false }, { T, B, S }) {
  const head = (extra = "") => `${directive}${extra}import { pawabase } from "${imp}";\n`;
  return {
    read: server
      ? file("app/rows/page.tsx", `import { pawabase } from "${imp}";\n\nexport default async function Rows() {\n  const { data } = await pawabase.from("${T}").perPage(20);\n  return <ul>{data.map((row) => <li key={row.id}>{JSON.stringify(row)}</li>)}</ul>;\n}\n`, "A Server Component: it runs on the server, as a visitor with your publishable key.")
      : file("src/Rows.tsx", `import { useEffect, useState } from "react";\nimport { pawabase } from "${imp}";\n\nexport function Rows() {\n  const [rows, setRows] = useState<any[]>([]);\n\n  useEffect(() => {\n    pawabase.from("${T}").perPage(20).then((page) => setRows(page.data));\n  }, []);\n\n  return <ul>{rows.map((row) => <li key={row.id}>{JSON.stringify(row)}</li>)}</ul>;\n}\n`),
    write: file(server ? "app/AddRow.tsx" : "src/AddRow.tsx", `${head()}\nexport function AddRow() {\n  async function add() {\n    const row = await pawabase.from("${T}").create(${S});\n    console.log("created", row);\n  }\n  return <button onClick={add}>Add a row</button>;\n}\n`),
    auth: file(server ? "app/SignIn.tsx" : "src/SignIn.tsx", `${head('import { useState } from "react";\n')}\nexport function SignIn() {\n  const [email, setEmail] = useState("");\n  const [password, setPassword] = useState("");\n\n  async function submit(event: React.FormEvent) {\n    event.preventDefault();\n    const result = await pawabase.auth.signInWithPassword({ email, password });\n    if (result.status === "mfa_required") await result.verify(prompt("Your code") ?? "");\n  }\n\n  return (\n    <form onSubmit={submit}>\n      <input value={email} onChange={(e) => setEmail(e.target.value)} type="email" />\n      <input value={password} onChange={(e) => setPassword(e.target.value)} type="password" />\n      <button>Sign in</button>\n    </form>\n  );\n}\n`, "Sign-up is the same call: pawabase.auth.signUp({ email, password })."),
    files: file(server ? "app/UploadFile.tsx" : "src/UploadFile.tsx", `${head()}\nexport function UploadFile() {\n  async function pick(event: React.ChangeEvent<HTMLInputElement>) {\n    const picked = event.target.files?.[0];\n    if (!picked) return;\n    await pawabase.storage.from("${B}").upload(\`uploads/\${picked.name}\`, picked);\n  }\n  return <input type="file" onChange={pick} />;\n}\n`),
    realtime: file(server ? "app/Live.tsx" : "src/Live.tsx", `${head('import { useEffect, useState } from "react";\n')}\nexport function Live() {\n  const [messages, setMessages] = useState<unknown[]>([]);\n\n  useEffect(() => {\n    const channel = pawabase.realtime.channel("chat:lobby");\n    channel.on("message", (message) => setMessages((all) => [...all, message.payload]));\n    channel.subscribe();\n    return () => { channel.unsubscribe(); };\n  }, []);\n\n  return <ul>{messages.map((m, i) => <li key={i}>{JSON.stringify(m)}</li>)}</ul>;\n}\n`, 'Send with channel.send("message", { text: "hi" }). Everyone subscribed sees it.'),
  };
}

function vueTasks({ setup, imp }, { T, B, S }) {
  const top = (extra = "") => `<script setup lang="ts">\n${extra}${imp}${setup}`;
  return {
    read: file("src/Rows.vue", `${top('import { onMounted, ref } from "vue";\n')}\nconst rows = ref<any[]>([]);\nonMounted(async () => {\n  rows.value = (await pawabase.from("${T}").perPage(20)).data;\n});\n</script>\n\n<template>\n  <ul><li v-for="row in rows" :key="row.id">{{ row }}</li></ul>\n</template>\n`),
    write: file("src/AddRow.vue", `${top()}\nasync function add() {\n  const row = await pawabase.from("${T}").create(${S});\n  console.log("created", row);\n}\n</script>\n\n<template>\n  <button @click="add">Add a row</button>\n</template>\n`),
    auth: file("src/SignIn.vue", `${top('import { ref } from "vue";\n')}\nconst email = ref("");\nconst password = ref("");\n\nasync function submit() {\n  const result = await pawabase.auth.signInWithPassword({ email: email.value, password: password.value });\n  if (result.status === "mfa_required") await result.verify(prompt("Your code") ?? "");\n}\n</script>\n\n<template>\n  <form @submit.prevent="submit">\n    <input v-model="email" type="email" />\n    <input v-model="password" type="password" />\n    <button>Sign in</button>\n  </form>\n</template>\n`),
    files: file("src/UploadFile.vue", `${top()}\nasync function pick(event: Event) {\n  const picked = (event.target as HTMLInputElement).files?.[0];\n  if (picked) await pawabase.storage.from("${B}").upload(\`uploads/\${picked.name}\`, picked);\n}\n</script>\n\n<template>\n  <input type="file" @change="pick" />\n</template>\n`),
    realtime: file("src/Live.vue", `${top('import { onMounted, onUnmounted, ref } from "vue";\n')}\nconst messages = ref<unknown[]>([]);\nconst channel = pawabase.realtime.channel("chat:lobby");\n\nonMounted(() => {\n  channel.on("message", (message) => messages.value.push(message.payload));\n  channel.subscribe();\n});\nonUnmounted(() => { channel.unsubscribe(); });\n</script>\n\n<template>\n  <ul><li v-for="(m, i) in messages" :key="i">{{ m }}</li></ul>\n</template>\n`),
  };
}

function svelteTasks(_, { T, B, S }) {
  return {
    read: file("src/routes/rows/+page.svelte", `<script lang="ts">\n  import { onMount } from "svelte";\n  import { pawabase } from "$lib/pawabase";\n\n  let rows: any[] = [];\n  onMount(async () => {\n    rows = (await pawabase.from("${T}").perPage(20)).data;\n  });\n</script>\n\n{#each rows as row (row.id)}\n  <p>{JSON.stringify(row)}</p>\n{/each}\n`),
    write: file("src/routes/rows/AddRow.svelte", `<script lang="ts">\n  import { pawabase } from "$lib/pawabase";\n\n  async function add() {\n    const row = await pawabase.from("${T}").create(${S});\n    console.log("created", row);\n  }\n</script>\n\n<button on:click={add}>Add a row</button>\n`),
    auth: file("src/routes/sign-in/+page.svelte", `<script lang="ts">\n  import { pawabase } from "$lib/pawabase";\n\n  let email = "";\n  let password = "";\n\n  async function submit() {\n    const result = await pawabase.auth.signInWithPassword({ email, password });\n    if (result.status === "mfa_required") await result.verify(prompt("Your code") ?? "");\n  }\n</script>\n\n<form on:submit|preventDefault={submit}>\n  <input bind:value={email} type="email" />\n  <input bind:value={password} type="password" />\n  <button>Sign in</button>\n</form>\n`),
    files: file("src/routes/upload/+page.svelte", `<script lang="ts">\n  import { pawabase } from "$lib/pawabase";\n\n  async function pick(event: Event) {\n    const picked = (event.target as HTMLInputElement).files?.[0];\n    if (picked) await pawabase.storage.from("${B}").upload(\`uploads/\${picked.name}\`, picked);\n  }\n</script>\n\n<input type="file" on:change={pick} />\n`),
    realtime: file("src/routes/live/+page.svelte", `<script lang="ts">\n  import { onMount } from "svelte";\n  import { pawabase } from "$lib/pawabase";\n\n  let messages: unknown[] = [];\n  onMount(() => {\n    const channel = pawabase.realtime.channel("chat:lobby");\n    channel.on("message", (message) => (messages = [...messages, message.payload]));\n    channel.subscribe();\n    return () => { channel.unsubscribe(); };\n  });\n</script>\n\n{#each messages as message}\n  <p>{JSON.stringify(message)}</p>\n{/each}\n`),
  };
}

function angularTasks(_, { T, B, S }) {
  const comp = (name, selector, template, body, extra = "") => `import { Component${extra} } from "@angular/core";\nimport { PawabaseService } from "./pawabase.service";\n\n@Component({\n  selector: "${selector}",\n  standalone: true,\n  template: \`${template}\`,\n})\nexport class ${name} {\n  private readonly pawabase = inject(PawabaseService).client;\n${body}\n}\n`;
  return {
    read: file("src/app/rows.component.ts", `import { Component, OnInit, inject } from "@angular/core";\nimport { JsonPipe } from "@angular/common";\nimport { PawabaseService } from "./pawabase.service";\n\n@Component({\n  selector: "app-rows",\n  standalone: true,\n  imports: [JsonPipe],\n  template: \`<ul>@for (row of rows; track row.id) { <li>{{ row | json }}</li> }</ul>\`,\n})\nexport class RowsComponent implements OnInit {\n  private readonly pawabase = inject(PawabaseService).client;\n  rows: any[] = [];\n\n  async ngOnInit() {\n    this.rows = (await this.pawabase.from("${T}").perPage(20)).data;\n  }\n}\n`),
    write: file("src/app/add-row.component.ts", comp("AddRowComponent", "app-add-row", '<button (click)="add()">Add a row</button>', `\n  async add() {\n    const row = await this.pawabase.from("${T}").create(${S});\n    console.log("created", row);\n  }`, ", inject")),
    auth: file("src/app/sign-in.component.ts", comp("SignInComponent", "app-sign-in", '<form (submit)="submit($event)"><input name="email" type="email" /><input name="password" type="password" /><button>Sign in</button></form>', `\n  async submit(event: Event) {\n    event.preventDefault();\n    const form = event.target as HTMLFormElement;\n    const [email, password] = Array.from(form.elements).map((el) => (el as HTMLInputElement).value);\n    const result = await this.pawabase.auth.signInWithPassword({ email, password });\n    if (result.status === "mfa_required") await result.verify(prompt("Your code") ?? "");\n  }`, ", inject")),
    files: file("src/app/upload-file.component.ts", comp("UploadFileComponent", "app-upload-file", '<input type="file" (change)="pick($event)" />', `\n  async pick(event: Event) {\n    const picked = (event.target as HTMLInputElement).files?.[0];\n    if (picked) await this.pawabase.storage.from("${B}").upload(\`uploads/\${picked.name}\`, picked);\n  }`, ", inject")),
    realtime: file("src/app/live.component.ts", `import { Component, OnDestroy, OnInit, inject } from "@angular/core";\nimport { JsonPipe } from "@angular/common";\nimport { PawabaseService } from "./pawabase.service";\n\n@Component({\n  selector: "app-live",\n  standalone: true,\n  imports: [JsonPipe],\n  template: \`<ul>@for (m of messages; track $index) { <li>{{ m | json }}</li> }</ul>\`,\n})\nexport class LiveComponent implements OnInit, OnDestroy {\n  private readonly channel = inject(PawabaseService).client.realtime.channel("chat:lobby");\n  messages: unknown[] = [];\n\n  ngOnInit() {\n    this.channel.on("message", (message) => this.messages.push(message.payload));\n    this.channel.subscribe();\n  }\n  ngOnDestroy() {\n    this.channel.unsubscribe();\n  }\n}\n`),
  };
}

function astroTasks(_, { T, B, S }) {
  const page = (script, body = "") => `---\n---\n${body}<script>\n${script}</script>\n`;
  return {
    read: file("src/pages/rows.astro", `---\nimport { pawabase } from "../lib/pawabase";\nconst { data: rows } = await pawabase.from("${T}").perPage(20);\n---\n\n<ul>{rows.map((row) => <li>{JSON.stringify(row)}</li>)}</ul>\n`, "Runs at build or request time on the server, as a visitor with your publishable key."),
    write: file("src/pages/add.astro", page(`  import { pawabase } from "../lib/pawabase";\n\n  document.querySelector("#add")?.addEventListener("click", async () => {\n    const row = await pawabase.from("${T}").create(${S});\n    console.log("created", row);\n  });\n`, '<button id="add">Add a row</button>\n')),
    auth: file("src/pages/sign-in.astro", page(`  import { pawabase } from "../lib/pawabase";\n\n  document.querySelector("form")?.addEventListener("submit", async (event) => {\n    event.preventDefault();\n    const form = new FormData(event.target as HTMLFormElement);\n    const result = await pawabase.auth.signInWithPassword({ email: String(form.get("email")), password: String(form.get("password")) });\n    if (result.status === "mfa_required") await result.verify(prompt("Your code") ?? "");\n  });\n`, '<form>\n  <input name="email" type="email" />\n  <input name="password" type="password" />\n  <button>Sign in</button>\n</form>\n')),
    files: file("src/pages/upload.astro", page(`  import { pawabase } from "../lib/pawabase";\n\n  document.querySelector("input")?.addEventListener("change", async (event) => {\n    const picked = (event.target as HTMLInputElement).files?.[0];\n    if (picked) await pawabase.storage.from("${B}").upload(\`uploads/\${picked.name}\`, picked);\n  });\n`, '<input type="file" />\n')),
    realtime: file("src/pages/live.astro", page(`  import { pawabase } from "../lib/pawabase";\n\n  const list = document.querySelector("#messages")!;\n  const channel = pawabase.realtime.channel("chat:lobby");\n  channel.on("message", (message) => {\n    list.insertAdjacentHTML("beforeend", \`<li>\${JSON.stringify(message.payload)}</li>\`);\n  });\n  channel.subscribe();\n`, '<ul id="messages"></ul>\n')),
  };
}

function vanillaTasks(_, { T, B, S }) {
  return {
    read: file("app.js", `import { pawabase } from "./pawabase.js";\n\nconst { data } = await pawabase.from("${T}").perPage(20);\nconsole.log(data);\n`),
    write: file("app.js", `import { pawabase } from "./pawabase.js";\n\nconst row = await pawabase.from("${T}").create(${S});\nconsole.log("created", row);\n`),
    auth: file("app.js", `import { pawabase } from "./pawabase.js";\n\nconst result = await pawabase.auth.signInWithPassword({ email: "ada@example.com", password: "a-long-password" });\nif (result.status === "mfa_required") await result.verify(prompt("Your code"));\n\npawabase.auth.onAuthStateChange((event, session) => console.log(event, session?.user.email));\n`),
    files: file("app.js", `import { pawabase } from "./pawabase.js";\n\ndocument.querySelector("input[type=file]").addEventListener("change", async (event) => {\n  const picked = event.target.files[0];\n  await pawabase.storage.from("${B}").upload(\`uploads/\${picked.name}\`, picked);\n});\n`),
    realtime: file("app.js", `import { pawabase } from "./pawabase.js";\n\nconst channel = pawabase.realtime.channel("chat:lobby");\nchannel.on("message", (message) => console.log(message.payload));\nawait channel.subscribe();\nawait channel.send("message", { text: "hello" });\n`),
  };
}

// ── mobile ────────────────────────────────────────────────────────────────────────────────────────────────────────────

function nativeTasks(_, { T, B, S }) {
  return {
    read: file("app/rows.tsx", `import { useEffect, useState } from "react";\nimport { FlatList, Text } from "react-native";\nimport { pawabase } from "../lib/pawabase";\n\nexport default function Rows() {\n  const [rows, setRows] = useState<any[]>([]);\n\n  useEffect(() => {\n    pawabase.from("${T}").perPage(20).then((page) => setRows(page.data));\n  }, []);\n\n  return <FlatList data={rows} keyExtractor={(row) => String(row.id)} renderItem={({ item }) => <Text>{JSON.stringify(item)}</Text>} />;\n}\n`),
    write: file("app/add-row.tsx", `import { Button } from "react-native";\nimport { pawabase } from "../lib/pawabase";\n\nexport default function AddRow() {\n  async function add() {\n    const row = await pawabase.from("${T}").create(${S});\n    console.log("created", row);\n  }\n  return <Button title="Add a row" onPress={add} />;\n}\n`),
    auth: file("app/sign-in.tsx", `import { useState } from "react";\nimport { Button, TextInput, View } from "react-native";\nimport { pawabase } from "../lib/pawabase";\n\nexport default function SignIn() {\n  const [email, setEmail] = useState("");\n  const [password, setPassword] = useState("");\n\n  async function submit() {\n    const result = await pawabase.auth.signInWithPassword({ email, password });\n    if (result.status === "mfa_required") console.log("ask for the code, then result.verify(code)");\n  }\n\n  return (\n    <View>\n      <TextInput value={email} onChangeText={setEmail} autoCapitalize="none" keyboardType="email-address" />\n      <TextInput value={password} onChangeText={setPassword} secureTextEntry />\n      <Button title="Sign in" onPress={submit} />\n    </View>\n  );\n}\n`, "The session is kept in AsyncStorage, so people stay signed in."),
    files: file("app/upload.tsx", `import * as ImagePicker from "expo-image-picker";\nimport { Button } from "react-native";\nimport { pawabase } from "../lib/pawabase";\n\nexport default function Upload() {\n  async function pick() {\n    const result = await ImagePicker.launchImageLibraryAsync();\n    if (result.canceled) return;\n    const blob = await (await fetch(result.assets[0].uri)).blob();\n    await pawabase.storage.from("${B}").upload("photo.jpg", blob, { contentType: "image/jpeg" });\n  }\n  return <Button title="Choose a photo" onPress={pick} />;\n}\n`, "Needs expo-image-picker: npx expo install expo-image-picker"),
    realtime: file("app/live.tsx", `import { useEffect, useState } from "react";\nimport { Text, View } from "react-native";\nimport { pawabase } from "../lib/pawabase";\n\nexport default function Live() {\n  const [messages, setMessages] = useState<unknown[]>([]);\n\n  useEffect(() => {\n    const channel = pawabase.realtime.channel("chat:lobby");\n    channel.on("message", (message) => setMessages((all) => [...all, message.payload]));\n    channel.subscribe();\n    return () => { channel.unsubscribe(); };\n  }, []);\n\n  return <View>{messages.map((m, i) => <Text key={i}>{JSON.stringify(m)}</Text>)}</View>;\n}\n`),
  };
}

/** Flutter, iOS and Android have no SDK yet: the same REST calls, written in the platform's own language. */
function restTasks(language, wsCode) {
  return (ctx, { B }) => ({
    read: file(`List rows (${language})`, restCode("list", language, ctx)),
    write: file(`Create a row (${language})`, restCode("create", language, ctx)),
    auth: file(`Sign in (${language})`, restCode("signin", language, ctx), "Keep the access_token it returns, and send it as Authorization: Bearer on later calls."),
    files: file(`Upload (${language})`, restCode("upload", language, { ...ctx, bucket: B })),
    realtime: file(`Live updates (${language})`, wsCode(ctx), "Realtime is one WebSocket. Send a subscribe frame, then read messages as they arrive."),
  });
}

const DART_WS = (ctx) => `import 'dart:convert';\nimport 'dart:io';\n\nFuture<void> listen() async {\n  final socket = await WebSocket.connect(\n    '${ws(ctx, KEY)}',\n  );\n  socket.listen((frame) => print(jsonDecode(frame as String)));\n  socket.add(jsonEncode({'type': 'subscribe', 'channel': 'chat:lobby', 'ref': '1'}));\n}\n`;
const SWIFT_WS = (ctx) => `import Foundation\n\nlet task = URLSession.shared.webSocketTask(with: URL(string: "${ws(ctx, KEY)}")!)\ntask.resume()\ntask.send(.string(#"{"type":"subscribe","channel":"chat:lobby","ref":"1"}"#)) { _ in }\n\nfunc receive() {\n    task.receive { result in\n        if case .success(.string(let text)) = result { print(text) }\n        receive()\n    }\n}\nreceive()\n`;
const KOTLIN_WS = (ctx) => `import okhttp3.OkHttpClient\nimport okhttp3.Request\nimport okhttp3.WebSocket\nimport okhttp3.WebSocketListener\n\nval client = OkHttpClient()\nval request = Request.Builder().url("${ws(ctx, KEY)}").build()\n\nclient.newWebSocket(request, object : WebSocketListener() {\n    override fun onOpen(webSocket: WebSocket, response: okhttp3.Response) {\n        webSocket.send("""{"type":"subscribe","channel":"chat:lobby","ref":"1"}""")\n    }\n\n    override fun onMessage(webSocket: WebSocket, text: String) {\n        println(text)\n    }\n})\n`;

// ── servers ───────────────────────────────────────────────────────────────────────────────────────────────────────────

function nodeTasks({ express = false }, { T, B, S }) {
  const f = express ? "src/server.ts" : "src/index.ts";
  const wrap = (names, body, extra = "") => (express
    ? `import express from "express";\nimport { ${names} } from "./pawabase";\n\nconst app = express();\napp.use(express.json());\n\n${body}\n\napp.listen(3000);\n`
    : `${extra}import { ${names} } from "./pawabase";\n\n${body}\n`);
  return {
    read: file(f, wrap("admin", express ? `app.get("/rows", async (_req, res) => {\n  const { data } = await admin.from("${T}").perPage(20);\n  res.json(data);\n});` : `const { data } = await admin.from("${T}").perPage(20);\nconsole.log(data);`), "A secret key acts as the whole project and skips your access rules. Keep it on the server."),
    write: file(f, wrap("admin", express ? `app.post("/rows", async (_req, res) => {\n  const row = await admin.from("${T}").create(${S});\n  res.status(201).json(row);\n});` : `const row = await admin.from("${T}").create(${S});\nconsole.log("created", row);`)),
    auth: file(f, wrap("pawabaseFor", express ? `// Act as the person who made the request, so your access rules apply to them\napp.get("/my-rows", async (req, res) => {\n  const token = req.headers.authorization?.replace("Bearer ", "");\n  const { data } = await pawabaseFor(token).from("${T}");\n  res.json(data);\n});` : `// Act as one person: sign in with a publishable key, then use their session\nconst user = pawabaseFor();\nawait user.auth.signInWithPassword({ email: "ada@example.com", password: "a-long-password" });\nconst { data } = await user.from("${T}");\nconsole.log(data);`), "With accessToken set the client keeps no session, so make one per request."),
    files: file(f, wrap("admin", express ? `app.post("/upload", express.raw({ type: "*/*", limit: "10mb" }), async (req, res) => {\n  const stored = await admin.storage.from("${B}").upload("uploads/report.pdf", req.body, { contentType: "application/pdf" });\n  res.json(stored);\n});` : `const bytes = await readFile("report.pdf");\nawait admin.storage.from("${B}").upload("uploads/report.pdf", bytes, { contentType: "application/pdf" });`, 'import { readFile } from "node:fs/promises";\n')),
    realtime: file(f, wrap("admin", express ? `app.post("/announce", async (_req, res) => {\n  // Publish to everyone subscribed to the channel\n  await admin.realtime.publish("chat:lobby", "message", { text: "Hello from the server" });\n  res.sendStatus(204);\n});` : `// Publish to everyone subscribed to the channel\nawait admin.realtime.publish("chat:lobby", "message", { text: "Hello from the server" });`), "Servers publish over HTTP; apps and other servers subscribe over a WebSocket."),
  };
}

function pythonTasks({ fastapi = false }, { T, B, S }) {
  const f = fastapi ? "app/main.py" : "main.py";
  const head = (names, fast = "FastAPI") => (fastapi ? `from fastapi import ${fast}\nfrom .pawabase import ${names}\n\napp = FastAPI()\n\n` : `from pawabase_client import ${names}\n\n`);
  const row = kwargs(JSON.parse(S));
  return {
    read: file(f, `${head("admin")}${fastapi ? `@app.get("/rows")\ndef rows():\n    return admin.from_("${T}").per_page(20).execute().data\n` : `rows = admin.from_("${T}").per_page(20).execute().data\nprint(rows)\n`}`, "A secret key acts as the whole project and skips your access rules. Keep it on the server."),
    write: file(f, `${head("admin")}${fastapi ? `@app.post("/rows", status_code=201)\ndef add_row():\n    return admin.from_("${T}").create(${row})\n` : `row = admin.from_("${T}").create(${row})\nprint(row)\n`}`),
    auth: file(f, fastapi ? `${head("as_user", "Depends, FastAPI")}# Act as the person who made the request, so your access rules apply to them\n@app.get("/my-rows")\ndef my_rows(user=Depends(as_user)):\n    return user.from_("${T}").execute().data\n` : `${head("user_client")}user = user_client()\nuser.auth.sign_in_with_password(email="ada@example.com", password="a-long-password")\nprint(user.from_("${T}").execute().data)\n`, "as_user makes a view of the client for one request: people never share credentials."),
    files: file(f, fastapi ? `${head("admin", "FastAPI, UploadFile")}@app.post("/upload")\nasync def upload(file: UploadFile):\n    return admin.storage.from_("${B}").upload(f"uploads/{file.filename}", await file.read(), content_type=file.content_type)\n` : `${head("admin")}with open("report.pdf", "rb") as handle:\n    admin.storage.from_("${B}").upload("uploads/report.pdf", handle, content_type="application/pdf")\n`),
    realtime: file(f, `import asyncio\nimport os\n\nfrom pawabase import AsyncPawabase\n\n\nasync def main():\n    async with AsyncPawabase(\n        os.environ["PAWABASE_URL"],\n        os.environ["PAWABASE_PUBLISHABLE_KEY"],\n        project=os.environ["PAWABASE_PROJECT"],\n    ) as pb:\n        room = pb.realtime.channel("chat:lobby")\n        room.on("message", lambda message: print(message["payload"]))\n        await room.subscribe()\n        await room.send("message", {"text": "hello"})\n        await asyncio.sleep(30)\n\n\nasyncio.run(main())\n`, 'Live channels need the realtime extra: pip install "pawabase[realtime]".'),
  };
}

// ── the frameworks ────────────────────────────────────────────────────────────────────────────────────────────────────

const viteExpr = (n) => `import.meta.env.VITE_PAWABASE_${n}`;

export const FRAMEWORKS = [
  {
    id: "react", label: "React", mark: "Re", logo: "react", platform: "web", sdk: "js", managers: JS_MANAGERS, ts: true,
    setup: (ctx) => ({ files: [file(".env", envLines("VITE_PAWABASE_", ctx)), file("src/pawabase.ts", tsClient({ ctx, expr: viteExpr }))] }),
    tasks: (ctx, v) => reactTasks({ imp: "./pawabase" }, v),
  },
  {
    id: "next", label: "Next.js", mark: "Nx", logo: "next", platform: "web", sdk: "js", managers: JS_MANAGERS, ts: true,
    setup: (ctx) => ({ files: [file(".env.local", envLines("NEXT_PUBLIC_PAWABASE_", ctx)), file("lib/pawabase.ts", tsClient({ ctx, expr: (n) => `process.env.NEXT_PUBLIC_PAWABASE_${n}!` }))] }),
    tasks: (ctx, v) => reactTasks({ imp: "@/lib/pawabase", directive: '"use client";\n\n', server: true }, v),
    note: "Reads run in Server Components; forms and live updates are Client Components.",
  },
  {
    id: "vue", label: "Vue", mark: "Vu", logo: "vue", platform: "web", sdk: "js", managers: JS_MANAGERS, ts: true,
    setup: (ctx) => ({ files: [file(".env", envLines("VITE_PAWABASE_", ctx)), file("src/pawabase.ts", tsClient({ ctx, expr: viteExpr }))] }),
    tasks: (ctx, v) => vueTasks({ imp: 'import { pawabase } from "./pawabase";\n', setup: "" }, v),
  },
  {
    id: "nuxt", label: "Nuxt", mark: "Nu", logo: "nuxt", platform: "web", sdk: "js", managers: JS_MANAGERS, ts: true,
    setup: (ctx) => ({
      files: [
        file(".env", envLines("NUXT_PUBLIC_PAWABASE_", ctx)),
        file("nuxt.config.ts", `export default defineNuxtConfig({\n  runtimeConfig: {\n    public: {\n      // Filled from the NUXT_PUBLIC_PAWABASE_* settings in .env\n      pawabaseUrl: "",\n      pawabaseProject: "",\n${ctx.env ? '      pawabaseEnv: "",\n' : ""}      pawabaseKey: "",\n    },\n  },\n});\n`),
        file("composables/usePawabase.ts", `import { createClient } from "@pawabase/client";\n\nlet client: ReturnType<typeof createClient> | undefined;\n\nexport function usePawabase() {\n  const { public: config } = useRuntimeConfig();\n  client ??= createClient({\n    url: config.pawabaseUrl as string,\n    project: config.pawabaseProject as string,\n${ctx.env ? "    environment: config.pawabaseEnv as string, // optional: left out, the project's default\n" : ""}    apiKey: config.pawabaseKey as string, // a publishable key (pb_pk_…)\n  });\n  return client;\n}\n`),
      ],
    }),
    tasks: (ctx, v) => vueTasks({ imp: "", setup: "const pawabase = usePawabase();\n" }, v),
    note: "usePawabase() is auto-imported in every component.",
  },
  {
    id: "svelte", label: "SvelteKit", mark: "Sv", logo: "svelte", platform: "web", sdk: "js", managers: JS_MANAGERS, ts: true,
    setup: (ctx) => ({
      files: [
        file(".env", envLines("PUBLIC_PAWABASE_", ctx)),
        file("src/lib/pawabase.ts", tsClient({ ctx, expr: (n) => `PUBLIC_PAWABASE_${n}`, lead: `import { PUBLIC_PAWABASE_URL, PUBLIC_PAWABASE_PROJECT, ${ctx.env ? "PUBLIC_PAWABASE_ENV, " : ""}PUBLIC_PAWABASE_KEY } from "$env/static/public";\n` })),
      ],
    }),
    tasks: (ctx, v) => svelteTasks(ctx, v),
  },
  {
    id: "angular", label: "Angular", mark: "Ng", logo: "angular", platform: "web", sdk: "js", managers: JS_MANAGERS, ts: true,
    setup: (ctx) => ({
      files: [
        file("src/environments/environment.ts", `export const environment = {\n  pawabaseUrl: "${ctx.url || "https://your-api.example.com"}",\n  pawabaseProject: "${ctx.project || "YOUR_PROJECT_ID"}",\n${ctx.env ? `  pawabaseEnv: "${ctx.env}",\n` : ""}  pawabaseKey: "${KEY}", // a publishable key\n};\n`, "No environments folder yet? Run: ng generate environments"),
        file("src/app/pawabase.service.ts", `import { Injectable } from "@angular/core";\nimport { createClient } from "@pawabase/client";\nimport { environment } from "../environments/environment";\n\n@Injectable({ providedIn: "root" })\nexport class PawabaseService {\n  readonly client = createClient({\n    url: environment.pawabaseUrl,\n    project: environment.pawabaseProject,\n${ctx.env ? "    environment: environment.pawabaseEnv, // optional: left out, the project's default\n" : ""}    apiKey: environment.pawabaseKey,\n  });\n}\n`),
      ],
    }),
    tasks: (ctx, v) => angularTasks(ctx, v),
  },
  {
    id: "astro", label: "Astro", mark: "As", logo: "astro", platform: "web", sdk: "js", managers: JS_MANAGERS, ts: true,
    setup: (ctx) => ({ files: [file(".env", envLines("PUBLIC_PAWABASE_", ctx)), file("src/lib/pawabase.ts", tsClient({ ctx, expr: (n) => `import.meta.env.PUBLIC_PAWABASE_${n}` }))] }),
    tasks: (ctx, v) => astroTasks(ctx, v),
  },
  {
    id: "javascript", label: "JavaScript", mark: "JS", logo: "javascript", platform: "web", sdk: "js", managers: JS_MANAGERS, ts: false,
    setup: (ctx) => ({ files: [file("pawabase.js", `import { createClient } from "@pawabase/client";\n\nexport const pawabase = createClient({\n  url: "${ctx.url || "https://your-api.example.com"}",\n  project: "${ctx.project || "YOUR_PROJECT_ID"}",\n${ctx.env ? `  environment: "${ctx.env}", // optional: left out, the project's default\n` : ""}  apiKey: "${KEY}", // a publishable key (pb_pk_…)\n});\n`, "Use a bundler (Vite, esbuild, Parcel…) so the import resolves. In a bigger app, read these from environment variables.")] }),
    tasks: (ctx, v) => vanillaTasks(ctx, v),
  },
  {
    id: "expo", label: "React Native", mark: "Rn", logo: "react", platform: "mobile", sdk: "js", managers: JS_MANAGERS, ts: true, extraInstall: () => "npx expo install @react-native-async-storage/async-storage",
    setup: (ctx) => ({
      files: [
        file(".env", envLines("EXPO_PUBLIC_PAWABASE_", ctx)),
        file("lib/pawabase.ts", tsClient({ ctx, expr: (n) => `process.env.EXPO_PUBLIC_PAWABASE_${n}!`, lead: 'import AsyncStorage from "@react-native-async-storage/async-storage";\n', trail: "  auth: { storage: AsyncStorage, detectSessionInUrl: false }, // keep people signed in between launches\n" })),
      ],
    }),
    tasks: (ctx, v) => nativeTasks(ctx, v),
    note: "Works in Expo and in bare React Native.",
  },
  {
    id: "flutter", label: "Flutter", mark: "Fl", logo: "flutter", platform: "mobile", sdk: "rest", lang: "dart", managers: ["pub"],
    setup: (ctx) => ({ files: [file("lib/pawabase_config.dart", `const pawabaseUrl = '${ctx.url || "https://your-api.example.com"}';\nconst pawabaseProject = '${ctx.project || "YOUR_PROJECT_ID"}';\n${ctx.env ? `const pawabaseEnv = '${ctx.env}';\n` : ""}const pawabaseKey = '${KEY}'; // a publishable key (pb_pk_…)\n`)] }),
    tasks: restTasks("dart", DART_WS),
    note: "There is no Flutter SDK yet. These are the REST calls, written in Dart.",
  },
  {
    id: "ios", label: "iOS (Swift)", mark: "Sw", logo: "apple", platform: "mobile", sdk: "rest", lang: "swift", managers: ["builtin"],
    setup: (ctx) => ({ files: [file("PawabaseConfig.swift", `enum PawabaseConfig {\n    static let url = "${ctx.url || "https://your-api.example.com"}"\n    static let project = "${ctx.project || "YOUR_PROJECT_ID"}"\n${ctx.env ? `    static let environment = "${ctx.env}"\n` : ""}    static let key = "${KEY}" // a publishable key (pb_pk_…)\n}\n`)] }),
    tasks: restTasks("swift", SWIFT_WS),
    note: "There is no Swift SDK yet. These are the REST calls, written with URLSession.",
  },
  {
    id: "android", label: "Android (Kotlin)", mark: "Kt", logo: "android", platform: "mobile", sdk: "rest", lang: "kotlin", managers: ["gradle"],
    setup: (ctx) => ({ files: [file("PawabaseConfig.kt", `object PawabaseConfig {\n    const val URL = "${ctx.url || "https://your-api.example.com"}"\n    const val PROJECT = "${ctx.project || "YOUR_PROJECT_ID"}"\n${ctx.env ? `    const val ENVIRONMENT = "${ctx.env}"\n` : ""}    const val KEY = "${KEY}" // a publishable key (pb_pk_…)\n}\n`)] }),
    tasks: restTasks("kotlin", KOTLIN_WS),
    note: "There is no Kotlin SDK yet. These are the REST calls, written with OkHttp. Add the INTERNET permission to your manifest.",
  },
  {
    id: "node", label: "Node.js", mark: "No", logo: "node", platform: "server", sdk: "js", managers: JS_MANAGERS, ts: true,
    setup: (ctx) => ({
      files: [
        file(".env", `PAWABASE_URL=${ctx.url || "https://your-api.example.com"}\nPAWABASE_PROJECT=${ctx.project || "YOUR_PROJECT_ID"}\n${ctx.env ? `PAWABASE_ENV=${ctx.env}\n` : ""}PAWABASE_SECRET_KEY=${SECRET}\nPAWABASE_PUBLISHABLE_KEY=${KEY}`, "Never commit this file. The secret key is for servers only."),
        file("src/pawabase.ts", nodeClient(ctx)),
      ],
    }),
    tasks: (ctx, v) => nodeTasks({}, v),
    note: "Run with node --env-file=.env (Node 20.6+). Bun loads .env on its own.",
  },
  {
    id: "express", label: "Express", mark: "Ex", logo: "express", platform: "server", sdk: "js", managers: JS_MANAGERS, ts: true,
    setup: (ctx) => ({
      files: [
        file(".env", `PAWABASE_URL=${ctx.url || "https://your-api.example.com"}\nPAWABASE_PROJECT=${ctx.project || "YOUR_PROJECT_ID"}\n${ctx.env ? `PAWABASE_ENV=${ctx.env}\n` : ""}PAWABASE_SECRET_KEY=${SECRET}\nPAWABASE_PUBLISHABLE_KEY=${KEY}`, "Never commit this file. The secret key is for servers only."),
        file("src/pawabase.ts", nodeClient(ctx)),
      ],
    }),
    tasks: (ctx, v) => nodeTasks({ express: true }, v),
  },
  {
    id: "python", label: "Python", mark: "Py", logo: "python", platform: "server", sdk: "python", managers: PY_MANAGERS,
    setup: (ctx) => ({
      files: [
        file(".env", `PAWABASE_URL=${ctx.url || "https://your-api.example.com"}\nPAWABASE_PROJECT=${ctx.project || "YOUR_PROJECT_ID"}\n${ctx.env ? `PAWABASE_ENV=${ctx.env}\n` : ""}PAWABASE_SECRET_KEY=${SECRET}\nPAWABASE_PUBLISHABLE_KEY=${KEY}`, "Never commit this file. The secret key is for servers only."),
        file("pawabase_client.py", pyClient(ctx, false)),
      ],
    }),
    tasks: (ctx, v) => pythonTasks({}, v),
    note: "Every method also has an async twin: AsyncPawabase.",
  },
  {
    id: "fastapi", label: "FastAPI", mark: "Fa", logo: "fastapi", platform: "server", sdk: "python", managers: PY_MANAGERS,
    setup: (ctx) => ({
      files: [
        file(".env", `PAWABASE_URL=${ctx.url || "https://your-api.example.com"}\nPAWABASE_PROJECT=${ctx.project || "YOUR_PROJECT_ID"}\n${ctx.env ? `PAWABASE_ENV=${ctx.env}\n` : ""}PAWABASE_SECRET_KEY=${SECRET}\nPAWABASE_PUBLISHABLE_KEY=${KEY}`, "Never commit this file. The secret key is for servers only."),
        file("app/pawabase.py", pyClient(ctx, true)),
      ],
    }),
    tasks: (ctx, v) => pythonTasks({ fastapi: true }, v),
  },
];

function nodeClient(ctx) {
  const env = ctx.env ? "  environment: process.env.PAWABASE_ENV,\n" : "";
  return `import { createClient } from "@pawabase/client";\n\nconst base = {\n  url: process.env.PAWABASE_URL!,\n  project: process.env.PAWABASE_PROJECT!,\n${env}};\n\n// A secret key acts as the whole project and bypasses your access rules. Servers only.\nexport const admin = createClient({ ...base, apiKey: process.env.PAWABASE_SECRET_KEY! });\n\n// A client for one person: your access rules apply to them. Make one per request.\nexport const pawabaseFor = (accessToken?: string) =>\n  createClient({ ...base, apiKey: process.env.PAWABASE_PUBLISHABLE_KEY!, accessToken, auth: { persistSession: false } });\n`;
}

function pyClient(ctx, fastapi) {
  const env = ctx.env ? `    environment=os.environ.get("PAWABASE_ENV"),\n` : "";
  const common = `import os\n\n${fastapi ? "from fastapi import Header\n" : ""}from pawabase import Pawabase\n\nURL = os.environ["PAWABASE_URL"]\nPROJECT = os.environ["PAWABASE_PROJECT"]\n\n# A secret key acts as the whole project and bypasses your access rules. Servers only.\nadmin = Pawabase(\n    URL,\n    os.environ["PAWABASE_SECRET_KEY"],\n    project=PROJECT,\n${env})\n\n# A publishable key: your access rules apply to whoever is signed in\n_public = Pawabase(\n    URL,\n    os.environ["PAWABASE_PUBLISHABLE_KEY"],\n    project=PROJECT,\n${env})\n`;
  return fastapi
    ? `${common}\n\ndef as_user(authorization: str = Header(...)):\n    """A view of the client that acts as the person who made this request."""\n    return _public.as_user(authorization.removeprefix("Bearer "))\n`
    : `${common}\n\ndef user_client():\n    """A client for one person: sign in on it, and your access rules apply to them."""\n    return Pawabase(URL, os.environ["PAWABASE_PUBLISHABLE_KEY"], project=PROJECT${ctx.env ? ', environment=os.environ.get("PAWABASE_ENV")' : ""})\n`;
}

// ── putting it together ───────────────────────────────────────────────────────────────────────────────────────────────

export const frameworksOf = (platform) => FRAMEWORKS.filter((f) => f.platform === platform);
export const frameworkById = (id) => FRAMEWORKS.find((f) => f.id === id) || FRAMEWORKS[0];

/** The install command(s) for a framework with a package manager. */
export function installFor(framework, manager) {
  const m = MANAGERS[manager] || MANAGERS[framework.managers[0]];
  if (framework.sdk === "js") return [m.add("@pawabase/client"), framework.extraInstall?.(manager)].filter(Boolean).join("\n");
  if (framework.sdk === "python") return [m.add("pawabase"), "# for live channels (WebSocket), add the realtime extra:", m.add('"pawabase[realtime]"')].join("\n");
  if (framework.id === "flutter") return m.add("http");
  if (framework.id === "android") return 'implementation("com.squareup.okhttp3:okhttp:4.12.0") // build.gradle.kts';
  return "";
}

/** Generate TypeScript types for the tables, so `from("orders")` knows its columns. */
export function typesFor(framework, manager, ctx) {
  if (!framework.ts) return null;
  const run = (MANAGERS[manager] || MANAGERS.npm).exec || "npx";
  return `${run} pawabase-types \\\n  --url ${ctx.url || "https://your-api.example.com"} \\\n  --project ${ctx.project || "YOUR_PROJECT_ID"} \\\n${ctx.fullEnv ? `  --env ${ctx.fullEnv} \\\n` : ""}  --api-key $PAWABASE_KEY \\\n  --out src/database.types.ts\n\n# then: createClient<Database>({ … })`;
}

/**
 * Everything for one choice: the install command, the credentials and client files, and the working code for each task.
 * ctx: `{ url, project, env, fullEnv, table, fields, bucket }`.
 */
export function guide(frameworkId, manager, ctx) {
  const framework = frameworkById(frameworkId);
  const values = { T: ctx.table || "posts", B: ctx.bucket || "avatars", S: obj(sampleRow(ctx.fields)) };
  // Python's task builders read the sample as JSON; give them a JSON string instead of the JavaScript literal.
  const pyValues = { ...values, S: JSON.stringify(sampleRow(ctx.fields)) };
  const setup = framework.setup(ctx);
  const tasks = framework.tasks(ctx, framework.sdk === "python" ? pyValues : values);
  return {
    framework,
    install: installFor(framework, manager),
    files: setup.files,
    tasks,
    types: typesFor(framework, manager, ctx),
    note: framework.note || "",
  };
}

/** The prompt that makes a coding assistant add Pawabase to a project, with this environment's details in it. */
export function promptFor({ framework, ctx, wants }) {
  const lines = [
    "Read https://pawabase.com/SKILL.md and follow it to add Pawabase as the backend for this project.",
    "",
    "Connect to this environment:",
    `- API address: ${ctx.url || "https://your-api.example.com"}`,
    `- Project ID: ${ctx.project || "YOUR_PROJECT_ID"}`,
    ...(ctx.env ? [`- Environment: ${ctx.env}`] : []),
    `- This is a ${framework.label} app (${framework.platform}).`,
    "",
    "Ask me for the API key when you need it. Put it in an environment file, never in code, and never commit it.",
  ];
  const jobs = {
    client: "set up the client and read the settings from environment variables",
    tables: "design the tables this app needs, with access rules, and use them from the code",
    auth: "add sign-up and sign-in",
    files: "add file uploads with a bucket and access rules",
    realtime: "add live updates over a channel",
  };
  const chosen = Object.entries(jobs).filter(([id]) => wants.includes(id)).map(([, text]) => text);
  if (chosen.length) lines.push("", "Please:", ...chosen.map((text, i) => `${i + 1}. ${text}`));
  lines.push("", "Look at the code first, keep the app running after each step, and prove each part works with a real request.");
  return lines.join("\n");
}

export const PROMPT_JOBS = [
  ["client", "Client and settings"],
  ["tables", "Tables and access rules"],
  ["auth", "Sign-up and sign-in"],
  ["files", "File uploads"],
  ["realtime", "Live updates"],
];
