export const PROVIDERS: Record<string, string> = { google: "Google", github: "GitHub", apple: "Apple", microsoft: "Microsoft", facebook: "Facebook", discord: "Discord", gitlab: "GitLab", linkedin: "LinkedIn", slack: "Slack", twitch: "Twitch", x: "X" };
export const providerName = (name: string) => PROVIDERS[name] ?? (name === "email" || name === "password" ? "Email" : name);
const METHODS: Record<string, string> = { password: "Password", magic_link: "Email link", email_code: "Email code", passkey: "Passkey", refresh: "Refresh", anonymous: "Guest" };
export const methodName = (name: string) => METHODS[name] ?? providerName(name);
