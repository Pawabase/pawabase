"""The small "Host Pawabase on Nobus" badge, like a Deploy button: one line and Nobus's own logo. It links to Nobus from the README.
The PNG has a transparent background, so the rounded corners leave no white edge."""
from .common import data_uri
from .theme import KEY, PAGE, SANS

W, H = 300, 56


def svg() -> str:
    logo_h = 26
    logo_w = round(logo_h * 1072 / 374)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Host Pawabase on Nobus">
<title>Host Pawabase on Nobus</title>
<rect width="{W}" height="{H}" rx="12" fill="{KEY}"/>
<text x="20" y="34" fill="{PAGE}" font-family="{SANS}" font-size="15.5" font-weight="600" letter-spacing="-.2">Host Pawabase on</text>
<image href="{data_uri('nobus-logo.png', 'image/png')}" x="{W - 20 - logo_w}" y="{(H - logo_h) // 2}" width="{logo_w}" height="{logo_h}"/>
</svg>
"""
