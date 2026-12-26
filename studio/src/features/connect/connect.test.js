import { describe, expect, it } from "vitest";
import { LANGUAGES, OPERATIONS, requestFor, restCode, sampleRow } from "@/features/connect/rest";
import { FRAMEWORKS, MANAGERS, PLATFORMS, TASKS, guide, installFor, promptFor, typesFor } from "@/features/connect/sdk";

const ctx = {
  url: "https://api.acme.test/",
  project: "01JPROJECT",
  env: "production",
  fullEnv: "acme-production",
  table: "orders",
  bucket: "invoices",
  fields: [
    { name: "id", type: "ulid" },
    { name: "title", type: "string", required: true },
    { name: "total", type: "number", required: true },
    { name: "paid", type: "boolean" },
    { name: "owner", type: "ref" },
    { name: "created_at", type: "datetime" },
  ],
};

// What a bug in a template looks like: a missing value ("| undefined" in a TypeScript type is fine), or a placeholder (`${T}`) never filled in.
const bad = /(?<!\| )undefined|\[object Object\]|NaN|\$\{[A-Z]\}/;

describe("sample rows", () => {
  it("use the table's own columns, the required ones first, and leave out what the platform fills", () => {
    expect(sampleRow(ctx.fields)).toEqual({ title: "Hello", total: 9.99, paid: true });
  });
  it("never include links to other tables or bookkeeping timestamps", () => {
    const row = sampleRow([{ name: "store_id", type: "string", required: true }, { name: "deleted_at", type: "datetime" }, { name: "note", type: "text" }]);
    expect(row).toEqual({ note: "Hello" });
  });
  it("fall back to a title when nothing is usable", () => {
    expect(sampleRow([{ name: "id", type: "ulid" }])).toEqual({ title: "Hello" });
    expect(sampleRow()).toEqual({ title: "Hello" });
  });
});

describe("REST", () => {
  it("makes every operation in every language, with the real address, headers and no leftovers", () => {
    for (const op of OPERATIONS) {
      for (const lang of LANGUAGES) {
        const code = restCode(op.id, lang.id, ctx);
        expect(code.length, `${op.id} in ${lang.id}`).toBeGreaterThan(40);
        expect(code, `${op.id} in ${lang.id}`).not.toMatch(bad);
        expect(code, `${op.id} in ${lang.id}`).toContain("https://api.acme.test/");
        expect(code, `${op.id} in ${lang.id}`).toContain("01JPROJECT");
      }
    }
  });

  it("names the table, the row and the bucket where they belong", () => {
    expect(requestFor("list", ctx).url).toBe("https://api.acme.test/rest/v1/orders");
    expect(requestFor("get", ctx).url).toBe("https://api.acme.test/rest/v1/orders/ROW_ID");
    expect(requestFor("update", ctx).method).toBe("PATCH");
    expect(requestFor("delete", ctx).method).toBe("DELETE");
    expect(requestFor("signup", ctx).url).toMatch(/\/auth\/v1\/signup$/);
    expect(requestFor("signin", ctx).body.value.grant_type).toBe("password");
    const upload = requestFor("upload", ctx);
    expect(upload.method).toBe("PUT");
    expect(upload.url).toBe("https://api.acme.test/storage/v1/object/invoices/hello.png");
  });

  it("sends the environment only when one is named, and the token only for a signed-in person", () => {
    const names = (r) => r.headers.map(([k]) => k);
    expect(names(requestFor("list", ctx))).not.toContain("authorization");
    expect(names(requestFor("list", { ...ctx, asUser: true }))).toContain("authorization");
    expect(names(requestFor("signin", { ...ctx, asUser: true }))).not.toContain("authorization");
  });

  it("writes JSON bodies in each language's own literal syntax", () => {
    expect(restCode("create", "python", ctx)).toContain('"paid": True');
    expect(restCode("create", "js", ctx)).toContain('"total": 9.99');
    expect(restCode("create", "curl", ctx)).toContain(`-d '{"title":"Hello","total":9.99,"paid":true}'`);
    expect(restCode("create", "csharp", ctx)).toContain('new StringContent("{\\"title\\"');
    expect(restCode("create", "kotlin", ctx)).toContain('"""{"title":"Hello","total":9.99,"paid":true}""".toRequestBody');
  });

  it("imports only what each language uses", () => {
    expect(restCode("list", "go", ctx)).not.toContain('"strings"');
    expect(restCode("create", "go", ctx)).toContain('"strings"');
    expect(restCode("upload", "go", ctx)).toContain('"os"');
    expect(restCode("list", "kotlin", ctx)).not.toContain("toRequestBody");
    expect(restCode("upload", "kotlin", ctx)).toContain("asRequestBody");
    expect(restCode("upload", "dart", ctx)).toContain("import 'dart:io';");
    expect(restCode("list", "dart", ctx)).not.toContain("dart:io");
  });

  it("puts the query on the address, once", () => {
    expect(restCode("list", "curl", ctx)).toContain("rest/v1/orders?per_page=20&page=1");
    expect(restCode("list", "python", ctx)).toContain('params={"per_page": "20", "page": "1"}');
    expect(restCode("list", "python", ctx)).not.toContain("?per_page");
  });
});

describe("the SDK guide", () => {
  const managersOf = (framework) => framework.managers;

  it("produces an install command, files and all five tasks for every framework and package manager", () => {
    for (const framework of FRAMEWORKS) {
      for (const manager of managersOf(framework)) {
        const g = guide(framework.id, manager, ctx);
        const label = `${framework.id} with ${manager}`;
        expect(g.files.length, label).toBeGreaterThan(0);
        for (const f of g.files) {
          expect(f.code.length, `${label}: ${f.file}`).toBeGreaterThan(20);
          expect(f.code, `${label}: ${f.file}`).not.toMatch(bad);
        }
        for (const task of TASKS) {
          const t = g.tasks[task.id];
          expect(t, `${label}: ${task.id}`).toBeTruthy();
          expect(t.file, `${label}: ${task.id}`).toBeTruthy();
          expect(t.code.length, `${label}: ${task.id}`).toBeGreaterThan(30);
          expect(t.code, `${label}: ${task.id}`).not.toMatch(bad);
        }
        if (framework.id !== "ios") expect(g.install, label).toBeTruthy();
      }
    }
  });

  it("uses the table and the bucket the person has", () => {
    for (const framework of FRAMEWORKS) {
      const g = guide(framework.id, framework.managers[0], ctx);
      expect(g.tasks.read.code, framework.id).toContain("orders");
      expect(g.tasks.write.code, framework.id).toContain("orders");
      expect(g.tasks.files.code, framework.id).toContain("invoices");
    }
  });

  it("puts the address, project and environment in the credentials", () => {
    for (const framework of FRAMEWORKS) {
      const text = guide(framework.id, framework.managers[0], ctx).files.map((f) => f.code).join("\n");
      expect(text, framework.id).toContain("https://api.acme.test/");
      expect(text, framework.id).toContain("01JPROJECT");
      expect(text, framework.id).toContain("production");
    }
  });

  it("leaves the environment out when the project's default is wanted", () => {
    for (const framework of FRAMEWORKS) {
      const text = guide(framework.id, framework.managers[0], { ...ctx, env: "" }).files.map((f) => f.code).join("\n");
      expect(text, framework.id).not.toMatch(/ENV\b|environment: |pawabaseEnv|ENVIRONMENT|PAWABASE_ENV/);
    }
  });

  it("keeps secret keys out of browsers and apps", () => {
    for (const framework of FRAMEWORKS.filter((f) => f.platform !== "server")) {
      const g = guide(framework.id, framework.managers[0], ctx);
      const everything = [...g.files, ...Object.values(g.tasks)].map((f) => f.code).join("\n");
      expect(everything, framework.id).not.toContain("pb_sk_");
      expect(everything, framework.id).toContain("pb_pk_");
    }
    for (const framework of FRAMEWORKS.filter((f) => f.platform === "server")) {
      expect(guide(framework.id, framework.managers[0], ctx).files.map((f) => f.code).join("\n"), framework.id).toContain("pb_sk_");
    }
  });

  it("builds the install command for each package manager", () => {
    const react = FRAMEWORKS.find((f) => f.id === "react");
    expect(installFor(react, "npm")).toBe("npm install @pawabase/client");
    expect(installFor(react, "pnpm")).toBe("pnpm add @pawabase/client");
    expect(installFor(react, "yarn")).toBe("yarn add @pawabase/client");
    expect(installFor(react, "bun")).toBe("bun add @pawabase/client");
    const python = FRAMEWORKS.find((f) => f.id === "python");
    expect(installFor(python, "uv")).toContain("uv add pawabase");
    expect(installFor(python, "pip")).toContain('pip install "pawabase[realtime]"');
    expect(installFor(FRAMEWORKS.find((f) => f.id === "flutter"), "pub")).toBe("flutter pub add http");
    expect(installFor(FRAMEWORKS.find((f) => f.id === "expo"), "npm")).toContain("async-storage");
  });

  it("generates types with the manager's own way of running a local command", () => {
    const next = FRAMEWORKS.find((f) => f.id === "next");
    expect(typesFor(next, "npm", ctx)).toMatch(/^npx pawabase-types/);
    expect(typesFor(next, "pnpm", ctx)).toMatch(/^pnpm exec pawabase-types/);
    expect(typesFor(next, "yarn", ctx)).toMatch(/^yarn pawabase-types/);
    expect(typesFor(next, "bun", ctx)).toMatch(/^bunx pawabase-types/);
    expect(typesFor(next, "npm", ctx)).toContain("--env acme-production");
    expect(typesFor(FRAMEWORKS.find((f) => f.id === "python"), "pip", ctx)).toBeNull();
  });

  it("covers every platform with at least one framework", () => {
    for (const platform of PLATFORMS) expect(FRAMEWORKS.some((f) => f.platform === platform.id), platform.id).toBe(true);
    expect(new Set(FRAMEWORKS.map((f) => f.id)).size).toBe(FRAMEWORKS.length);
    for (const framework of FRAMEWORKS) for (const m of framework.managers) expect(MANAGERS[m], `${framework.id}: ${m}`).toBeTruthy();
  });
});

describe("the assistant prompt", () => {
  const react = FRAMEWORKS.find((f) => f.id === "react");
  it("carries this environment's details and never a key", () => {
    const prompt = promptFor({ framework: react, ctx, wants: ["client", "auth"] });
    expect(prompt).toContain("https://pawabase.com/SKILL.md");
    expect(prompt).toContain("https://api.acme.test/");
    expect(prompt).toContain("01JPROJECT");
    expect(prompt).toContain("React");
    expect(prompt).toContain("1. set up the client");
    expect(prompt).toContain("2. add sign-up and sign-in");
    expect(prompt).not.toMatch(/pb_(pk|sk)_/);
    expect(prompt).toContain("never commit it");
  });
  it("lists only the jobs that were chosen", () => {
    const prompt = promptFor({ framework: react, ctx, wants: [] });
    expect(prompt).not.toContain("Please:");
  });
});
