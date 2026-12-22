"""The README banner: our painted background, the logo, one serif line, and Studio in dark mode rising from the bottom edge.
The Studio picture is a real capture of the Overview page on a throwaway instance with made-up data (see assets/README)."""
from .common import data_uri, logo
from .theme import INK

W, H = 1600, 900
SERIF = "Newsreader,'Iowan Old Style','Palatino Linotype',Palatino,Georgia,serif"


def html() -> str:
    mark = logo(0, 0, 200).replace("<svg ", '<svg class="logo" ', 1)
    return f"""<!doctype html><meta charset="utf-8"><title>Pawabase</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{width:{W}px;height:{H}px;overflow:hidden}}
body{{position:relative;background:url({data_uri('background.png', 'image/png')}) center/cover;color:{INK}}}
.logo{{position:absolute;left:{W / 2 - 100}px;top:72px}}
h1{{position:absolute;top:150px;left:0;right:0;text-align:center;font:400 78px/1.05 {SERIF};letter-spacing:-1.8px}}
.shot{{position:absolute;left:{(W - 1300) / 2}px;top:330px;width:1300px;border-radius:16px 16px 0 0;overflow:hidden;
  border:1px solid rgb(28 29 31/.16);border-bottom:0;box-shadow:0 40px 90px -20px rgb(40 60 120/.35),0 0 0 7px rgb(255 255 255/.45)}}
.shot img{{display:block;width:100%}}
</style>
{mark}
<h1>Your whole backend,<br>in one place.</h1>
<div class="shot"><img src="{data_uri('studio-overview-dark.jpg', 'image/jpeg')}" alt=""></div>"""
