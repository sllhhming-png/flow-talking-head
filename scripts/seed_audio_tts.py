#!/usr/bin/env python3
"""Optional Volcengine Ark Seed Audio 1.5 voiceover generator.

Generates a single continuous 48 kHz dry voiceover (voice.wav) from a full script
and an authorized reference voice sample. Credentials are read strictly from
environment variables (ARK_API_KEY) or a user-configured local secrets file outside
the repository. Never logs or writes API keys.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com"
DEFAULT_MODEL_ID = "doubao-seed-audio-1-5-261128"
GENERATION_PATH = "/api/v3/contents/generations"
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "flow-talking-head" / "config.json"
ALLOWED_DOWNLOAD_SUFFIXES = (".volces.com", ".byteplus.com", ".volccdn.com")


def load_credentials():
    api_key = os.environ.get("ARK_API_KEY", "").strip()
    base_url = os.environ.get("ARK_BASE_URL", "").strip()
    model_id = os.environ.get("ARK_MODEL_ID", "").strip()

    cfg_path = Path(os.environ.get("FLOW_TALKING_HEAD_CONFIG", str(DEFAULT_CONFIG_PATH))).expanduser()
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            seed_cfg = cfg.get("seed_audio") or {}
            base_url = base_url or str(seed_cfg.get("base_url") or "").strip()
            model_id = model_id or str(seed_cfg.get("model_id") or "").strip()
            secrets_path = seed_cfg.get("secrets_json_path")
            if not api_key and secrets_path:
                sp = Path(str(secrets_path)).expanduser()
                if sp.is_file():
                    sdata = json.loads(sp.read_text(encoding="utf-8"))
                    ark = sdata.get("volc_ark") or {}
                    api_key = str(ark.get("api_key") or "").strip()
                    base_url = base_url or str(ark.get("base_url") or "").strip()
                    model_id = model_id or str(ark.get("model_id") or "").strip()
        except Exception as exc:
            raise ValueError(f"读取本地配置失败：{exc}") from None

    if not api_key:
        raise ValueError(
            "未配置 Seed Audio 1.5 凭据。请设置环境变量 ARK_API_KEY，"
            "或改用本人录制的完整音频 voice.wav。"
        )
    base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
    parts = urlsplit(base_url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("ARK_BASE_URL 须为有效的 HTTPS 地址")
    root = f"https://{parts.netloc}"
    return root, (model_id or DEFAULT_MODEL_ID), api_key


DEFAULT_SPEAKING_STYLE = (
    "像在跟朋友面对面聊天一样自然、清晰、有轻微起伏，语速自然连贯（约每秒5到5.5个汉字），"
    "相邻短语自然连读，按标点与语义停连，不刻意拉长句间停顿。"
)


def build_prompt(script_text, style_note=""):
    speaking_style = style_note.strip()
    if speaking_style:
        if speaking_style[-1] not in "。！？.!?":
            speaking_style += "。"
    else:
        speaking_style = DEFAULT_SPEAKING_STYLE
    return (
        "录制一段自然口播。全程只有一位讲者，严格采用 @Audio1 的音色和发音习惯。"
        f"{speaking_style}"
        "保持同一说话距离，英文缩写按字母清晰读出。"
        "只有贴近话筒的纯净单人普通话干声，没有背景音乐、没有音效、不加开场白或解释。"
        "请逐字完整朗读下方正文，只读一遍：\n\n"
        f"{script_text.strip()}"
    )


def fetch_trusted(url, dest, httpx):
    parts = urlsplit(url)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(ALLOWED_DOWNLOAD_SUFFIXES):
        raise ValueError(f"拒绝下载未知域名：{parts.hostname}")
    resp = httpx.get(url, timeout=180)
    if resp.status_code != 200:
        raise ValueError(f"下载生成音轨失败：HTTP {resp.status_code}")
    dest.write_bytes(resp.content)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ref", required=True, type=Path, help="已授权的参考人声样本（建议 5–20 秒清晰干声）")
    p.add_argument("--script", required=True, type=Path, help="完整口播定稿文本文件（UTF-8）")
    p.add_argument("--out", required=True, type=Path, help="输出 48 kHz WAV 路径（如 ../talk/voice.wav）")
    p.add_argument("--style", default="", help="可选语气或语速补充说明")
    p.add_argument("--dry-run", action="store_true", help="仅检查凭据与提示词，不发起计费请求")
    args = p.parse_args()

    try:
        import httpx
    except ImportError:
        sys.exit("缺少 httpx，请先安装：pip install httpx")

    ref_path = args.ref.resolve()
    script_path = args.script.resolve()
    out_path = args.out.resolve()
    if not ref_path.is_file():
        sys.exit(f"找不到参考人声文件：{ref_path}")
    if not script_path.is_file():
        sys.exit(f"找不到文案文件：{script_path}")

    script_text = script_path.read_text(encoding="utf-8-sig").strip()
    if not script_text:
        sys.exit("文案内容为空")

    base_url, model_id, api_key = load_credentials()
    prompt = build_prompt(script_text, args.style)

    if args.dry_run:
        print(f"[DRY-RUN] 服务: {base_url}{GENERATION_PATH}")
        print(f"[DRY-RUN] 模型: {model_id}")
        print(f"[DRY-RUN] 参考音频: {ref_path}")
        print(f"[DRY-RUN] 文案字数: {len(script_text)}")
        print("[DRY-RUN] 凭据检查通过，未发起请求。")
        return

    out_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path = out_path.parent / "seed_audio_receipt.json"
    raw_path = out_path.parent / "voice_seed_raw.wav"
    existing = [p for p in (receipt_path, out_path, raw_path) if p.exists()]
    if existing:
        names = ", ".join(str(p) for p in existing)
        sys.exit(
            f"检测到已有输出或回执（{names}），为防覆盖已有录音或重复扣费已停止；"
            "如需重新生成请使用新的工作目录或先手动移走旧文件。"
        )

    ref_wav = subprocess.check_output(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(ref_path), "-vn", "-ar", "24000", "-ac", "1", "-f", "wav", "-"]
    )
    payload = {
        "model": model_id,
        "content": [
            {"type": "text", "text": prompt},
            {
                "type": "audio_url",
                "audio_url": {"url": "data:audio/wav;base64," + base64.b64encode(ref_wav).decode("ascii")},
                "role": "reference_audio",
            },
        ],
        "output_format": "wav",
        "audio_config": {"sample_rate": 48000},
        "include": ["subtitles.jsonl", "subtitles.srt"],
    }

    resp = httpx.post(
        base_url + GENERATION_PATH,
        json=payload,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=400,
    )
    if resp.status_code != 200:
        msg = resp.text[:300].replace(api_key, "***")
        sys.exit(f"Seed Audio 请求失败 HTTP {resp.status_code}: {msg}")

    data = resp.json()
    receipt = {
        "id": data.get("id"),
        "model": model_id,
        "usage": data.get("usage"),
        "types": list((data.get("content") or {}).keys()),
    }
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("[OK] 已收到回执:", receipt)

    audio_url = data["content"]["audios"][0]["url"]
    fetch_trusted(audio_url, raw_path, httpx)

    # Standardize to 48 kHz PCM s16le WAV (never overwrite existing files)
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-n", "-v", "error",
            "-i", str(raw_path), "-map", "0:a:0", "-ar", "48000", "-c:a", "pcm_s16le", str(out_path),
        ],
        check=True,
    )
    print(f"[OK] 已生成 48 kHz 干声母带：{out_path}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.exit(f"Seed Audio 配音已停止：{exc}")
