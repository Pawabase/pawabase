import { describe, expect, it } from "vitest";
import { applyEdits, context, definition, index, references, rename, symbolAt } from "@/features/code/lib/pwaIndex";

const files = {
  "api.pwa": `route POST "/pay" {
    handler: "pay"
    policy: "staff"
}

flow pay {
    in = trigger.http()
    load = resource.get(resource: "orders", id: "{{ input.params.id }}")
    reply = response.return(body: "{{ steps.load.output }}")
    connect in -> reply
}
`,
  "lib.pwa": `# data
resource orders {
    fields {
        total  integer  required
    }
}

policy staff { condition: { role: "staff" } }
`,
};
const at = (file, text) => files[file].indexOf(text) + 1;

describe("pwa index", () => {
  const idx = index(files);

  it("finds declarations and steps", () => {
    const pay = idx.decls.find((d) => d.key === "flow:pay");
    expect(pay.steps.map((s) => [s.name, s.block])).toEqual([["in", "trigger.http"], ["load", "resource.get"], ["reply", "response.return"]]);
    expect(idx.decls.map((d) => d.key)).toContain("route:POST /pay");
  });

  it("goes from a use to its definition across files", () => {
    for (const [use, key] of [['orders",', "resource:orders"], ['pay"\n    policy', "flow:pay"], ['staff"', "policy:staff"]]) {
      const symbol = symbolAt(idx, "api.pwa", at("api.pwa", use));
      expect(symbol?.key).toBe(key);
      expect(definition(idx, key)).toBeTruthy();
    }
    expect(definition(idx, "resource:orders").file).toBe("lib.pwa");
  });

  it("lists references to steps, inside text and connections", () => {
    expect(references(idx, "step:pay/load")).toHaveLength(2);
    expect(references(idx, "step:pay/reply")).toHaveLength(2);
  });

  it("renames every use of a step", () => {
    const edits = rename(idx, "step:pay/load", "order");
    const out = applyEdits(files["api.pwa"], edits["api.pwa"]);
    expect(out).toContain("order = resource.get");
    expect(out).toContain("steps.order.output");
  });

  it("says where the cursor is", () => {
    expect(context(idx, "api.pwa", at("api.pwa", "resource.get")).map((p) => p.label)).toEqual(["pay", "load"]);
  });

  it("survives half-typed code", () => {
    const broken = index({ "x.pwa": 'flow x {\n    a = resource.get(id: "unclosed\n' });
    expect(broken.decls[0].name).toBe("x");
  });

  it("understands the short forms", () => {
    const short = index({
      "lib.pwa": "resource orders {\n}\n",
      "f.pwa": 'flow pay {\n    on request\n    order = orders.get(input.params.id) else fail 404 "x"\n    if order.status == "paid" {\n        return 200 order\n    }\n}\n',
    });
    const steps = short.decls.find((d) => d.key === "flow:pay").steps;
    expect(steps.map((s) => s.block)).toEqual(["trigger.request", "resource.get", "control.if", "response.return"]);
    expect(references(short, "step:pay/order")).toHaveLength(3);
    expect(references(short, "resource:orders")).toHaveLength(2);
  });
});
