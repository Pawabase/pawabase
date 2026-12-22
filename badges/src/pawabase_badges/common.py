import base64

from .theme import ASSETS


def data_uri(name: str, mime: str) -> str:
    return f"data:{mime};base64," + base64.b64encode((ASSETS / name).read_bytes()).decode()


def font_face() -> str:
    """The website's typeface, embedded so the picture looks the same everywhere."""
    return f"@font-face{{font-family:'Plus Jakarta Sans';font-weight:200 800;src:url({data_uri('PlusJakartaSans-Variable.ttf', 'font/ttf')}) format('truetype')}}"


def logo(x: float, y: float, width: float) -> str:
    """The website's own lockup (orange mark, ivory lettering), placed and sized."""
    svg = (ASSETS / "horizontal-dark.svg").read_text()
    vb = [float(v) for v in svg.split('viewBox="')[1].split('"')[0].split()]
    height = width * vb[3] / vb[2]
    return svg.replace("<svg ", f'<svg x="{x}" y="{y}" width="{width}" height="{height:.1f}" ', 1)


def ground(w: int, h: int, step: int = 24) -> str:
    """The site's dotted ground."""
    dots = "".join(f'<circle cx="{x}" cy="{y}" r=".8"/>' for x in range(step // 2, w, step) for y in range(step // 2, h, step))
    return f'<g fill="#fff" fill-opacity=".09">{dots}</g>'
