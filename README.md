# 小F数字人 · Flow 数字人口播制作师（`flow-talking-head`）

一个面向 AI Agent（Codex / Antigravity / Claude Code / OpenCode 等）的**端到端数字人口播制作 Skill**。

你只需提供 **一张清晰的人物横图 + 一篇口播文案 + 一段声音样本（或完整录音）**，AI 会通过 **Ego Lite 浏览器（`ego-browser`）** 自动操作 **Google Flow**，跑完从干声准备、语义分段、自然手势设计、720p 独立首帧拍摄、Whisper 原片认领、平滑 VFR 音画对齐、Flow 官方 1080p 高清重塑到 1.2 倍速保调成片的全流程。

> **只想先免费体验本机流程？** 无需照片、Google 账号或 Flow 积分。装好后直接说「带我做一次离线练习」，几秒钟就能跑完合成与校验全链路。

---

## 核心特性

- **AI 自动驱动 Ego 浏览器操作 Google Flow**：默认复用已有 Ego Lite 空间，自动核验账号、积分、Standard 模式与 **Omni 1.2 Flash**，完成上传、提交、等待、下载与官方 1080p 高清重塑（登录、验证码与付费扣积分严格交由用户本人确认）。
- **每段独立使用同一张原始高清照片**：固定机位 + 首帧锁定 + 自由尾帧，彻底规避接帧逐段变糊和强制回尾帧的机械感。
- **不切碎人声、不用光流补帧的平滑 VFR 音画对齐**：先有完整统一干声，再用 `faster-whisper` + 10ms RMS 语音段边缘自动提取多组音画锚点，通过 `scipy.optimize.lsq_linear` 求解平滑帧时间表（局部速度 0.90–1.12x）并用 PyAV 逐帧封装原生画面。
- **两阶段省积分**：先剪 720p 预览并生成接缝/全片/结尾质检拼图，确认口型和接缝满意后再触发 Flow 官方 1080p 高清重塑，自动做逐帧 `shift-MAE` 防错位校验。
- **双成品交付**：同时输出 `normal.mp4`（原速）与 `fast.mp4`（1.2 倍速保调，视频码流 `setts` 无损复制、零二次压缩）。

---

## 安装方式

### 方式一：让 AI 助手直接安装（推荐）

复制本仓库地址，发给支持 Skill 的 AI 助手（例如 Codex / Antigravity）：

```text
请安装这个 GitHub 仓库的 Skill：https://github.com/sllhhming-png/flow-talking-head
安装目录名使用 flow-talking-head，遇到同名目录先停下确认。
```

### 方式二：终端手动安装（macOS / Linux）

```bash
git clone --depth 1 "https://github.com/sllhhming-png/flow-talking-head.git" "$HOME/.agents/skills/flow-talking-head"
```

（若你的客户端读取 `~/.codex/skills/`，可额外创建一个软链：`ln -s "$HOME/.agents/skills/flow-talking-head" "$HOME/.codex/skills/flow-talking-head"`。）

安装完成后新开一个对话，直接点名 **「小F数字人」**（或 `$flow-talking-head`）即可触发，不易与其他数字人技能混淆：

> 小F数字人，先介绍你能做什么，帮我检查一下本机环境。

---

## 环境要求

| 组件 | 用途 | 是否必需 |
| --- | --- | --- |
| Python 3.9+ | 运行制作与验收脚本 | 必需 |
| 完整 FFmpeg + ffprobe（建议 6+） | 音视频转码、`setts` 无损提速与校验 | 必需 |
| [Ego Lite](https://lite.ego.app/)（`ego-browser`） | AI 自动操作 Google Flow 生成与官方 1080p 重塑 | 真实制作必需 |
| `numpy scipy av soundfile opencv-python-headless faster-whisper httpx` | 原片台词认领、平滑 VFR 对齐与抽帧质检 | 真实制作强烈推荐 |
| 火山方舟 Seed Audio 1.5（`ARK_API_KEY`） | 从参考样音生成整条干声（已有自录 `voice.wav` 可跳过） | 可选 |

一键体检命令：

```bash
python3 scripts/flow.py doctor
```

一键补齐 Python 依赖：

```bash
python3 -m pip install numpy scipy av soundfile opencv-python-headless faster-whisper httpx
```

---

## 快速开始

### 1. 免费离线练习（零账号、零积分）

```bash
python3 scripts/flow.py doctor
python3 scripts/flow.py demo ../flow-practice
```

打开 `../flow-practice/final/fast.mp4`（108 帧、3.75 秒）与 `normal.mp4`（4.5 秒），看到测试彩图与提示音即表示本机剪辑与校验链路就绪。

### 2. 制作真实数字人口播

直接对助手点名 **「小F数字人」**：

> 小F数字人，帮我用这张照片和这篇文案做一条高清口播视频。

助手会自动完成：
1. 体检环境并检查照片/文案/声音三要素；
2. 生成完整干声（或接入你的录音），自动分段并按语义设计克制自然的手势；
3. 调用 Ego 浏览器核对你的 Google Flow 账号、模型和积分，确认报价后提交 720p 生成并下载；
4. 用 Whisper 自动认领原片顺序、提取音画锚点并生成 720p 预览与抽帧质检图；
5. 经你确认预览后，自动触发 Flow 官方 1080p 高清重塑，沿用完全一致的时间表输出最终 1080p `normal.mp4` 与 1.2x `fast.mp4`。

---

## 隐私、授权与费用说明

- **零个人信息仓库**：本仓库不包含任何个人账号、Cookie、密钥、真人示例、模型权重或成片。个人偏好可放在仓库外的 `~/.config/flow-talking-head/config.json`，Seed Audio API Key 通过环境变量 `ARK_API_KEY` 或该本机配置指向的仓外私密文件读取。
- **显式确认扣费**：Google Flow 生成、官方 1080p 重塑以及可选的 Seed Audio 1.5 均可能产生费用或积分消耗；Skill 规范要求每次发起前报明数量与报价并获本人确认。
- **肖像与声音合规**：请确保所用人物照片和参考声音拥有合法授权；成片技术检查通过后，仍需人工戴耳机复看嘴型、手势与接缝，且不会自动发布。

详细文档见 [SKILL.md](SKILL.md)、[新手配置指南](references/onboarding.md)、[Ego 与 Flow 操作规范](references/ego-flow-workflow.md) 与 [制作调优手册](references/production-guide.md)。许可条款见 [LICENSE](LICENSE)。
