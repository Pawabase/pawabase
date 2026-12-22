// Code is the same environment written as text, not a page of the dashboard: it has no switch and no sidebar link. It opens from the
// environment menu (the project switcher in the top bar), from the command palette, and with G then C. Leaving it goes back to the
// dashboard page that was open before, remembered here for the visit.

const KEY = "pawabase.studio.dashboard-section";

/** Called by the frame on every page: the last dashboard page (never Code itself) is where leaving Code returns to. */
export function rememberDashboardPage(section) {
  try {
    if (section && section !== "code") sessionStorage.setItem(KEY, section);
  } catch { /* private mode: leaving Code then opens the overview */ }
}

export function dashboardPage() {
  try {
    return sessionStorage.getItem(KEY) || "overview";
  } catch {
    return "overview";
  }
}
