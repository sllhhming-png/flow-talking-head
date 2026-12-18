# 新手配置与安装指南

本文件用于首次使用 **小F数字人（Flow 数字人口播制作师）** 或环境检查（`doctor`）出现 `[MISSING]` 项时按步补齐。已经就绪的项直接跳过。

---

## 1. 一键环境检查

在终端运行（把 `<SKILL_DIR>` 换为本 Skill 实际目录）：

```bash
python3 "<SKILL_DIR>/scripts/flow.py" doctor
```

---

## 2. 基础工具：Python 与 FFmpeg（离线练习与本地合成必需）

- **Python**：需要 3.9 或更新版本。
- **FFmpeg / ffprobe**：需要完整构建（建议 6.x 或更新，内置 `libx264`、`aac`、`setts`、`atempo`、`silencedetect`、`setpts`、`testsrc2`）。

macOS 安装示例（Homebrew）：

```bash
brew install ffmpeg
```

Windows 安装示例（winget）：

```powershell
winget install Gyan.FFmpeg
```

---

## 3. 安装 Ego Lite 浏览器（AI 自动操作 Google Flow 必需）

本 Skill 通过 **Ego Lite**（`ego-browser` CLI）复用你本机已登录的浏览器环境来操作 Google Flow。

- 官网下载：https://lite.ego.app/
- **macOS**：下载并安装 `ego lite.app` 到 `/Applications`，打开应用并完成首次引导（Onboarding）；引导会自动把 `ego-browser` 注册到 `~/.local/bin`。
- **Windows**：从官网下载安装程序并运行，打开 Ego Lite 完成首次引导，随后**重开一个新终端**让 PATH 生效。

安装并完成引导后，验证命令是否就绪：

```bash
command -v ego-browser || export PATH="$HOME/.local/bin:$PATH"
ego-browser skill
```

当输出末尾出现 `[ego-browser:skill] end of guide` 时，说明 Ego 浏览器已就绪。

首次使用前，请由用户在 Ego Lite 窗口中打开 `https://flow.google.com/` 并登录自己的 Google 账号（具备 Flow 访问权限与可用积分）。AI 绝不索取账号密码。

---

## 4. 安装 Python 音画自动识别与平滑对齐依赖（真实制作强烈建议）

为了自动识别 Flow 乱序原片台词、自动提取词级音画锚点、运行 `lsq_linear` 平滑 VFR 编码并生成抽帧质检图，安装以下依赖：

```bash
python3 -m pip install numpy scipy av soundfile opencv-python-headless faster-whisper httpx
```

> 说明：如只需要免费离线练习（`demo`）或纯手工填写 `plan.json` 切点，可暂不安装上述第三方包，`flow.py` 会自动回退到零依赖 FFmpeg 线性模式。

---

## 5. 可选：配置 Seed Audio 1.5 语音合成

如果你已经有自己录好的完整干声（`voice.wav`），可以**完全跳过这一步**。

如果你想提供一段 5–20 秒授权人声样本 + 文案，由 AI 自动生成完整统一干声，可配置火山方舟 Seed Audio 1.5：

```bash
export ARK_API_KEY="你的火山方舟API_Key"
# 以下两项有默认值，一般无需修改
# export ARK_BASE_URL="https://ark.cn-beijing.volces.com"
# export ARK_MODEL_ID="doubao-seed-audio-1-5-261128"
```

验证凭据（不会扣费）：

```bash
python3 "<SKILL_DIR>/scripts/seed_audio_tts.py" --ref "<参考人声.wav>" --script "<定稿.txt>" --out "<输出/voice.wav>" --dry-run
```

---

## 6. 可选：本机个人偏好配置（与公开仓库完全隔离）

如需在本机记住固定的 Ego 浏览器 Profile（避免多账号切换）或默认工作目录，可在仓库外部新建本机私密配置文件：

`~/.config/flow-talking-head/config.json`

示例结构（**切勿把个人账号或任何密钥写入 Skill 仓库**）：

```json
{
  "ego": {
    "profile_name": "你的Ego配置名称",
    "profile_id": "Profile X"
  },
  "flow": {
    "default_model": "Omni 1.2 Flash",
    "default_agent_mode": "Standard",
    "default_resolution": "720p",
    "default_hd_resolution": "1080p"
  },
  "seed_audio": {
    "base_url": "https://ark.cn-beijing.volces.com",
    "model_id": "doubao-seed-audio-1-5-261128"
  }
}
```

配置保存后再次运行 `python3 "<SKILL_DIR>/scripts/flow.py" doctor`，看到 `[OK] 本机个人配置已加载` 即可。
