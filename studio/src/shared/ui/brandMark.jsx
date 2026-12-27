import { cn } from "@/shared/ui/cn";

/**
 * The Pawabase mark in ink, no colour: white on the dark theme, black on the light one (public/brand/mark-white.svg and
 * mark-black.svg). Both images are in the page and the theme shows one, so switching themes needs no re-render.
 */
export function BrandMark({ size = 24, alt = "Pawabase", className, ...props }) {
  return (
    <>
      <img src="/brand/mark-white.svg" width={size} height={size} alt={alt} className={cn("block light:hidden", className)} {...props} />
      <img src="/brand/mark-black.svg" width={size} height={size} alt="" aria-hidden="true" className={cn("hidden light:block", className)} {...props} />
    </>
  );
}
