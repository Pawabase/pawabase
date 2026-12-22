import { brandImage } from "@/shared/dashboard/ThemeToggle";
import { BrandMark } from "@/shared/ui/brandMark";
import { useTheme } from "@/app/core/theme";

// The Pawabase mark, from pawabase-orange-brand.
export function LogoMark({ size = 36, title = "Pawabase" }) {
  return (
    <BrandMark size={size} alt={title} className="shrink-0" />
  );
}

export function Logo({ sub }) {
  const mode = useTheme();
  return (
    <span className="inline-flex shrink-0 flex-col gap-[3px]">
      <img src={brandImage(sub === "Cloud" ? "cloud" : "horizontal", mode)} width={156} height={38} alt={sub === "Cloud" ? "Pawabase" : "Pawabase"} className="block h-auto w-[156px]" />
      {sub && sub !== "Cloud" && <small className="pl-[44px] text-muted">{sub}</small>}
    </span>
  );
}
