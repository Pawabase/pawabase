import { describe, expect, it } from "vitest";
import { formatSql, lintFlowSql, scan, templatesToParams } from "@/features/sql/lib/sql";

const codes = (sql, opts) => lintFlowSql(sql, opts).problems.map((p) => p.code);

describe("reading SQL for a flow's SQL block", () => {
  it("passes a parameterised read with its parameters", () => {
    expect(codes("SELECT id FROM stores WHERE slug = $1 LIMIT 1", { params: ["{{ input.store }}"], tables: ["stores"] })).toEqual([]);
    expect(codes("select id from stores where slug = ? and status = ? limit 5", { params: ["a", "b"] })).toEqual([]);
  });

  it("refuses writes, as the server does, and says what to use instead", () => {
    const { problems } = lintFlowSql("UPDATE stores SET name = $1 WHERE id = $2", { params: ["a", "b"] });
    expect(problems[0].code).toBe("write");
    expect(problems[0].message).toMatch(/Update record|Create, Update or Delete record/);
    expect(codes("DELETE FROM carts")).toContain("write");
  });

  it("counts placeholders against parameters", () => {
    expect(codes("SELECT * FROM t WHERE a = $1 AND b = $2 LIMIT 1", { params: ["x"] })).toContain("missing_params");
    expect(codes("SELECT * FROM t WHERE a = ? LIMIT 1", { params: ["x", "y"] })).toContain("extra_params");
    expect(codes("SELECT * FROM t WHERE a = $1 AND b = ? LIMIT 1", { params: ["x", "y"] })).toContain("mixed");
    expect(codes("SELECT * FROM t WHERE a = $2 LIMIT 1", { params: ["x", "y"] })).toContain("gap");
  });

  it("does not count a ? or $1 inside a string or a comment", () => {
    expect(codes("SELECT 'what?' AS q, '$1' AS d -- really $2?\nFROM t LIMIT 1")).toEqual([]);
  });

  it("warns that a template written into the SQL is pasted in, and can move it into parameters", () => {
    expect(codes("SELECT id FROM stores WHERE slug = '{{ input.store }}' LIMIT 1")).toContain("template");
    const moved = templatesToParams("SELECT id FROM stores WHERE slug = '{{ input.store }}' AND id = {{ steps.a.output }} LIMIT 1");
    expect(moved.sql).toBe("SELECT id FROM stores WHERE slug = $1 AND id = $2 LIMIT 1");
    expect(moved.params).toEqual(["{{ input.store }}", "{{ steps.a.output }}"]);
    expect(codes(moved.sql, { params: moved.params })).toEqual([]);
  });

  it("keeps ? parameters in order when templates move in between them", () => {
    const moved = templatesToParams("SELECT * FROM t WHERE a = ? AND b = {{ input.b }} AND c = ? LIMIT 1", ["A", "C"]);
    expect(moved.sql).toBe("SELECT * FROM t WHERE a = ? AND b = ? AND c = ? LIMIT 1");
    expect(moved.params).toEqual(["A", "{{ input.b }}", "C"]);
  });

  it("catches more than one statement, open quotes and brackets", () => {
    expect(codes("SELECT 1; SELECT 2")).toContain("statements");
    expect(codes("SELECT 1;")).toEqual([]);
    expect(codes("SELECT 'open FROM t")).toContain("open_quote");
    expect(codes("SELECT count(* FROM t")).toContain("brackets");
  });

  it("points out tables that are not in the environment, but not names the query makes itself", () => {
    expect(codes("SELECT * FROM nope LIMIT 1", { tables: ["stores"] })).toContain("unknown_table");
    expect(codes("WITH recent AS (SELECT * FROM stores LIMIT 5) SELECT * FROM recent LIMIT 1", { tables: ["stores"] })).not.toContain("unknown_table");
    expect(codes('SELECT * FROM "Stores" JOIN members m ON true LIMIT 1', { tables: ["stores", "members"] })).toEqual([]);
  });

  it("suggests a LIMIT on a list read, but not on a count", () => {
    expect(codes("SELECT id FROM stores")).toContain("no_limit");
    expect(codes("SELECT count(*) FROM stores")).not.toContain("no_limit");
  });

  it("asks for a query when there is none", () => {
    expect(codes("   ")).toEqual(["empty"]);
  });
});

describe("tidying SQL", () => {
  it("puts each clause on its own line in capitals and leaves strings and templates alone", () => {
    expect(formatSql("select id, name from stores where slug = 'a b' and status = $1 order by name limit 5")).toBe(
      "SELECT id, name\nFROM stores\nWHERE slug = 'a b'\n  AND status = $1\nORDER BY name\nLIMIT 5",
    );
    expect(formatSql("select count(*) from t where x in (select y from u where z = 1)")).toBe("SELECT COUNT(*)\nFROM t\nWHERE x IN (SELECT y FROM u WHERE z = 1)");
  });

  it("leaves SQL it cannot read safely as it was", () => {
    expect(formatSql("select 'open")).toBe("select 'open");
  });

  it("scans templates as one token", () => {
    expect(scan("a = {{ input.x }}").tokens.map((t) => t.type)).toEqual(["word", "space", "punct", "space", "template"]);
  });
});
