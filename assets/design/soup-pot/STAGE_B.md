# 汤锅手记 · 阶段 B 静态校对

[打开 Figma 验收画板](https://www.figma.com/design/RfTe8aRCr4AfcLp5nAwz8w/Untitled?node-id=21-2) 或查看 [本地原片对照页](build/proof.html)。Figma 左侧为放大的静置母版，右侧为六幅独立矢量稿。原有首页和文章页保留原样。

## 对照顺序

| 剪辑帧 | 姿态 | 观察重点 |
|---|---|---|
| F130 | 静置 | 锅沿遮住勺头，碗杯为空 |
| F183 | 搅拌 | 勺柄左摆，保留两道手绘动作线 |
| F249 | 提勺 | 勺头离开锅口，勺中可见汤面 |
| F285 | 倒入前碗 | 木勺移至器皿前方，汤流落入碗口 |
| F321 | 倒入后杯 | 前碗盛满，汤流转向马克杯 |
| F383 | 归位 | 勺柄回到锅中，碗杯均盛满 |

F383 早于原片中的汤色淡出。六幅图固定在各自的参考时刻，未处理首尾循环。原片中的数字、理智面板和背景不属于矢量稿。数字遮挡处依据相邻帧补全，勺头透视和汤面轮廓经过手绘简化。

## 图层与坐标

[透明 SVG 母版](source.svg) 以 F130 为默认姿态，沿用 [阶段 A 的裁剪坐标](README.md)，画布为 270 × 420。顶部留白为提勺运动范围。默认隐藏的状态层保留在母版中，导出的单姿态稿只含该帧需要的图层。

| 图层 ID | 内容 |
|---|---|
| `ground-shadow` | 落影 |
| `pot-back`、`pot-liquid` | 后沿、左把手、锅内与汤面 |
| `ladle`、`wood-handle`、`scoop`、`ladle-liquid` | 木勺整体、木纹、勺头和汤面 |
| `stir-marks` | 搅拌短线 |
| `pot-front`、`soup-front` | 前沿、右把手、锅身及遮挡勺柄的近侧汤面 |
| `plus-badge` | 金色加号徽章 |
| `mug`、`bowl`、`small-spoon` | 马克杯、前碗和小木勺 |
| `bowl-liquid`、`mug-liquid` | 两个容器的盛汤状态 |
| `pour-stream` | 前碗和后杯各自的汤流路径 |

姿态生成脚本将勺柄局部点 (7, 0) 对齐扣除界面偏移后的柄端。勺头露出时，第二个锚点 (−18, 172) 对齐阶段 A 的勺心位置。两次倒汤都将木勺移到器皿前面，流柱单独绘制。动作数据来自 [motion.json](motion.json)，其中的估算点仍有不确定性。

## 本地验收

在项目根目录执行以下命令。若已有校对页，直接执行第二行即可。

```sh
uv run --locked --group animation python assets/design/soup-pot/poses.py
open assets/design/soup-pot/build/proof.html
```

生成时需要阶段 A 的原始 MP4、FFprobe 和 Python 动画依赖。每幅图左边为原片局部，右边为矢量稿。可切换纸色、深底、透明网格或叠加原片检查轮廓。叠加时保留原片原始位置，矢量稿已去除界面平移。

六个 `build/f*.svg` 和独立校对页由本地脚本生成，按项目现有规则忽略。修改时以 `source.svg` 为准，再运行脚本。更新本地母版不会自动改动 Figma 文件。
