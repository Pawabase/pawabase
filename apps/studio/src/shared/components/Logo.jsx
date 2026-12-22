import { useTheme } from "@/app/core/theme";
import { BrandMark } from "@/shared/ui/brandMark";
// The Pawabase mark, from pawabase-orange-brand.
export function LogoMark({ size = 36, title = "Pawabase" }) {
  return (
    <BrandMark size={size} alt={title} className="shrink-0" />
  );
}

export function Logo({ sub }) {
  const mode = useTheme();
  return (
    <span style={{ display: "inline-flex", flexDirection: "column", gap: 3, flexShrink: 0 }}>
      <img src={`/brand/horizontal-${mode === "light" ? "light" : "dark"}.svg?v=2`} width={156} height={38} alt="Pawabase" style={{ display: "block", width: 156, height: "auto" }} />
      {sub && <small style={{ color: "var(--color-muted)", paddingLeft: 44 }}>{sub}</small>}
    </span>
  );
}
