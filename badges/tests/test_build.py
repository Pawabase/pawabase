import re
import xml.dom.minidom as minidom

from pawabase_badges import render, theme


def test_builds_valid_svgs(tmp_path):
    files = render.build(tmp_path)
    assert {p.name for p in files} == {"banner.html", "host-on-nobus.svg"}
    minidom.parseString((tmp_path / "host-on-nobus.svg").read_text())
    assert "<h1>" in (tmp_path / "banner.html").read_text()


def test_only_the_website_palette(tmp_path):
    """Colours come from the website's light theme; no orange anywhere."""
    for path in render.build(tmp_path):
        text = path.read_text()
        for colour in set(re.findall(r'(?:#[0-9a-fA-F]{6})\b', re.sub(r"<svg x=.*?</svg>", "", text, flags=re.S))):
            assert colour.lower() in theme.PALETTE, f"{colour} in {path.name} is not in the palette"
        assert "#ff6a00" not in text.lower()


def test_nobus_logo_is_embedded(tmp_path):
    svg = (tmp_path / "x").parent / "host-on-nobus.svg"
    render.build(tmp_path)
    assert "data:image/png;base64," in svg.read_text()
    assert (theme.ASSETS / "nobus-logo.png").exists()


def test_deterministic(tmp_path):
    a = render.build(tmp_path / "a")[0].read_text()
    b = render.build(tmp_path / "b")[0].read_text()
    assert a == b
