// What mail's statuses, senders and problems are called, wherever Studio shows them.

/** A message's status: what it is called, its tone, and what it means. */
export const STATUS = {
  sent: ["Sent", "green", "The mail server took it"],
  delivered: ["Delivered", "green", "It reached the inbox's server"],
  bounced: ["Bounced", "red", "It came back"],
  complained: ["Marked as spam", "red", "The person reported it"],
  failed: ["Failed", "red", "It could not be sent"],
  suppressed: ["Not sent", "yellow", "Recorded only: no provider is set up, or sending is paused"],
  queued: ["Waiting", "", "It goes out in a moment"],
  sending: ["Sending", "", "It is going out now"],
  scheduled: ["Scheduled", "", "It goes out at the time chosen"],
  canceled: ["Canceled", "", "Never sent"],
};

/** The choices over the list of sent mail: ``[value, label]``; a value may stand for several statuses. */
export const PROBLEMS = "failed,bounced,complained";
export const STATUS_CHOICES = [
  ["", "Any status"], [PROBLEMS, "Did not arrive"], ["sent", "Sent"], ["delivered", "Delivered"], ["bounced", "Bounced"], ["complained", "Marked as spam"],
  ["failed", "Failed"], ["suppressed", "Not sent"], ["queued,sending", "Waiting"], ["scheduled", "Scheduled"], ["canceled", "Canceled"],
];

const SOURCES = { idhub: "Sign-in", auth: "Sign-in", function: "Functions", api: "API", composer: "Written in Studio", studio: "Studio test", control: "Pawabase alerts", alarm: "Pawabase alerts" };
const plain = (value) => { const text = String(value || "unknown").replace(/[_-]/g, " "); return text.charAt(0).toUpperCase() + text.slice(1); };
export const sourceName = (source) => SOURCES[source] || plain(source);
export const SOURCE_CHOICES = [["", "Any sender"], ["idhub", "Sign-in"], ["function", "Functions"], ["api", "API"], ["composer", "Written in Studio"], ["studio", "Studio test"]];

/** Why messages did not arrive (the server sorts the answers of mail servers into these): the reason, and what to do about it. */
export const REASONS = {
  unknown: ["The address does not exist", "Check how the address was typed, and remove it from your records."],
  full: ["The mailbox is full", "Nothing to change. It may work later."],
  spam: ["Refused as spam", "Check your domain's records, and what the message says."],
  complaint: ["Marked as spam by the person", "Stop writing to them."],
  sender: ["Your sending address was refused", "Verify your domain with the provider."],
  login: ["The provider refused the sign-in", "Check the key or password in Setup."],
  unreachable: ["The provider could not be reached", "Check the host and port in Setup."],
  rate: ["Too many messages at once", "Send more slowly, or ask the provider for a higher limit."],
  allowance: ["This month's emails are used up", "Move to a larger plan, or wait for next month."],
  template: ["The template has a mistake", "Open the template and preview it."],
  other: ["Something else", "Open the message to read the answer."],
};
export const reasonName = (reason) => (REASONS[reason] || REASONS.other)[0];
export const reasonFix = (reason) => (REASONS[reason] || REASONS.other)[1];

/** The message's way through the provider, from the events it reported: ``[{ at, label, detail, tone }]``. */
const EVENTS = {
  "message.delivered": ["Delivered", "ok"], "message.opened": ["Opened", "ok"], "message.clicked": ["A link was clicked", "ok"],
  "message.bounced": ["Bounced", "bad"], "message.complained": ["Marked as spam", "bad"], "message.failed": ["Failed at the provider", "bad"],
};
export function reported(message) {
  const events = message.provider_response?.events;
  return (Array.isArray(events) ? events : []).filter((e) => EVENTS[e.type]).map((e) => {
    const [label, tone] = EVENTS[e.type];
    return { at: e.at, label, tone, detail: [(message.to || []).length > 1 && e.recipient, e.detail].filter(Boolean).join(": ") };
  });
}

/**
 * The state of mail in one line, from the totals of a period and the setup: ``{ tone, words }``.
 * Mail that is not set up comes first, because nothing else matters until it is.
 */
export function verdict(totals, setup) {
  if (setup && !setup.configured) return { tone: "warn", words: "Mail is not set up. Messages are recorded, not sent." };
  if (setup?.suppressed) return { tone: "warn", words: "Sending is paused. Messages are recorded, not sent." };
  if (!totals) return { tone: "none", words: "Checking…" };
  const bad = totals.failed + totals.bounced + totals.complained, tried = totals.out + totals.failed;
  if (!tried) return { tone: "none", words: "No mail in this period" };
  const share = bad / tried;
  if (!bad) return { tone: "ok", words: "All mail is going out" };
  const part = `${share < 0.01 ? "Less than 1" : Math.round(share * 100)}% of mail did not arrive`;
  return { tone: share > 0.05 ? "bad" : "ok", words: share > 0.05 ? part : `Mail is going out. ${part}` };
}
