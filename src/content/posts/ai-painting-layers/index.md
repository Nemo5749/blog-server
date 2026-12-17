---
title: 为了修掉第三只脚，我开始用 AI 学板绘
shortTitle: 从修博客背景到学板绘
description: 一张湖畔背景，两个练习。用人物的脚学剪影，用芦苇学疏密，再算算让 Agent 调用 Nano Banana 3 拆图、自己租 GPU 练 LoRA 各要花多少钱。
published: 2026-12-16
author: Nemo
category: concept
tags:
  - 小白入门
  - 板绘
  - Agent
---

写这篇文章的起因，是我在做这个博客的首页。布局调得差不多了，把背景放大一看，红衣服这位朋友长了三只脚。

<div style="max-width: 142px; margin: 0 auto">

![首页局部，红衣人物的衣摆下露出了三只脚](./images/foot.png)

</div>

按理说，拿画笔把中间那只脚涂掉也就完事了。再往左看，岸边这几丛芦苇又让我犯了难。

![湖畔近景，几丛芦苇的茎叶挤在一起，越往根部越难分辨](./images/reeds.png)

我知道怎么跟 AI 说「把芦苇画清楚一点」。可远处的树林也是糊的，我还挺喜欢。那我到底想让它改哪几笔？

我会写网页，板绘刚入门。我想给自己留一个随时能接手的机会。AI 先在前台干活，把画拆开，把我圈出来的地方试着改一遍。我能关掉其中一层，自己补几笔，再把网页缩回读者平时看到的大小，判断到底有没有变好。

下面是我为这张图选的方案。选工具时我主要算三笔账，改一小块要来回倒几次文件，试错一次花多少钱，换个模型要不要把流程重写一遍。等我有钱了，或者屏幕前的你本来就很豪横，租张 GPU 练自己的画风也行。有合适的显卡或者 Colab 额度，租金还能省下来。

## 1. 哪一步该我动笔

我给这套工具定了一条规矩，**AI 每改一次，就交回来一张能单独关掉的图层。** 我不喜欢它画的脚，删掉这一层就行。要是只有鞋尖画得好，我还可以只留下鞋尖。

![绘画工作流。Krita 的选区经 ComfyUI 交给 Python，Agent 也可以直接调用同一个接口。云端生成的结果回到本地校验，再交给人挑选和修改。](./images/workflow.svg)

图里的两条入口，取决于我当时手里拿着什么。

拿着笔，我就用 **Krita**。把图层想成叠在一起的透明胶片，最底下压着原图，上面放 AI 的修改和我自己的笔迹。我还可以给某张胶片加一张[透明度蒙版](https://docs.krita.org/en/reference_manual/layers_and_masks/transparency_masks.html)，涂黑的地方藏起来，涂白的地方露出来，灰色留给半透明的边缘。画错了改蒙版，底下的画还在。

敲着键盘，我就把文件交给 [Agent](../local-ai-agent-api-guide/)。我希望它记住脚部选区在原图的什么位置，带一点周围的湖水和衣摆去修，拿到结果再放回原位。这点活儿，我实在不想每试一张都自己对坐标。

中间几件工具各管一件事。

- **ComfyUI** 把「取选区、带上蒙版、请求重绘、送回画布」连成一组可以重复运行的步骤。用 [Krita AI Diffusion 的自定义工作流](https://docs.interstice.cloud/custom-graph/)可以直接传图层和选区。
- **Python** 负责跟云端模型打交道。Agent 和 ComfyUI 共用这段代码，换模型时就有一个明确的地方可改。[ComfyUI 的合作节点](https://docs.comfy.org/tutorials/partner-nodes/overview)有自己的积分体系，我想用手里的 Google Cloud 额度，所以选自己接 API。
- **ImageMagick** 负责量尺寸、检查透明通道、[比较像素差异](https://imagemagick.org/command-line-options/#metric)。假如只修了脚，远处的山也变了颜色，它能帮我把这事查出来。

第一次练习只要能打开图片、新建图层就够了。重复劳动多了，再把它交给程序。

## 2. 把两处穿帮当成板绘练习

### 衣摆下的空隙也要画

先用一支实心笔，把衣摆和三只脚涂成同一种深色。纹理一消失，眼睛只剩下外轮廓可以看。这就是剪影。

在上面新建一层，吸取脚边湖水的颜色，盖住正中那只脚。试着只改两脚之间那一小块亮色，看看左脚的脚跟有没有抬起来，右脚能不能稳稳踩在岸上。

两脚之间露出来的湖水，画画的人叫它**负形**。我以前盯着鞋子看，想的是鞋尖怎么画。换个角度看，哪怕鞋尖一笔没动，只要那块空隙变了，走路的姿势就会变。

这时再让 AI 交一版作业，我就知道该怎么出题了。

> 只改蒙版内的区域。去掉红衣人物衣摆正中多出的一只脚，用周围暖橙色湖水接上空隙。保留左后脚抬跟、右前脚着地的姿势。岸线高度不变，别把右边灰衣人物的衣角一起擦掉。

把自己画的和 AI 画的轮流打开。缩到首页的显示尺寸，哪张能一眼看出这个人在往右走，就留哪张。最后看一眼水面，倒影里有没有多出一截鞋底。

### 芦苇要清楚，得先舍得少画几根

给第一张图做减法很容易，毕竟谁都知道人有几只脚。到了芦苇这儿，删哪一根就得自己拿主意了。

我会把上面那张芦苇图拉进 Krita，另起两层，各画一小丛。两次都用同一支笔、同一种颜色，免得把颜色的功劳算到笔法上。

1. 第一层画十根一样粗、一样高、间隔差不多的芦苇。
2. 第二层只画三根长茎定方向。根部挤在一起，往上逐渐分开，补几根短叶。刻意留两个大小不同、能看见湖水的空隙。
3. 分别缩到四分之一大小。先看还能分清几根主茎，再看第一眼落在人物身上，还是被画面边缘的一排黑线拽走了。

这练的是**疏密和边缘的虚实**。近景有几处利落的叶尖，就能让眼睛找到焦点。远林可以把相邻树冠合成一片，减小树和雾之间的明暗差。要是把整张图锐化，连远处的每棵树也跟着抢镜，湖面那点安静就没了。

## 3. 为什么选 Nano Banana 3

修脚时，我希望模型严格听蒙版的。学画时，我反而想让它拿掉整个人，猜猜衣服后面的岸线会怎么走。[Nano Banana 3](https://docs.cloud.google.com/gemini/platform/models/guides/gemini-nano-banana-3) 能在同一个接口里做蒙版重绘、透明图提取和整图分层。对已经在用 Google Cloud 的我来说，少接一套接口，也少维护一套凭据。

你可以先把下面这段要求交给支持分层的模型。用自己画的图或有权上传的参考图就行。

> 请从后往前输出六张对齐的 PNG。第一张是完整的天空、远林和湖面，补出前景移走后露出的部分。随后分别输出水中倒影、岸边、人物、小狗、近景芦苇。前景背景透明，保持原画布大小和物体位置。每层单独一张，别拼成六宫格。

[Google 的分层示例](https://docs.cloud.google.com/gemini/platform/models/capabilities/transparent-images)通常会得到一张补全后的底图和三到六张透明前景。拿到图之后，先在 Krita 里按顺序叠起来，把原图放在最上面，反复开关，看看岸线有没有跳动、人物周围有没有一圈白边。

然后只做一个动作，**把人物往右挪半个身位，倒影留在原地。** 你会立刻发现两件事。人物和倒影得一起移动，人物身后原来被挡住的那截路也得有人画出来。

我最想练的就是这截路。先关掉模型补的底图，自己沿着两侧的岸线把缺口接起来，再打开它的版本比较。哪条线更自然？哪一笔破坏了岸边的厚度？

模型看到的只有合并后的成品。它能猜出一套画得通的分层，却没法告诉我原作者当时先画了哪一笔、用了什么笔刷。把分层图当练习题，这个局限反倒挺有用。

## 4. 免费能用多少，拆一次花多少钱

下面按 2026 年 12 月 16 日能查到的公开规则算。先把网页上能点几次和程序能抵多少钱分开。

| Google 入口 | 免费用户 | Google AI Pro |
| --- | --- | --- |
| Flow 原生 1K 生图 | 每天最多 20 张 | 每天最多 150 张 |
| Flow 原生 2K 生图 | 未开放 | 每天最多 75 张 |
| Flow 的 Image Extract 拆层 | 未开放 | 每天最多 30 次，每次最多 6 层 |
| 开发者每月 Cloud 抵扣金 | 标准会员无固定月赠金 | 符合条件并激活后，每月 10 美元 |

上表生图额度都指 Nano Banana 3。想手动试拆层，打开 [Google Flow](https://flow.google.com/)，在项目里选 **Tools → Templates → Image Extract**。按[官方额度表](https://support.google.com/flow/answer/16729550?hl=en)，生图和放大目前按日限额，消耗的 Flow 积分为零。这个次数不能拿来抵 Agent 的 API 账单。

Pro 用户可以去[开发者权益页](https://me.developers.google.com/benefits)领取抵扣金，选中项目对应的 Cloud Billing 结算账号。它会抵扣符合条件的云服务费用，其他项目也可能用掉一部分。[开发者计划说明](https://developers.google.com/profile/help/benefits)里另有免费活动赠金，[家庭共享成员](https://support.google.com/googleone/answer/14534406?hl=en)也要留意开发者权益的限制。

还有个很容易算错的地方。Google Cloud 新客的 300 美元是一次性试用金。按[试用条款](https://cloud.google.com/free/docs/free-cloud-features)，2026 年 11 月 16 日起新注册试用或升级为付费账号的用户，这笔钱不能抵扣 Gemini 平台（原 Vertex AI）的服务费。

### 同一张湖畔图，拆成一张底图加五张前景

选模型时，我会先问它交回来的文件能不能直接叠起来。要放进网页做动效，我还想知道每一丛芦苇的坐标。下表比较公开支持的能力和计费方式，我没有用同一张图跑完这些模型，没法给画质和速度排座次。

| 模型或服务 | 拆出来能做什么 | 一次六层的估价 |
| --- | --- | --- |
| [Nano Banana 3](https://cloud.google.com/model-garden/pricing) | 可以描述每层内容，按顺序拿到对齐的整幅 PNG | 2K 约 0.30 美元，4K 约 0.68 美元，仅图片输出 |
| [Qwen-Image-Layered](https://fal.ai/learn/devs/qwen-image-layered-image-to-image-developer-guide) | 在 fal 可选 1～10 层，适合反复试拆，前后顺序要核对 | 约 0.05 美元，按次收 |
| [Seedream 5.0 Flash](https://docs.volcengine.com/docs/ark/model-pricing?lang=zh&redirect=1) | 底图加最多 16 个图层，可读坐标和层级 | 0.72 元 |
| [Seedream 5.0 Pro](https://docs.volcengine.com/docs/ark/model-pricing?lang=zh&redirect=1) | 同样能定位图层，拆层有单独的价目 | 0.90～1.80 元 |
| [Seedream 5.5](https://console.volcengine.com/ark/region%3Acn-beijing/docs/image-generation-api) | 底图加最多 99 层，还能取规整文字的样式 | 0.83～3.17 元，含一张输入图 |
| [腾讯 MPS decompose-1.0-flash](https://cloud.tencent.com/document/product/862/37615) | 可指定预期层数，返回位置和顺序，可选 PSD | 六层都落在 1080p 档约 1.20 元，2K 档约 2.40 元 |
| [OmniPSD](https://arxiv.org/abs/2512.09247) | 从成图提取可编辑的 PSD 图层 | 研究方案，未查到统一单次报价 |
| [LayerD](https://arxiv.org/abs/2509.25134) | 逐层提取平面设计元素，适合研究海报拆解 | 研究方案，自备算力另计 |

这里的「六层」指实际返回六张图片。Google 按每张图的分辨率收钱，六张 2K 就是 [6 × 1,680 个图片输出 token](https://docs.cloud.google.com/gemini/platform/models/gemini/nano-banana-3)，乘上每百万 30 美元，得到 0.3024 美元。输入和推理另计。如果只要修脚，发一张局部图、取回一张补丁就行。

[火山方舟](https://docs.volcengine.com/docs/ark/model-pricing?lang=zh&redirect=1)的价格以人民币计算，5.5 和 5.0 Pro 可以按每层实际像素落在不同档位。腾讯的数字取自[测试期计费说明](https://docs.moonheart.space/wand/docs/mps-image-decompose.en)，按每层短边分档，正式账单以控制台为准。不同平台的「2K」并不保证实际宽高相同。

## 5. 自己养一个模型要多少钱

不想把画传给云服务，下载开放权重就能在自己电脑上算。要是连别人训练的底子也不想用，那就得从一堆随机数字开始教模型画画。这两笔开销差得很远。

用 [FLUX.1 Fill](https://huggingface.co/black-forest-labs/FLUX.1-Fill-dev) 举例。它有大约 120 亿个参数，可以把参数理解成模型学到的一大堆数。用这些数画一次叫**推理**，拿样本去调整这些数叫**训练**。已经会画画，再拿自己的作品教它一种画法，叫**微调**。

| 想做的事 | 机器在忙什么 | 需要算的成本 |
| --- | --- | --- |
| 用基础模型出图 | 装入权重，按提示一步步生成 | [原始主权重](https://huggingface.co/black-forest-labs/FLUX.1-Fill-dev/tree/main)约 23.8 GB，[社区 Q4 量化版](https://huggingface.co/akikuli/FLUX.1-Fill-dev-GGUF/tree/main)有约 6.81 GB 的版本 |
| 挂上个人 LoRA 出图 | 同时加载底座和一小组学过个人画风的参数 | [LoRA 文件](https://huggingface.co/docs/diffusers/main/en/training/lora)常见几百 MB，仍需底座和运行内存 |
| 训练 LoRA | 固定底座，只更新少量参数 | [T2ITrainer](https://github.com/lrzjason/T2ITrainer) 提供 24 GB 显存的量化训练示例，512 像素、一次一张 |
| 全量微调或从头训练 | 更新全部参数，同时保存梯度和优化器状态 | 按一种常见的混合精度 Adam 配置，每个参数约 18 字节，120 亿个约 216 GB，还没算训练的中间结果 |

最后一行是照 [Hugging Face 的内存拆账](https://huggingface.co/docs/transformers/model_memory_anatomy)做的量级估算。可以把这笔内存分摊到多张卡上，也可以用其他优化方式压低它。从头训练还得准备大批有权使用的图文数据，反复教模型认物体、构图和光照。光看显存，算不出训练要跑多久。

我的电脑是 M4，16 GB 统一内存。量化能把模型里的数存得更省，可文件只有 6.81 GB，也不代表剩下的内存全能拿来画画。系统、文本编码器、图像解码和中间计算都占地方。我会先试 512 像素的脚部修复，记一次耗时和内存压力，再决定值不值得在本机画整张湖。这里还没有本机跑分。

真想练自己的画风，可以拿个人原创作品训练 LoRA，把权重下载回来，挂到 ComfyUI 里兼容的底座上。[FLUX.1 Dev 适合从文字画整图，Fill 专门补画和扩图](https://github.com/black-forest-labs/flux)。训练前挑好底座，别先假定两边的 LoRA 通用。给 Fill 练局部修复还要准备[原图和对应的蒙版](https://github.com/Sebastian-Zok/FLUX-Fill-LoRa-Training)，商用前也要看清[模型和微调权重的许可](https://huggingface.co/black-forest-labs/FLUX.1-Fill-dev/blob/main/LICENSE.md)。

有 [Colab 额度](https://research.google.com/colaboratory/faq.html)就先看当次分到什么 GPU。想租卡，按 [Runpod 查询时的报价](https://www.runpod.io/pricing)，24 GB 的 RTX 4090 每小时 0.89 美元，80 GB 的 A100 PCIe 每小时 2.09 美元。假设都租三小时，分别是 2.67 和 6.27 美元，存储另算。三小时只是举例的租期。先跑一小段，拿每步耗时乘上计划步数，再加上传数据、存权重和试画的时间，预算才有依据。

至于首页那只多出来的脚，我打算先拿笔涂两下。

## 6. 先把一次修图做完

我把这个小项目分成十一件事。想学板绘的朋友，做到第一组就已经有东西可以画了。想让 Agent 接手重复操作的，再往下走。

**在画布上弄清楚要改什么**

- **ART-01** 留一份原图，在 Krita 里给修补笔迹单开一层。
- **ART-02** 涂掉多余的脚，缩小看人物走路的姿势。
- **ART-03** 画两丛疏密不同的芦苇，放回首页大小挑一丛。
- **ART-04** 拆一次整图，挪开人物，试着自己补出底下的岸线。

**把能交给程序的活儿挑出来**

- **ART-05** 用蒙版圈定能动的区域，给衣摆和岸线留出参照。
- **ART-06** 让 Agent 记下裁切位置，试着把一张手绘补丁放回去。
- **ART-07** 用 ImageMagick 比较无损合成前后的图，蒙版外变化的像素数应该为零。
- **ART-08** 把反复用到的选区、合成和回传步骤连进 ComfyUI。

**接入 Vertex AI**

- **ART-09** 给 Agent 和画布约定同一份输入，带上原图、蒙版和一句具体的修改要求。
- **ART-10** 让 Python 通过 Vertex AI 的 [global 端点](https://docs.cloud.google.com/gemini/platform/models/guides/gemini-nano-banana-3)调用 `gemini-nano-banana-3`，先只要一张脚部补丁，记下费用。
- **ART-11** 把返回的补丁放在手绘层上方。关掉它，看我画的脚。打开它，看 AI 画的脚。如果我只喜欢它那一笔鞋尖，就用蒙版把那一笔留下来。
