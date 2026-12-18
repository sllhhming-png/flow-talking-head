# 完整制作与调优手册

本文件是 `scripts/flow.py` 与 `scripts/seed_audio_tts.py` 的完整技术参数、调优心法与人工核验清单。

---

## 1. 工作目录标准结构

每次制作建一个全新独立目录（例如 `../talk_01`），绝不覆盖旧工程：

```text
talk_01/
├── photo.png             # 唯一 16:9 清晰底图（整条所有段落共用）
├── lines.txt             # 定稿分段文本（一行一段，与完整人声逐字一致）
├── voice.wav             # 48 kHz 完整连续干声母带
├── plan.json             # 分段、手势、裁帧、多锚点与平滑求解配置
├── flow_prompt.txt       # 提交给 Flow Standard Agent 的完整拍摄指令
├── raw/                  # 从 Flow 下载的原始 720p 文件（原样保留）
├── 01.mp4 .. 0N.mp4      # 经 Whisper 按台词认领排序后的 720p 原片副本
├── preview/              # 720p 预览成片、timing.json、check.json 与 qa_*.jpg
├── raw_hd/               # 从 Flow 下载的官方 1080p 原始文件（原样保留）
├── 01-hd.mp4 .. 0N-hd.mp4# 对应段号的官方 1080p 高清副本
└── final/                # 最终交付：normal.mp4、fast.mp4(1.2x)、check.json、qa_*.jpg
```

---

## 2. 准备三份基础输入

### 2.1 底图检查（`check-photo`）

```bash
python3 scripts/flow.py check-photo "/path/to/portrait.jpg" --out "../talk_01/photo.png"
```

底图筛选标准：
- 16:9 横屏，建议 ≥ 1280x720（最好 1920x1080 或更高）；
- 人物半身或中近景，脸部与嘴部光线清晰无遮挡；
- 胸口下方留有自然手势空间，镜头平视自然。

### 2.2 完整干声准备（`voice.wav`）

- **方式 A（已有本人录音）**：
  ```bash
  ffmpeg -n -i "/path/to/recording.m4a" -map 0:a:0 -ar 48000 -c:a pcm_s16le "../talk_01/voice.wav"
  ```
- **方式 B（Seed Audio 1.5 一次性生成整条干声）**：
  ```bash
  python3 scripts/seed_audio_tts.py \
    --ref "/path/to/voice_sample.wav" \
    --script "/path/to/full_script.txt" \
    --out "../talk_01/voice.wav"
  ```
  生成后务必通听一遍，确认无错读、漏句、英文缩写读错或结尾被截断，再进入分段。

### 2.3 定稿分段（`lines.txt`）

- UTF-8 纯文本，**一行一段**，去掉序号和动作提示；
- **按文案语义和自然停顿弹性拆段，绝不固定死每段秒数**；软建议每段尽量 **≤ 50 汉字（约 7–11 秒）**：过长且含多段并列列举时，Flow 容易中途跳词；
- 切分点一定落在**语义完整、自然换气处**，绝不把专有名词、数字和单位切开；
- 若文案中存在**前后复述同一句短语**的反转结构（例如先说一句、后半句又完整重复引用这句），建议在两处之间的自然停顿处拆成两镜，避免视频模型在同一镜内自动去重吞掉第二遍（`plan` 会自动给出非阻塞提醒）。

---

## 3. 分段计划与手势设计（`plan` & `prompt`）

```bash
# 自动用 faster-whisper 识别母带并定位段间停顿切点
python3 scripts/flow.py plan "../talk_01" --whisper

# 如需手工指定段间切点秒数（数量 = 段数 - 1）
python3 scripts/flow.py plan "../talk_01" --cuts 8.14 18.48 25.57 34.48 --force
```

### 手势与神态设计心法（写入 `plan.json` 各段 `gesture` 字段）

- **表情随语气自然变化，不搞一刀切**：保留有戏点段落的自然思索、微笑或神采，不要强行禁止微笑或把人物框死成面瘫；同时普通平述句把 `gesture` 留空即可，让模型顺着台词自然发挥，避免每句硬加表情词导致假笑堆叠；
- **动作指令零引号（防画面冒字硬规）**：`gesture` 字段严禁出现任何中文或英文引号（如 `在“xxx”处`），全段仅保留 `台词：“...”` 唯一一对引号，用时间/节奏词描述动作（如“中段单手在胸口以下轻摊掌后收回”）；
- **少而准、胸口以下**：只在重点或有戏点的段落给 1 个克制动作，明确位于**胸口以下**、不挡脸、不抢戏、不来回侧歪头；
- **收口留气**：每段说完自然闭口、保持轻微呼吸；全片末段多留约半秒看镜头余韵（`prompt` 会按全片末段自动标注，分批或补拍单段时不会丢失）。

填好 `plan.json` 中的 `gesture` 后生成正式指令（超过 5 段时自动按每批 ≤ 5 段额外输出 `flow_prompt_batch1.txt` / `batch2.txt`...；定向补拍可用 `--shots`）：

```bash
python3 scripts/flow.py prompt "../talk_01"
# 定向补拍指定段（例：第 3、5 段）
python3 scripts/flow.py prompt "../talk_01" --shots 3 5
```

---

## 4. 原片自动认领与质检（`identify`）

从 Flow 下载全部 720p 原片到 `raw/` 后执行：

```bash
python3 scripts/flow.py identify "../talk_01" "../talk_01/raw/"*.mp4 --apply
```

脚本会：
1. 校验每条均为 1280x720 恒帧率原片，并记录文件 SHA-256 供 `align` 精准判断补拍替换；
2. 用 `faster-whisper` 转写每条原片同期声并提取词级时间戳；
3. 自动完成最优 1 对 1 台词匹配（对相似/重复台词给出近分候选提醒），按映射后的原片自动生成逐段 4 帧质检拼图 `identify_clips_sheet.jpg`（便于一眼排查画面杂字、变形或崩帧）；
4. 仅在传入 `--apply` 时复制到 `01.mp4` .. `0N.mp4` 并更新 `clips_asr.json`（预览模式写入 `identify_preview.json`，不覆写旧缓存）；
5. 标记低相似度段（可能错读/漏词）与尾余量不足 0.12 秒段（可能截尾）。

---

## 5. 自动多锚点音画对齐与门禁（`align`）

```bash
python3 scripts/flow.py align "../talk_01"
```

核心原理（完整复现已验证的基准成片方法）：
- **绝不拉伸或切碎主干声**，整条 `voice.wav` 保持连续原样；
- **绝不做光流补帧**，保留选区内 Flow 原片的每一帧原生画面；
- 结合 `faster-whisper` 词级匹配与 10ms RMS 语音段起止边缘，为每段自动提取多组 `(clip_sec, master_sec)` 锚点 `anchors_sec`；按原片 SHA-256 自动失效补拍段的旧 ASR 缓存；
- 使用 `scipy.optimize.lsq_linear` 求解每 ~0.45 秒节点的平滑单调速度曲线（单点局部速度严格限制在 **0.90–1.12 倍**，带平滑项与 1.0x 先验，并精确对齐段边界）；
- 在确认的末字后静音窗口内（保护末字 + 120ms 闭口缓冲、不丢锚点且不恶化同步），参考首帧自然睁眼闭口状态轻微优选 `stop` 帧，减少切镜跳动；
- **同期声拟合残差门禁**：凡单段未取整最大残差 **> 180ms** 或**有效锚点为 0（未评估）**，`align` 与 720p `render` 均醒目标红告警并写入 `check.json`（该指标衡量同期声与母带锚点拟合误差，不替代人工看嘴型）；720p 预览仍允许生成供人工复看，进入 `render --hd` 时作为二次兜底阻断未确认段，人工复看认可后可在 `plan.json` 登记 `hd_override_shots`（附理由）或传 `--allow-high-residual` 放行。

### `plan.json` 关键字段（支持手工精修）

| 字段 | 含义 |
| --- | --- |
| `lead` / `tail` | 整条母带前后静音缓冲秒数（首镜自然起势、末镜自然收口） |
| `speed` | 加速版倍速，默认 `1.2` |
| `solver` | `lsq_linear`（默认平滑多锚点 VFR）或 `linear`（零依赖线性回退） |
| `shots[].until` | 该段结束在母带中的秒数（末段等于母带全长） |
| `shots[].first` / `stop` | 原片保留帧区间 `[first, stop)`（0 起算，不含 `stop`） |
| `shots[].anchors_sec` | 音画时间锚点 `[[原片秒, 母带秒], ...]`，可选第 3 位权重（如 `[4.67, 39.11, 1.8]`） |

---

## 6. 预览渲染、官方 1080p 替换与人工复核（`render`）

```bash
# 第一步：720p 预览
python3 scripts/flow.py render "../talk_01" --out "../talk_01/preview"

# 第二步：用户确认预览满意、完成 Flow 官方 1080p 下载并保存为 01-hd.mp4.. 后
python3 scripts/flow.py render "../talk_01" --hd --preview "../talk_01/preview" --out "../talk_01/final"
```

每次渲染输出：
- `normal.mp4`：原速 1.0x 成片（PyAV 逐帧写入 48 kHz 精确 PTS，H.264 CRF 15 + AAC 256k）；
- `fast.mp4`：1.2x 保调加速成片（FFmpeg `setts` 无损缩放视频包 PTS/DTS/duration、视频流哈希 100% 一致 + `atempo=1.2` 保调人声）；
- `timing.json`：完整 48 kHz 逐帧时间戳表（用于强制锁定 1080p 替换与 720p 预览完全一致）；
- `check.json`：分辨率、帧数、时长、视频码流哈希、音频相关性与滞后样本数、接缝秒数 `cuts_normal` / `cuts_fast`；
- `qa_scene.jpg` / `qa_joins.jpg` / `qa_end.jpg`：全片抽帧、接缝前后逐帧对照、结尾收口抽帧。

### 交付前人工复核清单（不可省略）

1. 打开 `qa_joins.jpg` 检查每个接缝前后人脸位置、肩线、光影与手势是否自然；
2. 戴耳机完整连看 `final/fast.mp4`，按 `cuts_fast` 逐处重点听接缝前后半秒；
3. 核对重点词嘴型同步、手指自然度与最后一个字完整收口。
