// The parts of the sign-in Email page that only work with values.

/** Which provider of *list* saved credentials belong to, by their kind or host. */
export function presetOf(list, own) {
  if (own.kind === "sendly") return "sendly";
  if (/^email-smtp\..+\.amazonaws\.com$/.test(own.host || "")) return "ses";
  return list.find((p) => p.smtp?.host && p.smtp.host === own.host)?.key || "custom";
}

/** "Acme <hi@acme.com>" as ``{ name, email }``. */
export function senderOf(from) {
  const match = /^\s*(.*?)\s*<([^<>]*)>\s*$/.exec(from || "");
  if (!match) return { name: "", email: (from || "").trim() };
  const quoted = /^"(.*)"$/.exec(match[1]);
  return { name: quoted ? quoted[1].replace(/\\(.)/g, "$1") : match[1], email: match[2].trim() };
}

/** Both parts as one address; a name with a comma or the like is quoted, or it reads as two addresses. */
function fromText(name, email) {
  if (!name) return email;
  return `${/[()<>[\]:;@\\,."]/.test(name) ? `"${name.replace(/(["\\])/g, "\\$1")}"` : name} <${email}>`;
}

/** What is saved. A secret left empty sends the mask back, which keeps the stored one. */
export function credentialsOf(def, connection, values, saved) {
  const shared = { from: fromText(values.name.trim(), values.email), reply_to: values.reply_to || "" };
  if (def.kind === "sendly") return { kind: "sendly", api_key: values.api_key || saved?.api_key || "", ...shared };
  return { kind: "smtp", ...connection, password: values.password || saved?.password || "", ...shared };
}

/** Why the server would refuse this wording, or null. */
export function problemOf({ subject, text }, { needs }) {
  if (!subject.trim() || !text.trim()) return "The subject and the text cannot be empty.";
  if (needs && !text.includes(`{${needs}}`)) return `The text must contain {${needs}}, or the email is of no use.`;
  if (/[{}]/.test(`${subject}${text}`.replace(/\{[a-z_]*\}/g, ""))) return "A { or } is not part of a value like {project}.";
  return null;
}
