import re
import xml.dom.minidom as minidom

from pawabase_badges import render, theme


def test_builds_valid_svgs(tmp_path):
    files = render.build(tmp_path)
    assert {p.name for p in files} == {"banner.svg", "host-on-nobus.svg"}
    for path in files:
        minidom.parseString(path.read_text())


def test_only_the_website_palette(tmp_path):
    """Colours come from the website's palette; orange only inside the logo."""
    for path in render.build(tmp_path):
        text = re.sub(r"<svg x=.*?</svg>", "", path.read_text(), flags=re.S) if path.name == "banner.svg" else path.read_text()
        for colour in set(re.findall(r'(?:fill|stroke|stop-color)="(#[0-9a-fA-F]{6})"', text)):
            assert colour.lower() in theme.PALETTE, f"{colour} in {path.name} is not in the palette"
        assert theme.ORANGE not in text.lower() or path.name == "banner.svg"


def test_nobus_logo_is_embedded(tmp_path):
    svg = (tmp_path / "x").parent / "host-on-nobus.svg"
    render.build(tmp_path)
    assert "data:image/png;base64," in svg.read_text()
    assert (theme.ASSETS / "nobus-logo.png").exists()


def test_deterministic(tmp_path):
    a = render.build(tmp_path / "a")[0].read_text()
    b = render.build(tmp_path / "b")[0].read_text()
    assert a == b
