"""Reproduce the stage A measurements and offline contact viewer for the supplied clip."""

import base64
import hashlib
import json
import subprocess
from pathlib import Path

import cv2 as cv
import numpy as np
from scipy.interpolate import PchipInterpolator

# Approximate vertical search gates, in crop space. Final localization uses image data.
GATES = {
    0: 135,
    150: 135,
    160: 140,
    182: 150,
    206: 136,
    225: 136,
    234: 147,
    238: 118,
    240: 105,
    243: 80,
    245: 52,
    247: 29,
    249: 20,
    259: 27,
    266: 20,
    268: 29,
    270: 48,
    273: 76,
    278: 88,
    281: 105,
    285: 141,
    295: 134,
    300: 118,
    306: 90,
    310: 78,
    315: 91,
    330: 94,
    337: 97,
    340: 88,
    342: 75,
    345: 42,
    350: 27,
    355: 30,
    360: 49,
    364: 85,
    367: 112,
    370: 137,
    419: 136,
}
GATE = PchipInterpolator(list(GATES), list(GATES.values()))


def wood(im):
    b, g, r = cv.split(im.astype(np.int16))
    return (
        (r >= 82) & (r <= 164) & (r - g >= 17) & (g - b >= 6) & (b <= 98) & (r - b >= 36) & (g > 54)
    ).astype(np.uint8)


def shaft(mask, i):
    gate = round(float(GATE(i)))
    # sample run centers on straight part only
    lo = max(gate + 19, 101)
    hi = min(gate + 139, 273 if 271 <= i <= 342 else 231)
    m = mask[lo:hi, 78:251]
    y, x = np.where(np.diff(np.pad(m, ((0, 0), (1, 1))).astype(int), axis=1))
    widths = x[1::2] - x[::2]
    good = (widths >= 6) & (widths <= 21)
    ys = y[::2][good] + lo
    xs = (x[::2][good] + x[1::2][good] - 1) / 2 + 78
    keep = np.ones(ys.shape, dtype=bool)
    for tol in [7, 3, 2]:
        vx, vy, x, y = cv.fitLine(
            np.column_stack((xs[keep], ys[keep])).astype("float32"), cv.DIST_L1, 0, 0.01, 0.01
        ).flatten()
        keep = abs(xs - (ys - y) * vx / vy - x) < tol
    slope, b = np.polyfit(ys[keep], xs[keep], 1)
    angle = np.arctan(slope)
    v = np.array([np.sin(angle), np.cos(angle)])
    u = np.array([v[1], -v[0]])
    origin = np.array([slope * gate + b, gate])
    return origin, v, u, int(keep.sum()), np.std((xs - ys * slope)[keep])


def local(im, org, v, u):
    # axis projected into 120x250, mark nominal top at (60,30)
    mat = np.column_stack([u, v, org - 60 * u - 30 * v])
    return cv.warpAffine(im, mat, (120, 250), flags=cv.INTER_LINEAR | cv.WARP_INVERSE_MAP)


def feature(img):
    b, g, r = cv.split(img.astype("float32"))
    return (
        np.clip((r - b - 25) / 21, 0, 1)
        * np.clip((193 - r) / 42, 0, 1)
        * np.clip((r - g - 10) / 13, 0, 1)
    )


def score(im, t, x, y):
    m = cv.matchTemplate(im, t, cv.TM_CCOEFF_NORMED)
    j, i = np.unravel_index(m.argmax(), m.shape)

    def refine(line, k):
        if k == 0 or k == len(line) - 1:
            return k
        a, b, c = map(float, line[k - 1 : k + 2])
        return k + 0.5 * (a - c) / min(a + c - 2 * b, -1e-6)

    return refine(m[j, :], i) - x, refine(m[:, i], j) - y, float(m[j, i])


def aligned(im, i):
    o, v, u, n, sd = shaft(wood(im), i)
    return o, v, u, n, sd, feature(local(im, o, v, u))


HERE = Path(__file__).resolve().parent
VIDEO = HERE.parents[1] / "staging/soup-pot-ref/clip-00m13s-to-00m27s.mp4"
SHA = "ef497e05efd25313c5fe2c620f60656939d82a4d5d3213b15c07b35ca9956cd3"
# Zero-based editorial annotations. Each range ends before the next start.
PHASES = {
    0: "前导 · 界面平移",
    30: "静置",
    152: "向右轻摆",
    163: "向左搅拌",
    184: "向右回摆",
    207: "停稳",
    225: "下压蓄力",
    235: "向上提勺",
    241: "勺口出汤面",
    249: "悬停",
    268: "移向前碗",
    284: "向前碗倒汤",
    298: "转向后杯",
    315: "向后杯倒汤",
    331: "停流收勺",
    336: "回锅",
    355: "下沉入汤",
    365: "勺头隐没",
    383: "盛满静置",
    392: "前碗渐退",
    401: "杯中汤色渐退",
}


def decode():
    if hashlib.sha256(VIDEO.read_bytes()).hexdigest() != SHA:
        raise ValueError("Source changed. Recheck the crop, search gates and annotations.")
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "frame=best_effort_timestamp_time:stream=nb_frames,duration,avg_frame_rate",
                "-of",
                "json",
                str(VIDEO),
            ]
        )
    )
    times = np.array([float(row["best_effort_timestamp_time"]) for row in probe["frames"]])
    cap = cv.VideoCapture(str(VIDEO))
    images = []
    while True:
        ok, image = cap.read()
        if not ok:
            break
        images.append(image[10:430, 1000:1270].copy())
    cap.release()
    assert len(images) == len(times) == 420 and max(abs(times - np.arange(420) / 30)) < 0.001
    return images, times, probe["streams"][0]


def point(p):
    return [round(float(x), 2) for x in p]


def drift(im, reference):
    # Search a small neighborhood of the immobile badge. Positive dx is right.
    dx, dy, quality = score(im[260:350, 53:133], reference, 12, 12)
    assert quality > 0.87
    return np.array([dx, dy])


def stream(im, i):
    # Locate orange pixels in a transverse band between spout and vessel.
    if 280 <= i <= 301:
        target, x, y = "bowl", 146, 327
    elif 312 <= i <= 334:
        target, x, y = "mug", 187, 288
    else:
        return None
    b, g, r = cv.split(im[y - 12 : y, x - 8 : x + 9].astype("int16"))
    yy, xx = np.where((r - g > 42) & (r > 150) & (g - b > 14))
    if len(xx) < 15:
        return None
    return dict(
        target=target, bandXY=point([x - 8 + xx.mean(), y - 12 + yy.mean()]), pixels=len(xx)
    )


def color_signal(im, x, y, w, h):
    _, g, r, _ = cv.mean(im[y : y + h, x : x + w])
    return round(r - g, 2)


def measure(images, times):
    tip = aligned(images[150], 150)[-1][20:58, 48:77].copy()
    head = aligned(images[250], 250)[-1][167:236, 6:75].copy()
    ref = images[130][272:338, 65:121]
    rows = []
    for i, (im, t) in enumerate(zip(images, times, strict=True)):
        shift = drift(im, ref)
        o, v, u, n, sd, f = aligned(im, i)
        angle = float(np.degrees(np.arcsin(v[0])))
        # v points down the shaft. u is its rightward normal. In the rectified
        # patch the origin is (60,30); the crooked upper end sits ~7 px to the right.
        top = None
        center = None
        method = "hidden"
        corr = None
        if 246 <= i <= 354:
            h, k, corr = score(f[140:250, :83], head, 6, 27)
            depth = 172 + k
            center = o + depth * v + (-18 + h) * u
            method = "template"
        elif 241 <= i <= 245 or 355 <= i <= 364:
            # Partially submerged scoop: only its upper lip is usable.
            edges = np.argmax(f[135:240, 33:46] > 0.35, axis=0)
            depth = float(np.median(edges)) + 135 - 30 + 20
            center = o + depth * v - 19 * u
            method = "rim-estimate"
        if i <= 239 or 281 <= i <= 300 or i >= 367:
            x, y, tip_corr = score(f[:78, 41:84], tip, 7, 20)
            top = o + v * y + u * (7 + x)
            tip_mode = "template"
        elif center is not None:
            # UI digits or the horizontal divider cross the tip. Use the foreshortened
            # length calibrated from frames 250, 280 and 285, not those screen edges.
            top = o + v * (depth - 172 + np.clip((angle + 7) * 0.22, 0, 8)) + 7 * u
            tip_mode = "axis-estimate"
            tip_corr = None
        else:
            top = o + 7 * u
            tip_mode = "bridge"
            tip_corr = None
        # Use one common y for the fitted axis, even near the scoop joint.
        anchor = o + v * ((175 - o[1]) / v[1])
        assert n >= 30 and sd < 1.5
        rows.append(
            dict(
                frame=i,
                pts=round(float(t), 6),
                phase=max(k for k in PHASES if k <= i),
                drift=point(shift),
                tip=point(top),
                tipSource=tip_mode,
                shaftX=round(float(anchor[0]), 2),
                tilt=round(angle, 2),
                head=point(center) if center is not None else None,
                headSource=method,
                support=n,
                fitPx=round(float(sd), 3),
                tipMatch=None if tip_corr is None else round(tip_corr, 3),
                headMatch=None if corr is None else round(corr, 3),
                stream=stream(im, i),
                bowlRG=color_signal(im, 142, 329, 22, 6),
                mugRG=color_signal(im, 169, 293, 20, 5),
            )
        )
    # Bridge the first and last occlusions without treating the UI text as a tip.
    for knots, gaps in [
        ([238, 239, 243, 244], range(240, 243)),
        ([363, 364, 367, 368], [365, 366]),
    ]:
        interp = PchipInterpolator(knots, [rows[i]["tip"] for i in knots])
        for j in gaps:
            rows[j].update(tip=point(interp(j)), tipSource="bridge", tipMatch=None)
    for target, first, stop in [("bowl", 284, 298), ("mug", 315, 331)]:
        assert [
            r["frame"] for r in rows if r["stream"] and r["stream"]["target"] == target
        ] == list(range(first, stop))
    return rows


def reduce_samples(rows):
    """Keep phase edges; bound linear interpolation error at every decoded sample."""
    keep = {0, 419}
    for i in range(1, len(rows)):
        if (
            any(rows[i][key] != rows[i - 1][key] for key in ("phase", "tipSource", "headSource"))
            or rows[i]["stream"]
        ):
            keep.update((i - 1, i))

    def signals(row):
        d = np.asarray(row["drift"])
        return np.r_[row["tip"] - d, row["head"] - d if row["head"] else [0, 0], row["tilt"]]

    data = np.array([signals(r) for r in rows])
    times = np.array([r["pts"] for r in rows])

    def errors(left, right):
        f = (times[left : right + 1] - times[left]) / (times[right] - times[left])
        diff = data[left : right + 1] - (data[left] + np.outer(f, data[right] - data[left]))
        return np.column_stack(
            [
                np.linalg.norm(diff[:, :2], axis=1),
                np.linalg.norm(diff[:, 2:4], axis=1),
                abs(diff[:, 4]),
            ]
        )

    def split(left, right):
        if right - left < 2:
            return
        error = (errors(left, right) / [1.5, 1.5, 0.6]).max(axis=1)
        if error.max() > 1:
            mid = left + int(error.argmax())
            keep.add(mid)
            split(left, mid)
            split(mid, right)

    initial = sorted(keep)
    for lft, rgt in zip(initial, initial[1:]):
        split(lft, rgt)
    indices = sorted(keep)
    maxima = np.vstack([errors(i, j) for i, j in zip(indices, indices[1:])]).max(axis=0)
    assert (maxima <= [1.5, 1.5, 0.6]).all()
    return dict(
        frameIds=indices,
        interpolation="linear in pts after subtracting drift",
        maxResidual=dict(
            zip(["tipPx", "headPx", "tiltDeg"], np.round(maxima, 4).tolist(), strict=True)
        ),
    )


def write_json(name, obj):
    (HERE / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def main():
    images, times, info = decode()
    rows = measure(images, times)
    keys = reduce_samples(rows)
    phases = [
        dict(start=k, endExclusive=stop, name=name)
        for (k, name), stop in zip(PHASES.items(), [*PHASES][1:] + [420], strict=True)
    ]
    timeline = dict(
        clip=VIDEO.name,
        sha256=SHA,
        sourceOffsetSec=13,
        cropXYWH=[1000, 10, 270, 420],
        fps=30,
        frames=len(rows),
        mainFrames=[30, 390],
        duration=float(info["duration"]),
        # Hand-annotated secondary actions may overlap the main phases.
        accents=[
            dict(start=164, endExclusive=175, name="右侧搅拌线"),
            dict(start=181, endExclusive=195, name="左侧搅拌线"),
            dict(start=243, endExclusive=248, name="提勺时少量汤水回落"),
        ],
        phases=phases,
        keyframes=keys,
    )
    write_json("timeline.json", timeline)
    write_json("motion.json", rows)
    print("frames", len(rows), "keyframes", len(keys["frameIds"]), keys["maxResidual"])
    # One self-contained offline viewer. JPEGs are for inspection only.
    thumbs = []
    for im in images:
        ok, buf = cv.imencode(".jpg", im, [cv.IMWRITE_JPEG_QUALITY, 89])
        assert ok
        thumbs.append(base64.b64encode(buf).decode("ascii"))
    out = HERE / "build"
    out.mkdir(exist_ok=True)
    html = (HERE / "review.template.html").read_text()
    data = json.dumps(
        dict(meta=timeline, frames=rows, images=thumbs), ensure_ascii=False, allow_nan=False
    )
    (out / "review.html").write_text(html.replace("/*DATA*/null", data))
    print((out / "review.html").as_uri())


if __name__ == "__main__":
    main()
