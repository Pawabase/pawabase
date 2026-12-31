import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, test, vi } from "vitest";

vi.mock("@/app/cloud/pawabase", () => ({ fn: vi.fn() }));

import { Body } from "./BuilderSettings";

test("a plan with the AI builder draws its allowance and prices", () => {
  const project = {
    organization: "acme",
    plan: { name: "Pro" },
    settings: { builder_extra: true },
    builder: { included: 200, extra_price: 1500, balance: 0, extra_max: 1000 },
  };
  const page = renderToStaticMarkup(createElement(Body, { project, usage: null, slug: "p", run: () => {}, reload: () => {} }));
  expect(page).toContain("Messages included");
  expect(page).toContain("The balance is empty");
});
