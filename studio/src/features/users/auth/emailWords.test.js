import { describe, expect, it } from "vitest";
import { credentialsOf, presetOf, problemOf, senderOf } from "./emailWords";

describe("sign-in email settings", () => {
  it("names the provider from what is saved", () => {
    const list = [{ key: "resend", smtp: { host: "smtp.resend.com" } }];
    expect([{ kind: "sendly" }, { host: "smtp.resend.com" }, { host: "email-smtp.eu-west-1.amazonaws.com" }, { host: "mail.me" }].map((o) => presetOf(list, o))).toEqual(["sendly", "resend", "ses", "custom"]);
  });
  it("keeps a saved secret and reads its own sender back", () => {
    const body = credentialsOf({}, { host: "h", port: 587, username: "u" }, { name: "Acme, Inc", email: "a@b.co" }, { password: "••••••••" });
    expect(body).toMatchObject({ kind: "smtp", host: "h", password: "••••••••" });
    expect(senderOf(body.from)).toEqual({ name: "Acme, Inc", email: "a@b.co" });
  });
  it("says what is wrong with the wording", () => {
    expect(problemOf({ subject: "Hi", text: "Hello" }, { needs: "link" })).toMatch("{link}");
    expect(problemOf({ subject: "Hi {project}", text: "a } b" }, { needs: null })).toMatch("not part");
    expect(problemOf({ subject: "Hi {project}", text: "Go: {link}" }, { needs: "link" })).toBeNull();
  });
});
