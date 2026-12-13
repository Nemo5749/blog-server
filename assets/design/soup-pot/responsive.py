"""Build a self-contained layout preview with the unchanged stage C player."""

import base64
import json
import mimetypes
import re
from html import escape

from animation import BUILD, HERE, motion_data

ROOT = HERE.parents[2]


def image_uri(path):
    mime = mimetypes.guess_type(path.name)[0]
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def main():
    data = motion_data(
        json.loads((HERE / "timeline.json").read_text()),
        json.loads((HERE / "motion.json").read_text()),
    )
    post = (ROOT / "src/content/posts/first-post/index.md").read_text()
    _, front, body = post.split("---", 2)
    fields = dict(re.findall(r"^(title|description|published|author): (.+)$", front, re.M))
    template = (HERE / "responsive.template.html").read_text()
    for name, value in fields.items():
        template = template.replace("{{" + name + "}}", escape(value))
    intro = body.strip().split("\n\n")[0]
    template = template.replace("{{intro}}", escape(intro.replace("**", "")))
    template = template.replace("{{avatar}}", image_uri(ROOT / "public/avatar.jpg"))
    for asset in ("day.webp", "night.webp", "twig.png", "branch.png"):
        template = template.replace("{{" + asset + "}}", image_uri(HERE / "scene" / asset))
    template = template.replace("/*SIMMER*/", (HERE / "simmer.css").read_text())
    template = template.replace("<!--SVG-->", (HERE / "source.svg").read_text())
    template = template.replace(
        "/*GSAP*/", (ROOT / "node_modules/gsap/dist/gsap.min.js").read_text()
    )
    template = template.replace("/*MOTION*/", (HERE / "motion.js").read_text())
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    BUILD.mkdir(exist_ok=True)
    path = BUILD / "responsive.html"
    path.write_text(template.replace("/*DATA*/null", payload))
    print(path.as_uri(), path.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
