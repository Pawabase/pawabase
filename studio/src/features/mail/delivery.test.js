import { describe, expect, it } from "vitest";
import { PROVIDERS, checkRequest, parseSender, readMail, senderText, valuesOf, writeProvider } from "./Delivery";

const def = (key) => PROVIDERS.find((p) => p.key === key);
const MASK = "••••••••";

describe("the saved mail provider", () => {
  it("reads nothing saved, a sender on its own, and a provider by its host", () => {
    expect(readMail({}).provider).toBeNull();
    expect(readMail({ from: "Acme <>" })).toMatchObject({ provider: null, sender: { name: "Acme", email: "" } });
    expect(readMail({ host: "smtp.resend.com", port: 465, password: MASK }).provider.preset).toBe("resend");
    expect(readMail({ kind: "sendly", api_key: MASK }).provider.preset).toBe("sendly");
  });

  it("keeps the saved key when the field is left empty", () => {
    const saved = readMail({ host: "smtp.postmarkapp.com", port: 587, username: MASK, password: MASK }).provider;
    expect(writeProvider(def("postmark"), valuesOf(def("postmark"), saved), saved)).toMatchObject({ username: MASK, password: MASK });
    expect(writeProvider(def("postmark"), { password: "new" }, saved)).toMatchObject({ username: "new", password: "new" });
    expect(checkRequest(def("postmark"), valuesOf(def("postmark"), saved), saved).password).toBeNull();
  });

  it("round-trips a sender whose name has a comma", () => {
    const sender = { name: 'Acme, "Inc"', email: "hi@acme.com" };
    expect(parseSender(senderText(sender))).toEqual(sender);
    expect(senderText({ name: "", email: "hi@acme.com" })).toBe("hi@acme.com");
  });
});
