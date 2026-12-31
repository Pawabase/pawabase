// What to offer on each page of Studio before anything was asked: the page's name above the message box, and questions worth asking there.
const ASKS = {
  overview: ["What is in this project?", "What should I fix first?", "Build something new for me"],
  tables: ["Explain my tables", "Is anything missing an access rule?", "Add a table"],
  database: ["Explain my tables", "Is anything missing an access rule?"],
  sql: ["Write a query for me", "Which tables grow the fastest?"],
  users: ["How do people sign in here?", "Turn on sign-in with a code by email", "How many people joined this week?"],
  storage: ["Who can read my files?", "Make a bucket for profile pictures"],
  policies: ["Explain my policies", "Is there a hole in my access rules?", "Write a rule for me"],
  functions: ["What do my functions do?", "Which functions failed lately, and why?", "Write a function for me"],
  webhooks: ["Which deliveries failed, and why?", "Receive a webhook from Paystack"],
  mail: ["Write a welcome email", "Did my last emails arrive?"],
  realtime: ["Which channels do I have?", "Show me how to listen from my app"],
  logs: ["What went wrong in the last hour?", "Which requests are slow?"],
  traffic: ["What went wrong in the last hour?", "Which addresses are called most?"],
  analytics: ["What is slow, and how do I fix it?"],
  secrets: ["Which keys does my app need?", "What is the difference between the two keys?"],
  keys: ["Which keys does my app need?", "What is the difference between the two keys?"],
  explorer: ["Show me how to call my API", "How do I sign a person in from my app?"],
  import: ["How do I move from Supabase?"],
  settings: ["Explain these settings"],
};

const words = (text) => String(text || "").replace(/[-_]/g, " ");

/** *section*'s page as Pawa sees it, from the address and the title. `url` is the path inside the project. */
export function pageAt({ section, title, url }) {
  const [path, query = ""] = String(url || "").split("#")[0].split("?");
  const at = new URLSearchParams(query);
  const page = { section, title: title || words(section), path };
  const table = section === "tables" && at.get("table");
  if (table) page.table = { name: table, tab: at.get("tab") || "rows" };
  return {
    page,
    label: table ? `the table ${table}` : `${title || words(section) || "this page"}`,
    asks: table ? [`Explain the table ${table}`, "Who can read and change it?", "Add some sample rows"] : ASKS[section] || ["What can I do here?"],
  };
}
