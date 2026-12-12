"""Produce only static, registered SVG proofs. No playback code in the artwork."""

import base64
import json
from html import escape
from math import cos, radians, sin
from pathlib import Path
from xml.etree import ElementTree as ET

import cv2
from analyze import decode

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
ET.register_namespace("", "http://www.w3.org/2000/svg")
POSES = {130: "静置", 183: "搅拌", 249: "提勺", 285: "倒入前碗", 321: "倒入后杯", 383: "归位"}


def matrix(r):
    # Align tip (7,0) first. Use a second anchor only for the exposed scoop.
    angle = radians(r["tilt"])
    a, b = cos(angle), -sin(angle)
    c, d = -b, a
    x, y = [v - shift for v, shift in zip(r["tip"], r["drift"], strict=True)]
    if r["head"] is not None:
        hx, hy = [v - shift for v, shift in zip(r["head"], r["drift"], strict=True)]
        c, d = (hx - x + 25 * a) / 172, (hy - y + 25 * b) / 172
    return (a, b, c, d, x - 7 * a, y - 7 * b)


def render(svg, row):
    f = row["frame"]
    root = ET.fromstring(svg)
    items = {n.attrib["id"]: n for n in root.iter() if "id" in n.attrib}
    items["pot-title"].text = "汤锅 · " + POSES[f]
    ladle = items["ladle"]
    if f != 130:
        ladle.set("transform", "matrix(" + " ".join(f"{v:.5f}" for v in matrix(row)) + ")")
    show = ["stir-marks"] if f == 183 else []
    if f in [321, 383]:
        show.append("bowl-liquid")
    if f == 383:
        show.append("mug-liquid")
    if row["stream"]:
        root.remove(ladle)
        root.insert(list(root).index(items["pour-stream"]), ladle)
        show.append("pour-stream")
        if f == 321:
            items["bowl-stream"].set("display", "none")
            show.append("mug-stream")
    for name in show:
        items[name].attrib.pop("display")
    for parent in root.iter():
        for child in list(parent):
            if child.get("display") == "none":
                parent.remove(child)
    return ET.tostring(root, encoding="unicode")


def data_uri(mime, buf):
    return "data:" + mime + ";base64," + base64.b64encode(buf).decode("ascii")


def main():
    BUILD.mkdir(exist_ok=True)
    rows = json.loads((HERE / "motion.json").read_text())
    svg = (HERE / "source.svg").read_text()
    images, times, _ = decode()
    proofs = []
    for frame, label in POSES.items():
        row = rows[frame]
        assert row["frame"] == frame and abs(row["pts"] - times[frame]) < 0.00001
        result = render(svg, row)
        (BUILD / f"f{frame}.svg").write_text(result + "\n")
        ok, buf = cv2.imencode(".png", images[frame])
        assert ok
        proofs.append(f'''<figure>
          <figcaption><b>{escape(label)}</b><span>F{frame}　{row["pts"]:.3f} s</span></figcaption>
          <div><img alt="剪辑第 {frame} 帧" src="{data_uri("image/png", buf)}">
          <img alt="{escape(label)}矢量稿" src="{data_uri("image/svg+xml", result.encode())}"></div>
        </figure>''')
    html = (HERE / "proof.template.html").read_text().replace("<!--POSES-->", "\n".join(proofs))
    (BUILD / "proof.html").write_text(html)
    print((BUILD / "proof.html").as_uri())


if __name__ == "__main__":
    main()
