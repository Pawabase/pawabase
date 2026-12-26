import { describe, expect, it } from "vitest";
import { context, definition, index, references, symbolAt } from "@/features/code/lib/pwaIndex";

const files = {
  "api.pwa": `resource orders {
    fields {
        total  integer  required
    }
    operations {
        list { policy: "staff" }
        get { policy: "staff" }
    }
}
`,
  "lib.pwa": `# who works here
policy staff { condition: { role: "staff" } }
`,
};
const at = (file, text) => files[file].indexOf(text) + 1;

describe("pwa index", () => {
  const idx = index(files);

  it("finds declarations", () => {
    expect(idx.decls.map((d) => d.key)).toEqual(["resource:orders", "policy:staff"]);
  });

  it("goes from a use to its definition across files", () => {
    expect(symbolAt(idx, "api.pwa", at("api.pwa", 'staff"'))?.key).toBe("policy:staff");
    expect(definition(idx, "policy:staff").file).toBe("lib.pwa");
  });

  it("lists every use", () => {
    expect(references(idx, "policy:staff")).toHaveLength(3);
  });

  it("says where the cursor is", () => {
    expect(context(idx, "api.pwa", at("api.pwa", "total")).map((p) => p.label)).toEqual(["orders"]);
  });

  it("survives half-typed code", () => {
    expect(index({ "x.pwa": 'policy x {\n    condition: "unclosed\n' }).decls[0].name).toBe("x");
  });
});
