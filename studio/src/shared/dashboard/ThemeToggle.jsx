import { Icon } from "@/shared/dashboard/icons";
import { Button } from "@/shared/ui/controls";
import { setTheme, useTheme } from "@/app/core/theme";

/** Light or dark, remembered in this browser and shared with Studio. */
export function ThemeToggle({ className, size = "icon" }) {
  const mode = useTheme();
  const next = mode === "light" ? "dark" : "light";
  return (
    <Button variant="ghost" size={size} className={className} aria-label={`Switch to the ${next} theme`} title={`Switch to the ${next} theme`} onClick={(event) => setTheme(next, event.currentTarget)}>
      <Icon key={mode} name={mode === "light" ? "moon" : "sun"} size={size === "icon" ? 18 : 16} className="animate-turn" />
    </Button>
  );
}

/** The brand images come in a version for each background. */
export function brandImage(name, mode) {
  // Ink only, no colour: the single-colour lockup, black on the light theme and white on the dark one (there is no
  // single-colour Cloud lockup, so Cloud uses the Pawabase one).
  if (name === "horizontal" || name === "cloud") return `/brand/horizontal-${mode === "light" ? "black" : "white"}.svg?v=3`;
  return `/brand/${name}-${mode === "light" ? "light" : "dark"}.svg?v=2`;
}
