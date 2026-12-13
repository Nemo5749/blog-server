"""Build the standalone GSAP study and its separate offline source comparison."""

import base64
import json
from pathlib import Path

import cv2
from analyze import decode

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"


def compact(row, key):
    if row[key] is None:
        return [None, None]
    return [round(x - d, 2) for x, d in zip(row[key], row["drift"], strict=True)]


def motion_data(meta, rows):
    keys = [
        [i, *compact(rows[i], "tip"), rows[i]["tilt"], *compact(rows[i], "head")]
        for i in meta["keyframes"]["frameIds"]
    ]
    streams = []
    for r in rows:
        if s := r["stream"]:
            bx, by = s["bandXY"]
            dx, dy = r["drift"]
            streams.append(
                [r["frame"], s["target"], round(bx - dx, 2), round(by - dy, 2), s["pixels"]]
            )
    return {
        "keys": keys,
        "times": [r["pts"] for r in rows],
        "streams": streams,
        "phases": meta["phases"],
        "accents": meta["accents"],
        "duration": meta["duration"],
        "fps": meta["fps"],
        "reset": 0.4,
    }


def reference_images(rows):
    images, pts, _ = decode()
    encoded = []
    for r, im, stamp in zip(rows, images, pts, strict=True):
        assert r["frame"] == len(encoded) and abs(r["pts"] - stamp) < 0.00001
        ok, buf = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 89])
        assert ok
        encoded.append(base64.b64encode(buf).decode("ascii"))
    return encoded


def main():
    BUILD.mkdir(exist_ok=True)
    rows = json.loads((HERE / "motion.json").read_text())
    meta = json.loads((HERE / "timeline.json").read_text())
    data = motion_data(meta, rows)
    # Astro only needs the compact playback track, without analysis or review data.
    track = {key: value for key, value in data.items() if key != "phases"}
    (HERE / "playback.json").write_text(
        json.dumps(track, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    )
    gsap = HERE.parents[2] / "node_modules/gsap/dist/gsap.min.js"
    template = (HERE / "animation.template.html").read_text()
    template = template.replace("/*SIMMER*/", (HERE / "simmer.css").read_text())
    template = template.replace("<!--SVG-->", (HERE / "source.svg").read_text())
    template = template.replace("/*GSAP*/", gsap.read_text()).replace(
        "/*MOTION*/", (HERE / "motion.js").read_text()
    )
    for compare in (False, True):
        name = "compare" if compare else "animation"
        if compare:
            data["images"] = reference_images(rows)
            data["drift"] = [r["drift"] for r in rows]
            data["anchors"] = [[*compact(r, "tip"), *compact(r, "head"), r["tilt"]] for r in rows]
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        page = template.replace("/*DATA*/null", payload).replace('class="MODE"', f'class="{name}"')
        dest = BUILD / (name + ".html")
        dest.write_text(page)
        print(dest.as_uri(), dest.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
