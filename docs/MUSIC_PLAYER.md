# 山间与湖畔歌单

| 入口 | 曲目 | 音频及封面目录 | 热汤 |
| --- | --- | --- | --- |
| [山间模板](http://localhost:8080/projects/hills/) | Cécile Corbel《猫咪舞会》（Le Bal des chats） | `public/music/hills/` | 可盛汤、品尝 |
| [湖畔首页](http://localhost:8080/) | 《麦田来信》《灯火归途》 | `public/music/lake/` | 无 |

同一标签页内，进入或离开山间模板会暂停当前曲目并分别记住两个版本的选曲和进度。切回后按播放键继续。只有一首曲目时隐藏上下首按钮，播完从头循环。打开歌单可点击歌词或短诗跳转，按 Esc 或点击抽屉外部收起。

湖畔是默认首页，旧地址 `/lake/` 仍可访问。文章、标签、项目和关于页共用湖畔歌单。Astro ClientRouter 保持同一歌单内的跨页播放，刷新后进度重置。山间模板独享热汤和山间歌单，可从项目预览中点击「体验模板」打开。

## 湖畔环境音与水纹

- 桌面端在歌单卡片下方打开「环境音」，手机端从播放器右侧打开，窄屏只显示波纹图标。首次打开保持静音，选择湖水、林风或细雨后才加载所选文件，默认音量为 65%。三个声源单选，音量和静音独立于音乐。
- 收起面板会继续播放。按 Esc、点面板外或在手机上向下滑动面板顶栏均可收起。关闭后可恢复上次的声源和音量。进入文章或项目详情可以从右下角播放器继续调整，进入山间模板会关闭环境音。刷新页面默认关闭。
- `public/ambient/{lake,wind,rain}.mp3` 是本地合成的 36 秒立体声循环音。替换时保留文件名，检查循环衔接和音量，单个文件小于 1 MiB。
- 首页的双波纹按钮只切换湖面微澜，手机端位于明暗切换按钮旁。水纹每 8 秒循环，切走标签页或水面移出视口后停止绘制。手动关闭在当前标签页内生效，系统开启「减少动态效果」时默认静水。

## 资产库和加歌步骤

1. 无损原文件放在本机 `assets/music/originals/`，该目录已被 Git 忽略，也不进入 Docker 构建。换电脑时需单独传输母带。网页播放只依赖下列压缩文件与歌单数据。
2. 将网页音频和可选封面放到对应版本的目录。每个文件须小于仓库的 1 MiB 限制。发布前确认录音、封面、歌词及译文均可公开使用。
3. 在 [歌单配置](../src/data/music/index.ts) 中编辑 `hills` 或 `lake`，每版至少保留一首。填写 `title`、`url`、`duration`（秒）和 `lines`，可选 `artist`、`originalTitle`、`cover`。音频和封面地址从 `/music/` 开始，不写域名。播放器读取到音频元数据后使用实际时长。
4. 同步行的格式为 `[起始秒数, 原文, 可选译文]`，从 0 秒开始递增。每个时间点保留一行，间奏可用 ♪。山间曲目的[同步数据](../src/data/music/le-bal-des-chats.json)来自所提供 FLAC 的 LYRICS 字段，按时间戳合并法文和中文。湖畔两首器乐小样沿用按乐段编排的短诗。

## 从本机母带重新导出

以下命令在仓库根目录执行，依赖支持 libopus 的 FFmpeg。`-n` 保留已有文件，重新导出时请改用新的输出文件名。第一条生成 Ogg Opus 音频，第二条原样提取内嵌 JPEG 封面。歌词独立保存在上述 JSON 中。

```sh
master=assets/music/originals/le-bal-des-chats.flac
ffmpeg -n -i "$master" -map 0:a:0 -vn -map_metadata -1 -ar 48000 \
  -c:a libopus -b:a 60k -vbr constrained -compression_level 10 \
  public/music/hills/le-bal-des-chats.opus
ffmpeg -n -i "$master" -map 0:v:0 -c:v copy -frames:v 1 \
  public/music/hills/le-bal-des-chats.jpg
```

## 本机验收

运行 `./scripts/test-local.sh` 重新构建并打开上表中的页面。检查山间歌单封面与双语歌词、湖畔切歌、来回切换后恢复进度，以及从文章页返回时声音是否连续。启用减少动态效果偏好后，确认高亮与音频仍工作，唱片旋转和频谱停止。
