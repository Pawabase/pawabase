# Pawabase Core design system

The approved identity is the circular Core mark and outlined **Pawabase** wordmark from `pawabase-logo-kit`. Use the supplied vectors; do not redraw, rotate, stretch, recolor, add effects, or fill the crescent opening.

## Palette

| Ink | Value | Role |
| --- | --- | --- |
| Ink | `#101315` | Dark canvas, text and controls on light backgrounds |
| Graphite | `#34383F` | Borders, secondary logo shape on dark backgrounds |
| Gray | `#70757D` | Secondary logo shape on light backgrounds, metadata |
| Warm white | `#F5F3EE` | Primary text and actions on dark backgrounds, light canvas |

Use only these four inks for canvas, borders and neutral text. Surface, hover, focus, and subdued text tones may be made with opacity or `color-mix` between these inks. Keep primary text and controls clearly legible.

## Accent inks

A small set of muted accents provides the only color on the dark canvas. Use them sparingly — one accent per element, never as background washes or gradients across large areas.

| Accent | Value | Role |
| --- | --- | --- |
| Amber | `#E8A33D` | Primary accent: chart lines and fills, active states, primary buttons in product mocks, eyebrow labels, headline emphasis |
| Green | `#8CC98F` | Success: `tone-good` status (paid, active, complete, online), confirmation checks, healthy dots, `200 OK` |
| Yellow | `#E8C07D` | Attention: `tone-warn` status (pending, invited, running), window-dot middle |
| Blue | `#8FB8E8` | Informational: `tone-info` status (file types, developer role), code identifiers |
| Pink | `#E88BB1` | Code keywords only |
| Traffic dots | `#E0705C` / `#E8C07D` / `#58B26A` | Window chrome dots only |

Syntax hues in code panels use the pink/blue/green/gold set at the muted values above. Status is always shown with an explicit text label in addition to its tone. No other hues, colored status fills, or multicolor chart palettes.

## Logo and icons

Use `horizontal-dark.svg` on dark surfaces and `horizontal-light.svg` on light surfaces. Symbol size is at least 24px, horizontal width at least 156px, with clear space of one quarter of the symbol diameter. Use the dedicated adaptive favicon and supplied touch icon. Provider logos remain third-party identities.

## Components

Primary actions use warm white with ink text on dark surfaces, and ink with warm-white text on light surfaces. Secondary actions use a subtle tonal fill and graphite border. Keyboard focus has a visible warm-white or ink outline with an offset. Disabled actions use reduced opacity.

Use fine borders and small tonal steps to distinguish canvas, panels and raised surfaces. Preserve existing responsive grids and interaction patterns. Keep a 4px spacing rhythm; table sections have 16px separation. Use the existing product typeface, strong display headings, and clear secondary copy. Code uses the accent syntax hues (pink keywords, blue identifiers, green strings, gold values); status text uses the tone classes.

Keep the product interface dark. Both marketing websites and the product use the dark palette throughout. The inverse logo assets are available for light documents.
