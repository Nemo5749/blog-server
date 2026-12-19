#!/usr/bin/env python3
"""主体订单序列观察图（单样本 / 多样本）。

每个样本占一行：画出样本所属主体在表内的全部已放款订单，按申请时间排序（横轴是订单序号）。
- 点的形状/颜色：截至观察截止时间的状态（按期还清 / 首期逾期已还清 / 未结清已逾期 / 在贷未到期）
- 方框 + 竖虚线：样本订单
- 订单下方灰色数字：展期次数（没有展期不标）
- 样本前的彩色分界虚线：按申请时间离样本申请时刻 t0 的距离（默认 1、3、7 天），
  行下方数字为相邻分界之间的订单笔数；多条分界落在同一位置时合并为一条线、合并标签。

运行（matplotlib 不在项目依赖里）：
    uv run --with matplotlib python plot_subject_order_sequence.py --table ... --samples ... --as-of ... --out ...
"""

from __future__ import annotations

import argparse
import math
import sys
import unicodedata
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=UserWarning)

NULLS = {"", "none", "null", "nan", "nat", "<na>"}
DAY = pd.Timedelta(days=1)
ROLL_Y = 0.15  # 展期次数数字顶端在行中心下方多远
SEG_Y = 0.30  # 分段笔数顶端在行中心下方多远（在展期数字之下）
BOUND_FS = 7.5  # 分界标签字号
BOUND_LABEL_Y = (0.24, 0.35)  # 分界标签两层的高度（相对行中心）；挤的时候放第二层
SAMPLE_LABEL_Y = 0.47  # 样本标注高度，在两层分界标签之上
NO_LINE_START = set("，。、；：）」』》？！")
STYLES = {  # status: (marker, face, edge, label)
    "ontime": ("o", "#1ca67c", "#1ca67c", "按期还清"),
    "late_settled": ("D", "#f2a23a", "#f2a23a", "首期逾期，已还清"),
    "open_overdue": ("X", "#d64545", "#d64545", "未结清，已逾期"),
    "open_ok": ("o", "white", "#257de0", "在贷，未到期"),
}
BOUND_COLORS = ["#7b4fd1", "#257de0", "#8a8a8a", "#c2185b", "#00897b", "#6d4c41"]
TEXT, TEXT_2, GRID = "#191919", "#5c5c5c", "#eeeeee"
CJK_FONTS = (
    "PingFang SC",
    "Hiragino Sans GB",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "Microsoft YaHei",
    "SimHei",
    "WenQuanYi Zen Hei",
)


# ---------------------------------------------------------------- args
def parse_args(argv=None):
    p = argparse.ArgumentParser(description="主体订单序列观察图（单/多样本）")
    p.add_argument(
        "--table", required=True, help="订单表 parquet/csv/tsv：每行一笔订单，须包含样本订单本身"
    )
    p.add_argument(
        "--samples",
        required=True,
        help="样本 sn，逗号分隔；或 @文件（txt 每行一个；csv/parquet 取 --sn-col 列）",
    )
    p.add_argument(
        "--key-cols",
        default="mobile,id_number",
        help="主体键列，逗号分隔；所有列都相同才算同一主体",
    )
    p.add_argument("--sn-col", default="sn", help="订单号列")
    p.add_argument("--apply-col", default="apply_time", help="申请时间列（排序与分界都按它算）")
    p.add_argument(
        "--disburse-col",
        default="disbursed_time",
        help="放款时间列；只画观察截止前已放款的订单。传空串表示不按放款过滤",
    )
    p.add_argument("--due-col", default="due_date", help="（首期）到期日列")
    p.add_argument(
        "--settle-cols",
        default="paid_off_time,paid_off_date",
        help="结清时间列，逗号分隔；任一列有值且早于截止时间即视为已结清（取最早值）",
    )
    p.add_argument(
        "--fpd-col",
        default="is_fpd_bad",
        help="首期逾期标记列（1=首期逾期）。传空串则改用「结清日晚于到期日」判断",
    )
    p.add_argument("--rollover-col", default="n_rollover", help="展期次数列；传空串则不画展期")
    p.add_argument(
        "--as-of",
        required=True,
        help="观察截止时间。只给日期（如 2026-11-30）表示含当天；给到时刻则按该时刻截止",
    )
    p.add_argument("--bounds", default="1,3,7", help="样本前分界，单位天，逗号分隔，默认 1,3,7")
    p.add_argument(
        "--tz-offset-hours",
        type=float,
        default=0.0,
        help="epoch 时间转本地时间的小时偏移；日期字符串/无时区 datetime 视为已是本地时间",
    )
    p.add_argument("--out", required=True, help="输出 png 路径")
    p.add_argument("--title", default="", help="标题；默认自动生成")
    p.add_argument("--note", default="", help="附加在脚注末尾的说明")
    p.add_argument("--summary-csv", default="", help="可选：输出每个样本的分段笔数/状态汇总")
    p.add_argument("--dpi", type=int, default=160)
    return p.parse_args(argv)


def split_cols(s: str) -> list[str]:
    return [c.strip() for c in (s or "").split(",") if c.strip()]


# ---------------------------------------------------------------- parsing
def clean_str(s: pd.Series) -> pd.Series:
    if pd.api.types.is_float_dtype(s):
        try:
            s = s.astype("Int64")  # 避免 123.0
        except (TypeError, ValueError):
            pass
    s = s.astype("string").str.strip()
    return s.mask(s.str.lower().isin(NULLS))


def to_local(s: pd.Series, tz_h: float) -> pd.Series:
    """epoch(s/ms) -> 本地时间（加偏移）；日期字符串 / 无时区 datetime 视为本地时间。"""
    shift = pd.Timedelta(hours=tz_h)
    if pd.api.types.is_datetime64_any_dtype(s):
        if getattr(s.dt, "tz", None) is not None:
            return s.dt.tz_convert("UTC").dt.tz_localize(None) + shift
        return pd.to_datetime(s)
    if pd.api.types.is_numeric_dtype(s):
        num = pd.to_numeric(s, errors="coerce").astype("float64")
    else:
        txt = clean_str(s)
        num = pd.to_numeric(txt, errors="coerce").astype("float64")
        present = txt.notna()
        if not present.any() or num[present].notna().mean() < 0.9:
            return pd.to_datetime(txt.astype(object), errors="coerce")
    vals = num.dropna().abs()
    if vals.empty:
        return pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    if vals.median() < 1e9:  # 形如 20261130
        return pd.to_datetime(
            num.astype("Int64").astype("string").astype(object), format="%Y%m%d", errors="coerce"
        )
    unit = "ms" if vals.median() > 1e11 else "s"
    return pd.to_datetime(num, unit=unit) + shift


def read_table(path: str, need: list[str]) -> pd.DataFrame:
    p = Path(path).expanduser()
    suf = p.suffix.lower()

    def check(names):
        missing = [c for c in need if c not in names]
        if missing:
            sys.exit(f"表中缺少列：{missing}\n可用列：{list(names)}")

    if suf in (".parquet", ".pq") or p.is_dir():
        try:
            import pyarrow.parquet as pq

            check(pq.read_schema(p).names)
            return pd.read_parquet(p, columns=need)
        except SystemExit:
            raise
        except Exception:
            df = pd.read_parquet(p)
            check(df.columns)
            return df[need]
    df = pd.read_csv(p, dtype=str, keep_default_na=False, sep="\t" if suf == ".tsv" else ",")
    check(df.columns)
    return df[need]


def load_samples(spec: str, sn_col: str) -> list[str]:
    spec = spec.strip()
    if spec.startswith("@"):
        p = Path(spec[1:]).expanduser()
        suf = p.suffix.lower()
        if suf in (".parquet", ".pq"):
            vals = pd.read_parquet(p, columns=[sn_col])[sn_col]
        elif suf in (".csv", ".tsv"):
            vals = pd.read_csv(p, dtype=str, sep="\t" if suf == ".tsv" else ",")[sn_col]
        else:
            vals = pd.Series(p.read_text().split())
    else:
        vals = pd.Series(spec.replace("\n", ",").split(","))
    vals = clean_str(pd.Series(vals)).dropna()
    return list(dict.fromkeys(vals.tolist()))


# ---------------------------------------------------------------- data
def prepare(args):
    key_cols = split_cols(args.key_cols)
    settle_cols = split_cols(args.settle_cols)
    disb_col, fpd_col, roll_col = (
        args.disburse_col.strip(),
        args.fpd_col.strip(),
        args.rollover_col.strip(),
    )
    if not key_cols:
        sys.exit("--key-cols 不能为空")
    need = list(
        dict.fromkeys(
            [
                args.sn_col,
                *key_cols,
                args.apply_col,
                args.due_col,
                *settle_cols,
                *[c for c in (disb_col, fpd_col, roll_col) if c],
            ]
        )
    )
    raw = read_table(args.table, need)
    tz = args.tz_offset_hours
    df = pd.DataFrame(index=raw.index)
    df["sn"] = clean_str(raw[args.sn_col])
    parts = [clean_str(raw[c]) for c in key_cols]
    key_ok = np.logical_and.reduce([p.notna().to_numpy() for p in parts])
    df["key"] = parts[0].str.cat(parts[1:], sep="|") if len(parts) > 1 else parts[0]
    df["t_apply"] = to_local(raw[args.apply_col], tz)
    df["due"] = to_local(raw[args.due_col], tz)
    df["disb"] = to_local(raw[disb_col], tz) if disb_col else df["t_apply"]
    if settle_cols:
        df["settle"] = pd.concat([to_local(raw[c], tz).rename(c) for c in settle_cols], axis=1).min(
            axis=1
        )
    else:
        df["settle"] = pd.Series(pd.NaT, index=raw.index, dtype="datetime64[ns]")
    df["fpd"] = (
        pd.to_numeric(clean_str(raw[fpd_col]), errors="coerce").astype("float64")
        if fpd_col
        else np.nan
    )
    df["roll"] = (
        pd.to_numeric(clean_str(raw[roll_col]), errors="coerce")
        .astype("float64")
        .fillna(0)
        .clip(lower=0)
        .astype(int)
        if roll_col
        else 0
    )
    return df, key_ok, key_cols, bool(fpd_col), roll_col, disb_col


def classify(df: pd.DataFrame, cutoff: pd.Timestamp, has_fpd: bool) -> np.ndarray:
    settled = df.settle.notna() & (df.settle < cutoff)
    # 到期日当天不算逾期：到期日 + 1 天 <= 截止时间 才算已逾期
    overdue = ~settled & df.due.notna() & (df.due.dt.normalize() + DAY <= cutoff)
    late = df.fpd.eq(1) if has_fpd else (df.settle.dt.normalize() > df.due.dt.normalize())
    late = late.fillna(False).astype(bool)
    return np.select(
        [settled & late, settled, overdue], ["late_settled", "ontime", "open_overdue"], "open_ok"
    )


def seg_names(bounds: list[float]) -> list[str]:
    b0 = bounds[0]
    first = "24h 内" if b0 == 1 else (f"{b0 * 24:g}h 内" if b0 < 1 else f"{b0:g} 天内")
    mids = [f"{a:g}–{b:g} 天" for a, b in zip(bounds, bounds[1:])]
    return [first, *mids, f"{bounds[-1]:g} 天前"]


def seg_keys(bounds: list[float]) -> list[str]:
    edges = [0.0, *bounds]
    return [f"seg_{a:g}_{b:g}d" for a, b in zip(edges, bounds)] + [f"seg_ge_{bounds[-1]:g}d"]


def short_label(b: float) -> str:
    return f"{b * 24:g}h" if b <= 1 else f"{b:g}d"


def long_label(b: float) -> str:
    return f"{b * 24:g} 小时" if b <= 1 else f"{b:g} 天"


def build_rows(df, valid, samples, bounds, cutoff, has_fpd):
    pool = df[valid].copy()
    pool["status"] = classify(pool, cutoff, has_fpd)
    names = seg_names(bounds)
    edges = [0.0, *bounds, math.inf]
    rows = []
    for sn in samples:
        hit = pool.index[pool.sn.eq(sn).fillna(False).to_numpy()]
        if len(hit) == 0:
            reason = (
                "表中没有该 sn"
                if not df.sn.eq(sn).fillna(False).any()
                else "该订单被过滤（主体键缺失、未放款，或申请/放款晚于观察截止时间）"
            )
            print(f"[跳过] {sn}：{reason}", file=sys.stderr)
            continue
        if len(hit) > 1:
            print(f"[提示] {sn} 在表中出现 {len(hit)} 次，取第一条", file=sys.stderr)
        key = pool.at[hit[0], "key"]
        o = (
            pool[pool.key.eq(key).fillna(False).to_numpy()]
            .sort_values(["t_apply", "sn"], kind="mergesort")
            .reset_index(drop=True)
        )
        pos = int(np.flatnonzero(o.sn.eq(sn).fillna(False).to_numpy())[0])
        t0 = o.t_apply.iloc[pos]
        before = o.iloc[:pos]
        age = (t0 - before.t_apply) / DAY
        vis = (before.disb < t0).to_numpy()
        masks = [((age >= lo) & (age < hi)).to_numpy() for lo, hi in zip(edges, edges[1:])]
        st = o.status.tolist()
        r = {
            "sn": sn,
            "n": len(o),
            "pos": pos,
            "t0": f"{t0:%Y-%m-%d %H:%M}",
            "first": f"{o.t_apply.iloc[0]:%Y-%m-%d}",
            "last": f"{o.t_apply.iloc[-1]:%Y-%m-%d}",
            "k": {b: int((age >= b).sum()) for b in bounds},
            "seg": [int(m.sum()) for m in masks],
            "vis": [int((m & vis).sum()) for m in masks],
            "status": st,
            "roll": [int(x) for x in o.roll],
            "before": pd.Series(st[:pos], dtype=object).value_counts().to_dict(),
            "after": pd.Series(st[pos + 1 :], dtype=object).value_counts().to_dict(),
            "sample_status": st[pos],
            "n_roll_orders": int((o.roll > 0).sum()),
        }
        rows.append(r)
        segtxt = "，".join(f"{nm} {c}" for nm, c in zip(names, r["seg"]))
        vistxt = "，".join(f"{nm} {c}" for nm, c in zip(names, r["vis"]))
        print(
            f"{sn} | 第 {pos + 1}/{len(o)} 笔 | t0 {r['t0']} | 样本前：{segtxt} | 其中 t0 前已放款：{vistxt}"
            f" | 样本前状态 {r['before']} | 样本 {r['sample_status']} | 样本后状态 {r['after']}"
            f" | 展期订单 {r['n_roll_orders']}"
        )
    return rows


# ---------------------------------------------------------------- layout helpers
def is_wide(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in "WF"


def label_w(s: str, fs: float) -> float:
    """粗估文字宽度（英寸）：中文/全角按 1 个字号，其余按 0.62 个字号（粗体）。"""
    return sum(1.0 if is_wide(ch) else 0.62 for ch in s) * fs / 72


def wrap_display(text: str, width: int) -> list[str]:
    """按显示宽度换行（中文/全角算 2，其余算 1）；英文数字连写的一段不拆开，中文标点不放行首。"""
    tokens: list[str] = []
    for ch in text:
        glue = ch.isascii() and not ch.isspace()
        if glue and tokens and tokens[-1][-1].isascii() and not tokens[-1][-1].isspace():
            tokens[-1] += ch
        else:
            tokens.append(ch)

    def tw(s: str) -> int:
        return sum(2 if is_wide(c) else 1 for c in s)

    lines: list[str] = []
    cur: list[str] = []
    for t in tokens:
        if "".join(cur).strip() and tw("".join(cur) + t) > width and t not in NO_LINE_START:
            carry: list[str] = []
            j = max((i for i, s in enumerate(cur) if not s.isspace()), default=-1)
            if is_wide(t[0]) and j > 0 and cur[j][-1].isdigit():
                carry, cur = cur[j:], cur[:j]  # 数字和后面的中文单位（如「9 笔」）一起换行
            lines.append("".join(cur).rstrip())
            cur = carry + ([] if t.isspace() else [t])
        elif cur or not t.isspace():
            cur.append(t)
    if "".join(cur).strip():
        lines.append("".join(cur).rstrip())
    return lines


# ---------------------------------------------------------------- plot
def plot(rows, bounds, out, title, note, dpi, disb_col):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.lines import Line2D

    fonts = {f.name for f in font_manager.fontManager.ttflist}
    cjk = next((f for f in CJK_FONTS if f in fonts), None)
    if cjk is None:
        print("[提示] 没找到中文字体，中文可能显示为方块", file=sys.stderr)
    plt.rcParams.update(
        {"font.family": [f for f in (cjk, "DejaVu Sans") if f], "axes.unicode_minus": False}
    )

    n = len(rows)
    nmax = max(r["n"] for r in rows)
    names = seg_names(bounds)
    bcol = {b: BOUND_COLORS[i % len(BOUND_COLORS)] for i, b in enumerate(bounds)}

    handles = [
        Line2D(
            [],
            [],
            marker=m,
            ls="",
            markersize=8,
            markerfacecolor=fc,
            markeredgecolor=ec,
            markeredgewidth=1.6,
            label=lab,
        )
        for m, fc, ec, lab in STYLES.values()
    ]
    handles += [
        Line2D([], [], marker="$3$", ls="", markersize=6, color=TEXT_2, label="展期次数"),
        Line2D(
            [],
            [],
            marker="s",
            ls="",
            markersize=11,
            markerfacecolor="none",
            markeredgecolor=TEXT,
            markeredgewidth=1.6,
            label="样本订单",
        ),
    ]
    handles += [
        Line2D([], [], color=bcol[b], lw=1.8, ls=(0, (2, 1.5)), label=f"距样本 {long_label(b)}分界")
        for b in bounds
    ]

    # 版面按英寸算，单样本和多样本都不挤
    L, R, TEXT_IN, ROW_H = 1.9, 0.3, 4.4, 1.35
    W = float(np.clip(6 + 0.15 * nmax, 13, 40))
    axis_in = W - L - R
    xmax = (nmax + 1.2) / (1 - TEXT_IN / axis_in)  # 右侧留出每行汇总文字的位置
    upi = xmax / axis_in  # 横轴每英寸对应多少笔，用来把文字宽度换成横轴单位
    digits = max((len(str(v)) for r in rows for v in r["roll"] if v > 0), default=1)
    roll_fs = float(np.clip(72 / upi * 0.85 / (0.6 * digits), 5, 7.5))  # 相邻订单的展期数字不粘连
    ncol = max(3, min(len(handles), int((W - 0.4) // 2.7)))
    head = 0.7 + 0.28 * math.ceil(len(handles) / ncol)
    note_lines = wrap_display(
        note, int((W - 0.4) * 15)
    )  # 9 号字：中文约 1/8 英寸，即每英寸约 16 个宽度单位，留点余量
    foot = 0.75 + 0.2 * len(note_lines)
    ys = [float(n - 1 - i) for i in range(n)]  # 第一行在最上面
    y_lo, y_hi = -0.6, ys[0] + 0.62
    ax_h = ROW_H * (y_hi - y_lo)
    H = head + ax_h + foot
    fig = plt.figure(figsize=(W, H))
    ax = fig.add_axes([L / W, foot / H, axis_in / W, ax_h / H])

    for row, r in enumerate(rows):
        y = ys[row]
        x = np.arange(1, r["n"] + 1)
        st = np.array(r["status"])
        for s, (m, fc, ec, _) in STYLES.items():
            sel = st == s
            if sel.any():
                ax.scatter(
                    x[sel],
                    np.full(int(sel.sum()), y),
                    marker=m,
                    s=62,
                    c=fc,
                    edgecolors=ec,
                    linewidths=1.6,
                    zorder=3,
                )
        for xi, rl in zip(x, r["roll"]):
            if rl > 0:
                ax.text(
                    xi, y - ROLL_Y, str(rl), ha="center", va="top", fontsize=roll_fs, color=TEXT_2
                )

        p = r["pos"] + 1
        # 分界：第 k 笔是最后一笔离样本 >= b 天的订单，分界画在第 k 与 k+1 笔之间；同位置的分界合并
        xs = {b: r["k"][b] + 0.5 for b in bounds}
        groups: dict[float, list[float]] = {}
        for b in bounds:
            groups.setdefault(xs[b], []).append(b)
        # 标签从离样本最近的分界往左排；会压到样本竖线或右边已放的标签时抬到第二层
        gap = 0.06 * upi
        free_left = [
            p - gap,
            math.inf,
        ]  # 每层已占区域的最左端；第一层右边挡着样本竖线，第二层在竖线顶端之上
        for gx in sorted(groups, reverse=True):
            bs = groups[gx]
            c = bcol[bs[0]]
            label = "/".join(short_label(b) for b in bs)
            half = label_w(label, BOUND_FS) * upi / 2
            level = next((lv for lv in (0, 1) if gx + half + gap <= free_left[lv]), 0)
            free_left[level] = min(free_left[level], gx - half)
            ly = y + BOUND_LABEL_Y[level]
            ax.plot(
                [gx, gx], [y - 0.12, ly - 0.02], color=c, lw=1.5, ls=(0, (2, 1.5)), zorder=2
            )  # 下端不穿过展期数字
            ax.text(
                gx,
                ly,
                label,
                ha="center",
                va="bottom",
                fontsize=BOUND_FS,
                color=c,
                fontweight="bold",
            )
        right_edges = [p - 0.5] + [xs[b] for b in bounds]
        for i, b in enumerate(bounds):
            if r["seg"][i] > 0:
                ax.text(
                    (right_edges[i] + right_edges[i + 1]) / 2,
                    y - SEG_Y,
                    str(r["seg"][i]),
                    ha="center",
                    va="top",
                    fontsize=8.5,
                    color=bcol[b],
                    fontweight="bold",
                )

        ax.plot(
            [p, p], [y - 0.12, y + 0.33], color=TEXT, lw=1.2, ls=(0, (3, 2)), zorder=1
        )  # 下端停在方框下沿，不穿过展期数字
        ax.scatter(
            p, y, marker="s", s=230, facecolors="none", edgecolors=TEXT, linewidths=1.6, zorder=4
        )
        ax.text(
            p,
            y + SAMPLE_LABEL_Y,
            f"样本（第 {p} 笔，{r['t0']}）",
            ha="center",
            va="bottom",
            fontsize=8.5,
            color=TEXT,
        )
        tx = r["n"] + 1.2
        ax.text(
            tx,
            y + 0.1,
            f"共 {r['n']} 笔，{r['first']} 至 {r['last']}",
            va="center",
            fontsize=8.5,
            color=TEXT_2,
        )
        ax.text(
            tx,
            y - 0.14,
            "样本前：" + "，".join(f"{nm} {c}" for nm, c in zip(names, r["seg"])),
            va="center",
            fontsize=8.5,
            color=TEXT_2,
        )

    ax.set_yticks(ys[::-1])
    ax.set_yticklabels([r["sn"] for r in rows][::-1], fontsize=9.5, color=TEXT)
    ax.set_xlim(0, xmax)
    ax.set_ylim(y_lo, y_hi)
    ax.set_xlabel("订单序号（按申请时间排序）", fontsize=9.5, color=TEXT_2)
    ax.grid(axis="x", color=GRID, lw=0.6, zorder=0)
    ax.set_axisbelow(True)
    ax.tick_params(colors=TEXT_2, labelsize=8.5)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)

    fig.text(
        0.15 / W,
        1 - 0.18 / H,
        title,
        ha="left",
        va="top",
        fontsize=13,
        fontweight="bold",
        color=TEXT,
    )
    fig.legend(
        handles=handles,
        loc="upper left",
        bbox_to_anchor=(0.15 / W, 1 - 0.58 / H),
        ncol=ncol,
        frameon=False,
        fontsize=9.5,
        borderaxespad=0,
        columnspacing=1.6,
        handletextpad=0.5,
    )
    if note_lines:
        fig.text(
            0.15 / W,
            0.12 / H,
            "\n".join(note_lines),
            ha="left",
            va="bottom",
            fontsize=9,
            color=TEXT_2,
            linespacing=1.5,
        )
    out = Path(out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=dpi, bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)
    return out


# ---------------------------------------------------------------- main
def main(argv=None):
    args = parse_args(argv)
    try:
        bounds = sorted({float(x) for x in split_cols(args.bounds)})
    except ValueError:
        sys.exit(f"--bounds 需要逗号分隔的数字，收到：{args.bounds}")
    if not bounds or bounds[0] <= 0:
        sys.exit("--bounds 需要至少一个大于 0 的天数")
    as_of_raw = args.as_of.strip()
    as_of = pd.Timestamp(as_of_raw)
    cutoff = as_of + DAY if len(as_of_raw) <= 10 else as_of  # 只给日期：含当天

    samples = load_samples(args.samples, args.sn_col)
    if not samples:
        sys.exit("没有读到样本 sn")
    df, key_ok, key_cols, has_fpd, roll_col, disb_col = prepare(args)
    valid = key_ok & df.t_apply.notna().to_numpy() & (df.t_apply < cutoff).to_numpy()
    valid &= (df.disb.notna() & (df.disb < cutoff)).to_numpy()
    print(
        f"表内 {len(df):,} 行，可用于画图 {int(valid.sum()):,} 行（去掉主体键缺失、未放款、申请/放款晚于 {as_of_raw} 的行）"
    )

    rows = build_rows(df, valid, samples, bounds, cutoff, has_fpd)
    if not rows:
        sys.exit("没有可画的样本")
    if len(rows) > 30:
        print(f"[提示] {len(rows)} 个样本一张图会很高，建议分批", file=sys.stderr)

    # 口径在对话里说明，图上不写；这里打出来供 agent 转述
    print(f"口径：主体键 {' + '.join(key_cols)}（各列都相同算同一主体）；状态截至 {as_of_raw}")
    note = args.note or ""  # 只放用户明确要求的一句备注
    who = f"样本 {rows[0]['sn']} 所属主体" if len(rows) == 1 else f"{len(rows)} 个样本所属主体"
    title = args.title or f"{who}的订单序列（状态截至 {as_of_raw}）"

    out = plot(rows, bounds, args.out, title, note, args.dpi, disb_col)
    print(f"saved {out}")

    if args.summary_csv:
        keys = seg_keys(bounds)
        recs = []
        for r in rows:
            rec = {
                "sn": r["sn"],
                "n_orders": r["n"],
                "sample_pos": r["pos"] + 1,
                "t0": r["t0"],
                "first_apply": r["first"],
                "last_apply": r["last"],
                "sample_status": r["sample_status"],
                "n_rollover_orders": r["n_roll_orders"],
            }
            rec.update(dict(zip(keys, r["seg"])))
            rec.update({f"{k}_disbursed_before_t0": v for k, v in zip(keys, r["vis"])})
            rec.update({f"before_{s}": r["before"].get(s, 0) for s in STYLES})
            rec.update({f"after_{s}": r["after"].get(s, 0) for s in STYLES})
            recs.append(rec)
        p = Path(args.summary_csv).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(recs).to_csv(p, index=False)
        print(f"saved {p}")


if __name__ == "__main__":
    main()
