#!/usr/bin/env python3
"""Flow Talking Head Producer CLI.

Audio-first digital-human talking-head pipeline:
doctor -> check-photo -> plan -> prompt -> identify -> align -> render (720p/1080p + 1.2x).
All times are in seconds unless explicitly suffixed with _samples or _ms.
"""
import argparse
import difflib
from fractions import Fraction
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HZ = 48000
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "flow-talking-head" / "config.json"
RESIDUAL_WARN_MS = 180.0
MAX_BATCH_SHOTS = 5
SOFT_MAX_LINE_CHARS = 50
QUOTE_CHARS_RE = re.compile(r'[“”"\'「」『』]')


def _file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args, timeout=None):
    p = subprocess.run(
        list(map(str, args)),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
    )
    if p.returncode:
        err = p.stderr.decode(errors="replace")[-1200:]
        raise ValueError(err or f"{args[0]} 执行失败")
    return p.stdout


def ff(*args):
    return run("ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-n", *args)


def inp(path):
    return ["-protocol_whitelist", "file,pipe", "-i", str(Path(path).resolve())]


def probe(path, *extra):
    return json.loads(run("ffprobe", "-v", "error", *extra, "-of", "json", *inp(path)))


def write_json(path, data, overwrite=False):
    mode = "w" if overwrite else "x"
    with Path(path).open(mode, encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def load_config():
    cfg_path = Path(os.environ.get("FLOW_TALKING_HEAD_CONFIG", str(DEFAULT_CONFIG_PATH))).expanduser()
    if not cfg_path.is_file():
        return {}, None
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return (data if isinstance(data, dict) else {}), cfg_path
    except Exception:
        return {}, cfg_path


def find_ego_browser():
    found = shutil.which("ego-browser")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "ego-browser"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return None


def _has_module(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def doctor(strict=False, quiet=False):
    issues_core = []
    issues_full = []

    if sys.version_info < (3, 9):
        issues_core.append("需要 Python 3.9 或更新版")
    elif not quiet:
        print(f"[OK] Python {sys.version.split()[0]}")

    for name in ("ffmpeg", "ffprobe"):
        if not shutil.which(name):
            issues_core.append(f"缺少 {name}，请安装完整 FFmpeg 并加入 PATH")
        elif not quiet:
            ver = run(name, "-version").decode(errors="replace").splitlines()[0]
            print(f"[OK] {ver}")

    if not issues_core:
        for option, required in [
            ("-encoders", ["libx264", "aac"]),
            ("-bsfs", ["setts"]),
            ("-filters", ["atempo", "silencedetect", "setpts", "testsrc2"]),
        ]:
            found = run("ffmpeg", "-hide_banner", option).decode(errors="replace").split()
            for feature in required:
                if feature not in found:
                    issues_core.append(f"FFmpeg 缺少 {feature}，请更换完整构建")

    if issues_core:
        raise ValueError("；".join(issues_core))

    if quiet:
        return

    # Ego Lite browser check
    ego_bin = find_ego_browser()
    if not ego_bin:
        issues_full.append("未检测到 ego-browser（请安装 Ego Lite：https://lite.ego.app/ 并完成首次引导）")
        print("[MISSING] ego-browser — 请安装 Ego Lite (https://lite.ego.app/) 并完成引导")
    else:
        try:
            out = run(ego_bin, "skill", timeout=15).decode(errors="replace")
            if "[ego-browser:skill] end of guide" in out:
                print(f"[OK] ego-browser ({ego_bin})")
            else:
                issues_full.append("ego-browser skill 输出不完整，建议运行 ego-browser upgrade")
                print(f"[WARN] ego-browser ({ego_bin}) — skill 输出不完整")
        except Exception as exc:
            issues_full.append(f"ego-browser 调用失败：{exc}")
            print(f"[WARN] ego-browser ({ego_bin}) — 无法读取 skill 指南：{exc}")

    # Full-production Python packages
    pkg_map = [
        ("numpy", "numpy"),
        ("scipy", "scipy"),
        ("av", "av"),
        ("soundfile", "soundfile"),
        ("cv2", "opencv-python-headless"),
        ("faster_whisper", "faster-whisper"),
    ]
    missing_pip = []
    for mod, pip_name in pkg_map:
        if _has_module(mod):
            print(f"[OK] python:{mod}")
        else:
            missing_pip.append(pip_name)
            print(f"[MISSING] python:{mod} (pip install {pip_name})")
    if missing_pip:
        issues_full.append("缺少音画自动对齐依赖：" + ", ".join(missing_pip))
        print(f"    -> 一键补齐命令: {sys.executable} -m pip install " + " ".join(missing_pip))

    # Optional Seed Audio 1.5 TTS check
    cfg, cfg_path = load_config()
    has_httpx = _has_module("httpx")
    has_ark_env = bool(os.environ.get("ARK_API_KEY", "").strip())
    seed_cfg = cfg.get("seed_audio") if isinstance(cfg.get("seed_audio"), dict) else {}
    has_seed_cfg = bool(seed_cfg.get("secrets_json_path")) and Path(
        str(seed_cfg.get("secrets_json_path"))
    ).expanduser().is_file()
    if has_httpx and (has_ark_env or has_seed_cfg):
        src = "环境变量 ARK_API_KEY" if has_ark_env else "本机私密配置文件"
        print(f"[OK] Seed Audio 1.5 配音就绪（{src}，可选）")
    else:
        print("[OPTIONAL] Seed Audio 1.5 未配置（已有完整录音 voice.wav 可直接制作，或设置 ARK_API_KEY 启用）")

    if cfg_path:
        ego_prof = (cfg.get("ego") or {}).get("profile_name") or (cfg.get("ego") or {}).get("profile_id")
        prof_note = f"，已绑定 Ego 偏好配置：{ego_prof}" if ego_prof else ""
        print(f"[OK] 本机个人配置已加载：{cfg_path}{prof_note}")
    else:
        print(f"[INFO] 当前为通用公开模式（未检测到 {DEFAULT_CONFIG_PATH}）")

    if issues_full:
        print("\n[SUMMARY] 核心本地剪辑与离线练习：就绪；完整自动制作（Ego + 自动识别对齐）：尚缺以下项：")
        for item in issues_full:
            print(f"  - {item}")
        if strict:
            raise ValueError("完整生产环境未就绪：" + "；".join(issues_full))
    else:
        print("\n[SUMMARY] 全流程环境就绪（核心剪辑 + Ego 浏览器 + Whisper 识别 + 平滑音画对齐）。")


def local(folder, name):
    p = Path(folder) / name
    check(
        Path(name).name == name and p.is_file() and not p.is_symlink(),
        f"请把本地文件 {name} 放在工作目录内，使用普通文件名",
    )
    return p


def read_lines(folder):
    return [
        s.strip()
        for s in local(folder, "lines.txt").read_text(encoding="utf-8-sig").splitlines()
        if s.strip()
    ]


def audio_pcm_info(path):
    data = ff(*inp(path), "-map", "0:a:0", "-ar", HZ, "-ac", 1, "-f", "s16le", "-")
    check(len(data) > 0, "母带为空")
    return len(data) // 2, hashlib.sha256(data).hexdigest()


def audio_float32(path, rate=HZ):
    import numpy as np

    raw = ff(*inp(path), "-map", "0:a:0", "-ar", rate, "-ac", 1, "-f", "f32le", "-")
    return np.frombuffer(raw, dtype=np.float32)


def detect_speech_islands(path, db=-36.0, space_frames=13):
    """Detect spoken islands in seconds using 10ms RMS energy + morphological closing."""
    import numpy as np
    from scipy.ndimage import binary_closing, binary_opening

    x = audio_float32(path, HZ)
    n = len(x) // 480
    if n <= 0:
        return []
    rms = np.sqrt((x[: 480 * n].reshape(n, 480) ** 2).mean(1))
    mask = binary_closing(
        binary_opening(rms > 10 ** (db / 20.0), np.ones(2)),
        np.ones(space_frames),
        border_value=0,
    )
    edges = np.where(np.diff(np.r_[0, mask.astype(int), 0]) != 0)[0].reshape(-1, 2) / 100.0
    return [(round(float(a), 3), round(float(b), 3)) for a, b in edges if b - a >= 0.08]


def pauses(path):
    log = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "info",
            *inp(path),
            "-map",
            "0:a:0",
            "-af",
            "silencedetect=n=-36dB:d=0.18",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stderr.decode(errors="replace")
    times = [float(t) for t in re.findall(r"silence_(?:start|end): ([0-9.e+-]+)", log)]
    return [round((a + b) / 2, 4) for a, b in zip(times[::2], times[1::2])]


def check_photo(photo_path, out_path=None):
    p = Path(photo_path).resolve()
    check(p.is_file(), f"找不到人物照片：{p}")
    meta = probe(p, "-select_streams", "v:0", "-show_streams")
    streams = meta.get("streams") or []
    check(streams, "无法读取照片视频流")
    w, h = int(streams[0]["width"]), int(streams[0]["height"])
    ratio = w / h
    warnings = []
    if w < h:
        warnings.append(f"当前为竖图（{w}x{h}），横屏口播建议使用 16:9 横图（如 1920x1080 或 1280x720）")
    elif abs(ratio - 16 / 9) > 0.08:
        warnings.append(f"当前画幅比 {ratio:.3f} 与 16:9（1.778）差异较大，Flow 可能裁切构图")
    if w < 1280 or h < 720:
        warnings.append(f"分辨率偏低（{w}x{h}），建议至少 1280x720 清晰原图")
    print(f"照片尺寸: {w}x{h} (比例 {ratio:.3f})")
    for item in warnings:
        print(f"[WARN] {item}")
    if not warnings:
        print("[OK] 照片尺寸与 16:9 横屏口播匹配良好。")
    if out_path:
        dest = Path(out_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        ff(*inp(p), "-frames:v", 1, "-map_metadata", "-1", dest)
        print(f"[OK] 已生成去元数据工作副本：{dest}")


def _norm_text(text):
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", (text or "").lower()))


def _whisper_transcribe(media_path, model_name="small", language="zh"):
    from faster_whisper import WhisperModel

    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, info = model.transcribe(
        str(Path(media_path).resolve()),
        language=language,
        initial_prompt="以下是普通话简体中文口播，请使用简体中文转写。",
        word_timestamps=True,
        vad_filter=True,
        beam_size=5,
    )
    words = []
    seg_list = []
    for seg in segments:
        seg_list.append(
            {
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": seg.text.strip(),
            }
        )
        for w in seg.words or []:
            tok = _norm_text(w.word)
            if not tok:
                continue
            words.append(
                {
                    "word": w.word.strip(),
                    "norm": tok,
                    "start": round(float(w.start), 3),
                    "end": round(float(w.end), 3),
                }
            )
    full_text = "".join(s["text"] for s in seg_list)
    return {
        "file": Path(media_path).name,
        "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 3),
        "text": full_text,
        "norm": _norm_text(full_text),
        "segments": seg_list,
        "words": words,
    }


def _expand_char_timeline(words):
    """Expand word-level timestamps into per-character approximate timestamps."""
    chars = []
    for w in words:
        tok = w["norm"]
        if not tok:
            continue
        t0, t1 = float(w["start"]), float(w["end"])
        dt = max(0.01, t1 - t0) / len(tok)
        for i, ch in enumerate(tok):
            chars.append((ch, t0 + i * dt, t0 + (i + 1) * dt))
    return chars


def _auto_cuts_from_asr(asr_data, lines, total_seconds, speech_islands=None):
    """Align lines.txt sequentially to master Whisper word timestamps to find cut midpoints."""
    chars = _expand_char_timeline(asr_data["words"])
    check(len(chars) >= len(lines), "Whisper 识别字数过少，请检查母带音质或改用 --cuts 手动指定切点")
    full_asr_str = "".join(c[0] for c in chars)
    line_norms = [_norm_text(s) for s in lines]
    target_str = "".join(line_norms)
    sm = difflib.SequenceMatcher(None, target_str, full_asr_str, autojunk=False)

    # Map each target character index to best ASR char index
    t2a = {}
    for block in sm.get_matching_blocks():
        for k in range(block.size):
            t2a[block.a + k] = block.b + k

    spans = []
    cursor = 0
    for idx, norm in enumerate(line_norms):
        matched = [t2a[i] for i in range(cursor, cursor + len(norm)) if i in t2a]
        cursor += len(norm)
        check(matched, f"第 {idx + 1} 段在母带中未能自动匹配到对应台词，请改用 --cuts 手动指定")
        spans.append((chars[min(matched)][1], chars[max(matched)][2]))

    cuts = []
    for i in range(len(spans) - 1):
        end_prev = spans[i][1]
        start_next = spans[i + 1][0]
        mid = round((end_prev + start_next) / 2.0, 3)
        # Snap to natural gap between RMS speech islands if one sits nearby
        if speech_islands:
            gaps = [
                (a_end, b_start)
                for (_, a_end), (b_start, _) in zip(speech_islands, speech_islands[1:])
                if b_start > a_end
            ]
            best_gap = None
            best_dist = 0.45
            for g0, g1 in gaps:
                gmid = (g0 + g1) / 2.0
                if abs(gmid - mid) < best_dist:
                    best_dist = abs(gmid - mid)
                    best_gap = gmid
            if best_gap is not None:
                mid = round(best_gap, 3)
        check(0 < mid < total_seconds, f"第 {i + 1} 处自动切点越界：{mid}")
        cuts.append(mid)
    return cuts, spans


def _sanitize_line_for_flow(line):
    """Display-layer only: strip inner quotes so Flow sees strictly one outer quote pair."""
    cleaned = QUOTE_CHARS_RE.sub("", line or "")
    cleaned = re.sub(r"[，,]{2,}", "，", cleaned)
    return cleaned.strip()


def _validate_gesture_no_quotes(gesture, shot_idx):
    if gesture and QUOTE_CHARS_RE.search(gesture):
        raise ValueError(
            f"第 {shot_idx} 段 gesture 包含引号字符（{gesture}）。"
            "请去掉动作说明中的所有引号词（改为按时间/节奏描述），避免 Flow 将其误渲染为画面文字或字幕。"
        )


def _check_line_soft_warnings(lines):
    """Return advisory segmentation warnings (never blocks, never forces fixed seconds)."""
    warnings = []
    for idx, line in enumerate(lines, 1):
        norm_len = len(_norm_text(line))
        if norm_len > SOFT_MAX_LINE_CHARS:
            warnings.append(
                f"段 {idx:02} 共 {norm_len} 字（建议 ≤ {SOFT_MAX_LINE_CHARS} 字）："
                "若含多段并列列举，建议优先在 0.4s 以上自然换气处拆成两镜，降低模型跳词风险。"
            )
        # Detect repeated >=4 CJK-char phrase inside the same shot
        cjk = "".join(re.findall(r"[\u4e00-\u9fff]", line))
        found_rep = None
        for span in range(min(8, len(cjk) // 2), 3, -1):
            seen = {}
            for pos in range(0, len(cjk) - span + 1):
                sub = cjk[pos : pos + span]
                if sub in seen and pos >= seen[sub] + span:
                    found_rep = sub
                    break
                seen.setdefault(sub, pos)
            if found_rep:
                break
        if found_rep:
            warnings.append(
                f"段 {idx:02} 同镜内重复出现短语「{found_rep}」："
                "视频模型在同镜重复短语处较易自动去重，建议优先在两处之间的自然停顿处拆镜（若有意保留可忽略）。"
            )
    return warnings


def render_flow_prompt(info, shot_indices=None):
    all_shots = info["shots"]
    total_shots = len(all_shots)
    if shot_indices is not None:
        wanted = set(shot_indices)
        shots = [s for s in all_shots if s["index"] in wanted]
        check(shots, f"未在 plan.json 中找到指定段号：{sorted(wanted)}")
    else:
        shots = all_shots
    n = len(shots)
    header = (
        f"请直接生成 {n} 条互相独立的真人口播原片，每条各出一条，统一使用 Omni 1.2 Flash，16:9 横屏，720p。"
        "每一条都明确指定我在这次消息中附加的同一张原始人物照片为唯一的开始帧，使用 Frames to Video，"
        "只用开始帧，尾帧自由。每条各自从此原图开始，绝不用上一条或本对话之前生成的任何视频做参考，不加结束帧。无需其他素材和剪辑。\n"
        f"{n} 条都是原图中的同一位讲者，人物长相、发型、服装和环境完全沿用原图。单镜头，摄像机锁定，焦距、构图和白平衡不变。"
        "讲者看向镜头，像平时跟朋友自然聊天一样说话；表情随语气自然变化，整体动作幅度小、频率疏，不来回侧歪头。"
        "手势随重点偶尔出现，自然展开和收回，位于胸口以下。每段说完自然收口，保持轻微呼吸，手自然放松。"
        "纯实拍无字原片，画面任何区域严禁出现任何文字、字幕、标签、花字或图标，不要转场、音乐。"
        "单人普通话，发音清楚。每条必须逐字完整、一字不漏地说完各自台词引号里的全部文字且只说一遍，切勿跳过中间列举词或重复结尾词，动作说明和时间不朗读。"
    )
    rows = [header]
    for local_pos, s in enumerate(shots, 1):
        full_idx = s["index"]
        dur = s["recommended_flow_sec"]
        speak = round(max(1.5, s["until"] - s["start"]), 1)
        gesture = (s.get("gesture") or "").strip()
        _validate_gesture_no_quotes(gesture, full_idx)
        if gesture and gesture[-1] not in "。！？.!?":
            gesture += "。"
        is_final_shot = full_idx == total_shots
        tail_note = "说完自然收口，最后看镜头停留约半秒。" if is_final_shot else "说完自然收口并留出轻微呼吸。"
        safe_line = _sanitize_line_for_flow(s["line"])
        label = f"独立视频{local_pos}" if shot_indices is None else f"独立视频{local_pos}（原第{full_idx}段）"
        row = (
            f"{label}，{dur}秒。开头半秒内开始，用约{speak}秒平稳说完。{gesture}{tail_note}"
            f"台词：“{safe_line}”"
        )
        check(
            row.count("“") == 1 and row.count("”") == 1,
            f"第 {full_idx} 段生成的提示词引号数量异常（应严格仅保留台词外层一对引号）",
        )
        rows.append(row)
    return "\n".join(rows) + "\n"


def plan(folder, cuts, use_whisper=False, whisper_model="small", lead=0.0, tail=0.0, force=False):
    folder = Path(folder).resolve()
    voice = local(folder, "voice.wav")
    photo = local(folder, "photo.png")
    ff(*inp(photo), "-map", "0:v:0", "-frames:v", 1, "-f", "null", "-")
    lines = read_lines(folder)
    samples, digest = audio_pcm_info(voice)
    seconds = samples / HZ
    pause_list = pauses(voice)
    print(f"母带秒数: {seconds:.3f}s ({samples} samples)")
    print(f"候选停顿中点（秒）: {pause_list}")

    islands = None
    if _has_module("numpy") and _has_module("scipy"):
        islands = detect_speech_islands(voice)
        print(f"检测到语音段落数: {len(islands)}")

    if not cuts and len(lines) > 1:
        if use_whisper:
            check(_has_module("faster_whisper"), "启用 --whisper 需要安装 faster-whisper")
            print(f"正在用 faster-whisper ({whisper_model}) 识别母带并自动定位分段切点...")
            asr = _whisper_transcribe(voice, model_name=whisper_model)
            write_json(folder / "master_asr.json", asr, overwrite=True)
            cuts, spans = _auto_cuts_from_asr(asr, lines, seconds, speech_islands=islands)
            print("自动识别分段切点:", cuts)
            for idx, (a, b) in enumerate(spans, 1):
                print(f"  段 {idx}: 说话约 {a:.2f}s–{b:.2f}s")
        else:
            print("尚未写计划。可加 --whisper 自动按台词切分，或试听后用 --cuts 指定段间秒数（数量比段数少一）。")
            return

    check(lines and len(cuts) == len(lines) - 1, "每行一段，请用 --cuts 指定段间秒数，数量比段数少一")
    bounds = [0.0, *cuts, seconds]
    shots = []
    for i, (line, a, b) in enumerate(zip(lines, bounds, bounds[1:]), 1):
        check(b > a, "切点须递增且在母带内")
        rec_sec = max(4, math.ceil(b - a + 0.8))
        shots.append(
            dict(
                index=i,
                line=line,
                start=round(a, 4),
                until=round(b, 4),
                recommended_flow_sec=rec_sec,
                gesture="",
                clip=f"{i:02}.mp4",
                hd=f"{i:02}-hd.mp4",
                first=0,
                stop=None,
                anchors_sec=[],
                anchors=[],
            )
        )
        print(f"{i:02}  {a:.3f}–{b:.3f}s (长 {b - a:.2f}s)  建议申请 {rec_sec} 秒  {line}")

    plan_data = dict(
        version=2,
        audio_sha256=digest,
        audio_seconds=round(seconds, 6),
        lead=lead,
        tail=tail,
        speed=1.2,
        solver="lsq_linear",
        shots=shots,
    )
    write_json(folder / "plan.json", plan_data, overwrite=force)
    prompt_path = folder / "flow_prompt_draft.txt"
    prompt_path.write_text(render_flow_prompt(plan_data), encoding="utf-8")
    print(f"[OK] 已写入 {folder / 'plan.json'} 与 Flow 提示词草稿 {prompt_path}")
    for w in _check_line_soft_warnings(lines):
        print(f"[WARN] {w}")


def write_prompt_cmd(folder, out_path=None, batch_size=MAX_BATCH_SHOTS, shots=None):
    folder = Path(folder).resolve()
    info = json.loads(local(folder, "plan.json").read_text(encoding="utf-8"))
    check(batch_size >= 1, "batch-size 须为正整数")
    if shots:
        text = render_flow_prompt(info, shot_indices=shots)
        dest = Path(out_path).resolve() if out_path else (folder / "flow_prompt_subset.txt")
        dest.write_text(text, encoding="utf-8")
        print(f"[OK] 已生成定向补拍/子集 Flow 指令（{len(shots)} 段）：{dest}")
        print(text)
        return

    text = render_flow_prompt(info)
    dest = Path(out_path).resolve() if out_path else (folder / "flow_prompt.txt")
    dest.write_text(text, encoding="utf-8")
    print(f"[OK] 已生成完整 Flow 拍摄指令：{dest}")

    all_indices = [s["index"] for s in info["shots"]]
    if not out_path and len(all_indices) > batch_size:
        batches = [all_indices[i : i + batch_size] for i in range(0, len(all_indices), batch_size)]
        print(
            f"[INFO] 共 {len(all_indices)} 段，超过单对话上限 {batch_size} 段；"
            f"已自动拆分 {len(batches)} 个独立批次文件（请每批在同项目新开干净对话并重新附同一张原图）："
        )
        for bi, b_idx in enumerate(batches, 1):
            b_path = folder / f"flow_prompt_batch{bi}.txt"
            b_path.write_text(render_flow_prompt(info, shot_indices=b_idx), encoding="utf-8")
            print(f"  - {b_path.name}（第 {b_idx[0]}–{b_idx[-1]} 段，共 {len(b_idx)} 条）")
    else:
        print(text)


def frames_meta(path, size):
    meta = probe(
        path,
        "-select_streams",
        "v:0",
        "-show_streams",
        "-show_frames",
        "-show_entries",
        "stream=width,height,avg_frame_rate:frame=best_effort_timestamp_time",
    )
    stream = meta["streams"][0]
    check((stream["width"], stream["height"]) == size, f"{Path(path).name} 分辨率应为 {size}")
    fps = Fraction(stream["avg_frame_rate"])
    times = [float(f["best_effort_timestamp_time"]) for f in meta["frames"]]
    check(
        times and all(abs(t - i / float(fps)) < 0.002 for i, t in enumerate(times)),
        f"{Path(path).name} 需要从零开始的恒帧率原片",
    )
    return fps, len(times)


def _build_identify_sheet(mapped_entries, out_path):
    """Build a 4-frame-per-clip visual inspection contact sheet from mapped source videos."""
    if not (_has_module("cv2") and _has_module("numpy")):
        print("[INFO] 未安装 cv2/numpy，已跳过 identify 抽帧质检拼图（不影响主流程）。")
        return None
    import cv2
    import numpy as np

    rows = []
    for shot_idx, src_path in mapped_entries:
        cap = cv2.VideoCapture(str(src_path))
        if not cap.isOpened():
            print(f"[WARN] 无法打开 {src_path.name} 进行抽帧质检。")
            cap.release()
            continue
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        if n <= 0:
            cap.release()
            continue
        frames = []
        for frac in (0.18, 0.45, 0.72, 0.92):
            fi = min(n - 1, max(0, int(n * frac)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
            ok, img = cap.read()
            if not ok or img is None:
                img = np.zeros((216, 384, 3), dtype=np.uint8)
                label = f"S{shot_idx:02} f{fi} ERR"
            else:
                img = cv2.resize(img, (384, 216), interpolation=cv2.INTER_AREA)
                label = f"S{shot_idx:02} f{fi} ({fi / fps:.1f}s)"
            cv2.rectangle(img, (4, 4), (175, 28), (0, 0, 0), -1)
            cv2.putText(img, label, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1)
            frames.append(img)
        cap.release()
        rows.append(np.hstack(frames))

    if not rows:
        print("[WARN] 未能生成 identify 抽帧质检拼图（无可用解码帧）。")
        return None
    ok = cv2.imwrite(str(out_path), np.vstack(rows), [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    if not ok:
        print(f"[WARN] 写入抽帧质检拼图失败：{out_path}")
        return None
    print(f"[OK] 已生成逐段抽帧质检拼图（请一眼核查有无画面杂字、变形或异常）：{out_path}")
    return str(out_path)


def identify(folder, raw_files, model_name="small", apply_copy=False, force=False):
    check(_has_module("faster_whisper"), "identify 需要 faster-whisper")
    folder = Path(folder).resolve()
    info = json.loads(local(folder, "plan.json").read_text(encoding="utf-8"))
    shots = info["shots"]
    paths = [Path(p).resolve() for p in raw_files]
    check(len(paths) == len(shots), f"传入原片数量({len(paths)})与计划段数({len(shots)})不一致（每段请仅传入 1 个已选版本）")
    for p in paths:
        check(p.is_file(), f"找不到原片：{p}")

    clips_data = []
    for p in paths:
        fps, count = frames_meta(p, (1280, 720))
        asr = _whisper_transcribe(p, model_name=model_name)
        islands = detect_speech_islands(p) if (_has_module("numpy") and _has_module("scipy")) else []
        clips_data.append(
            {
                "source_path": str(p),
                "source_name": p.name,
                "sha256": _file_sha256(p),
                "fps": str(fps),
                "frames": count,
                "duration": round(count / float(fps), 3),
                "islands": islands,
                "asr": asr,
            }
        )

    # Similarity matrix (shot i vs clip j)
    n = len(shots)
    sim = [[0.0] * n for _ in range(n)]
    for i, s in enumerate(shots):
        target = _norm_text(s["line"])
        for j, c in enumerate(clips_data):
            cand = c["asr"]["norm"]
            sim[i][j] = difflib.SequenceMatcher(None, target, cand, autojunk=False).ratio()

    if _has_module("scipy"):
        import numpy as np
        from scipy.optimize import linear_sum_assignment

        row_ind, col_ind = linear_sum_assignment(-np.array(sim))
        mapping = {int(r): int(c) for r, c in zip(row_ind, col_ind)}
    else:
        import itertools

        check(n <= 8, "未安装 scipy 且段数超过 8，请安装 scipy 后再运行 identify")
        best_perm = max(itertools.permutations(range(n)), key=lambda perm: sum(sim[i][perm[i]] for i in range(n)))
        mapping = {i: best_perm[i] for i in range(n)}

    result = {}
    warnings = []
    mapped_for_sheet = []
    print("=== 自动认领与台词质检 ===")
    for i, s in enumerate(shots):
        col = mapping[i]
        c = clips_data[col]
        score = round(sim[i][col], 3)
        other_scores = [sim[i][j] for j in range(n) if j != col]
        second_best = max(other_scores) if other_scores else 0.0
        clip_name = s["clip"]
        clip_dur = c["duration"]
        last_speech = c["islands"][-1][1] if c["islands"] else (
            c["asr"]["words"][-1]["end"] if c["asr"]["words"] else 0.0
        )
        tail_margin = round(clip_dur - last_speech, 3)
        flags = []
        if score < 0.72:
            flags.append(f"台词相似度偏低({score})，请核对是否错读或漏词")
        if other_scores and second_best >= score - 0.05:
            flags.append(f"存在近分候选({second_best:.3f} vs {score:.3f})，若含重复/相近台词请人工复核归属")
        if tail_margin < 0.12:
            flags.append(f"末字距片尾仅 {tail_margin:.2f}s，可能截尾")
        print(
            f"段 {i + 1:02} -> {clip_name} <= {c['source_name']} "
            f"(时长 {clip_dur:.2f}s/{c['frames']}帧, 相似度 {score}, 尾余量 {tail_margin:.2f}s)"
        )
        print(f"    目标: {s['line']}")
        print(f"    实听: {c['asr']['text']}")
        for fl in flags:
            print(f"    [WARN] {fl}")
            warnings.append(f"段 {i + 1:02}: {fl}")

        mapped_for_sheet.append((i + 1, Path(c["source_path"])))
        result[clip_name] = {
            "shot_index": i + 1,
            "source_name": c["source_name"],
            "sha256": c["sha256"],
            "similarity": score,
            "fps": c["fps"],
            "frames": c["frames"],
            "duration": clip_dur,
            "tail_margin": tail_margin,
            "islands": c["islands"],
            "asr": c["asr"],
        }
        if apply_copy:
            dst = folder / clip_name
            if dst.exists() and not force:
                check(
                    _file_sha256(dst) == c["sha256"],
                    f"{dst.name} 已存在且内容不同，如需覆盖请加 --force",
                )
            else:
                shutil.copy2(c["source_path"], dst)

    sheet_name = "identify_clips_sheet.jpg" if apply_copy else "identify_preview_sheet.jpg"
    _build_identify_sheet(mapped_for_sheet, folder / sheet_name)

    if apply_copy:
        write_json(folder / "clips_asr.json", result, overwrite=True)
        print(f"[OK] 已按顺序复制原片到 {folder}（01.mp4..{n:02}.mp4），并保存 clips_asr.json")
    else:
        write_json(folder / "identify_preview.json", result, overwrite=True)
        print("[INFO] 预览模式未复制文件、未覆写 clips_asr.json（结果已存 identify_preview.json）。核对无误后加 --apply 正式写入。")


def _snap_to_island_edge(t, islands, is_start, max_delta=0.16):
    best = t
    best_d = max_delta
    for a, b in islands:
        edge = a if is_start else b
        d = abs(edge - t)
        if d < best_d:
            best_d = d
            best = edge
    return round(best, 3)


def _extract_segment_anchors(clip_asr, clip_islands, master_words_seg, master_islands_seg, clip_dur, seg_start, seg_end):
    """Extract clean, monotonic (clip_sec, master_sec) dialogue anchor pairs."""
    c_chars = _expand_char_timeline(clip_asr["words"])
    m_chars = _expand_char_timeline(master_words_seg)
    if len(c_chars) < 3 or len(m_chars) < 3:
        return []

    c_str = "".join(c[0] for c in c_chars)
    m_str = "".join(c[0] for c in m_chars)
    sm = difflib.SequenceMatcher(None, c_str, m_str, autojunk=False)

    raw_pairs = []
    for blk in sm.get_matching_blocks():
        if blk.size < 2:
            continue
        # Block start
        ct0, mt0 = c_chars[blk.a][1], m_chars[blk.b][1]
        # Block end
        ct1, mt1 = c_chars[blk.a + blk.size - 1][2], m_chars[blk.b + blk.size - 1][2]
        raw_pairs.append((ct0, mt0, True))
        if blk.size >= 8:
            # Add interior checkpoints every ~6 chars for long unbroken clauses
            step = max(5, blk.size // max(2, blk.size // 6))
            for off in range(step, blk.size - 2, step):
                raw_pairs.append((c_chars[blk.a + off][1], m_chars[blk.b + off][1], None))
        raw_pairs.append((ct1, mt1, False))

    # Snap clause start/end anchors to precise 10ms RMS speech island boundaries when close
    snapped = []
    for ct, mt, is_start in raw_pairs:
        if is_start is not None:
            ct = _snap_to_island_edge(ct, clip_islands, is_start)
            mt = _snap_to_island_edge(mt, master_islands_seg, is_start)
        if 0.02 <= ct <= clip_dur - 0.02 and seg_start + 0.01 <= mt <= seg_end - 0.01:
            snapped.append((round(ct, 3), round(mt, 3)))

    # Sort and filter strictly monotonic with reasonable local speed & min spacing
    snapped.sort(key=lambda pair: (pair[0], pair[1]))
    dedup = []
    for ct, mt in snapped:
        if not dedup:
            dedup.append((ct, mt))
            continue
        pct, pmt = dedup[-1]
        dc, dm = ct - pct, mt - pmt
        if dc < 0.22 or dm < 0.22:
            continue
        local_speed = dc / dm
        if 0.72 <= local_speed <= 1.38:
            dedup.append((ct, mt))
    return dedup


def solve_lsq_segment(left_frame, right_frame, fps, start_sec, stop_sec, anchors_sec, min_speed=0.90, max_speed=1.12):
    """Exact regularized bounded linear least squares VFR solver (from proven edit.py)."""
    import numpy as np
    from scipy.optimize import lsq_linear

    fps_f = float(fps)
    dx = (right_frame - left_frame) / fps_f
    dur_target = stop_sec - start_sec
    check(dx > 0 and dur_target > 0, "段时长必须为正")
    avg_speed = dx / dur_target
    check(
        min_speed - 0.005 <= avg_speed <= max_speed + 0.005,
        f"整段平均倍速 {avg_speed:.3f} 超出允许范围 [{min_speed}, {max_speed}]，请检查裁帧或重拍",
    )

    n_knots = max(2, round(dx / 0.45) + 1)
    knots = np.linspace(0.0, dx, n_knots)
    h = float(knots[1] - knots[0])

    def slopes(xx):
        return np.clip(np.asarray(xx, dtype=float)[:, None] - knots[None, :-1], 0.0, h)

    m_eye = np.eye(len(knots) - 1)
    a_rows = []
    b_rows = []

    xs = []
    ys = []
    ws = []
    for item in anchors_sec:
        cx = float(item[0]) - left_frame / fps_f
        my = float(item[1]) - start_sec
        w = float(item[2]) if len(item) >= 3 else 1.0
        if 0.0 < cx < dx and 0.0 < my < dur_target:
            xs.append(cx)
            ys.append(my)
            ws.append(w)

    if xs:
        x_arr = np.array(xs, dtype=float)
        y_arr = np.array(ys, dtype=float)
        w_arr = np.array(ws, dtype=float)
        a_rows.append(slopes(x_arr) * w_arr[:, None])
        b_rows.append(y_arr * w_arr)

    if len(m_eye) > 1:
        a_rows.append(np.diff(m_eye, axis=0) * 0.58)
        b_rows.append(np.zeros(len(m_eye) - 1))
    a_rows.append(m_eye * 0.18)
    b_rows.append(np.ones(len(m_eye)) * 0.18)
    a_rows.append(slopes([dx]) * 200.0)
    b_rows.append(np.array([dur_target * 200.0]))

    a_mat = np.vstack(a_rows)
    b_vec = np.concatenate(b_rows)
    z = lsq_linear(a_mat, b_vec, bounds=(1.0 / max_speed, 1.0 / min_speed), tol=1e-10).x
    z *= dur_target / float(z.sum() * h)

    frame_t = np.arange(right_frame - left_frame, dtype=float) / fps_f
    pts_sec = slopes(frame_t) @ z + start_sec
    if xs:
        raw_res_ms = (slopes(np.array(xs)) @ z - np.array(ys)) * 1000.0
        residuals_ms = raw_res_ms.round().astype(int).tolist()
        abs_raw = np.abs(raw_res_ms)
        worst_idx = int(np.argmax(abs_raw))
        max_abs_ms = float(abs_raw[worst_idx])
        med_abs_ms = float(np.median(abs_raw))
        worst_master_sec = round(float(ys[worst_idx] + start_sec), 3)
        residual_status = "warn" if max_abs_ms > RESIDUAL_WARN_MS else "ok"
    else:
        residuals_ms = []
        max_abs_ms = None
        med_abs_ms = None
        worst_master_sec = None
        residual_status = "unverified"
    speeds = (1.0 / z).tolist()
    return pts_sec, {
        "times": [round(float(v), 4) for v in knots.tolist()],
        "speeds": [round(float(v), 4) for v in speeds],
        "speed_range": [round(float(min(speeds)), 3), round(float(max(speeds)), 3)],
        "speech_offset_ms": residuals_ms,
        "valid_anchors": len(xs),
        "max_abs_ms": round(max_abs_ms, 2) if max_abs_ms is not None else None,
        "max_abs_ms_exact": max_abs_ms,
        "median_abs_ms": round(med_abs_ms, 2) if med_abs_ms is not None else None,
        "worst_master_sec": worst_master_sec,
        "residual_status": residual_status,
    }


def _refine_seam_stop_frame(
    clip_path, first, stop, count, fps_f, c_last_speech, seg_start_eff, seg_end_eff,
    anchors, base_diag, min_speed, max_speed, is_last_shot=False, audio_sec=0.0, m_last_speech=0.0
):
    """Within confirmed post-speech silence, gently prefer a calm open-eyed closed-mouth frame near stop.

    Uses proximity to frame[0] (the clean reference photo) + local inter-frame stability on the
    center-upper ROI. Never trims spoken speech, never drops valid anchors, never degrades sync > 15ms.
    """
    if not (_has_module("cv2") and _has_module("numpy")) or count < 8:
        return stop, seg_end_eff, base_diag, False

    min_stop = max(first + 4, int(math.ceil((c_last_speech + 0.12) * fps_f)))
    if anchors:
        last_anchor_frame = int(math.floor(max(a[0] for a in anchors) * fps_f)) + 2
        min_stop = max(min_stop, last_anchor_frame)
    lo = max(min_stop, stop - 4)
    hi = min(count, stop + 4)
    if hi - lo < 1:
        return stop, seg_end_eff, base_diag, False

    import cv2
    import numpy as np

    cap = cv2.VideoCapture(str(clip_path))
    if not cap.isOpened():
        cap.release()
        return stop, seg_end_eff, base_diag, False

    ok0, f0 = cap.read()
    if not ok0 or f0 is None:
        cap.release()
        return stop, seg_end_eff, base_diag, False

    h, w = f0.shape[:2]
    y0, y1 = int(h * 0.08), int(h * 0.56)
    x0, x1 = int(w * 0.30), int(w * 0.70)
    ref_roi = cv2.cvtColor(cv2.resize(f0[y0:y1, x0:x1], (160, 160)), cv2.COLOR_BGR2GRAY).astype(np.float32)

    grab_lo = max(0, lo - 2)
    grab_hi = min(count - 1, hi)
    rois = {}
    cap.set(cv2.CAP_PROP_POS_FRAMES, grab_lo)
    for fi in range(grab_lo, grab_hi + 1):
        ok, img = cap.read()
        if not ok or img is None:
            break
        rois[fi] = cv2.cvtColor(cv2.resize(img[y0:y1, x0:x1], (160, 160)), cv2.COLOR_BGR2GRAY).astype(np.float32)
    cap.release()

    if (stop - 1) not in rois:
        return stop, seg_end_eff, base_diag, False

    def score_frame(fi):
        cur = rois[fi]
        d_ref = float(np.mean(np.abs(cur - ref_roi)))
        nbrs = [rois[k] for k in (fi - 1, fi + 1) if k in rois]
        d_loc = float(np.mean([np.mean(np.abs(cur - nb)) for nb in nbrs])) if nbrs else 0.0
        return d_ref + 0.5 * d_loc

    base_max_ms = base_diag.get("max_abs_ms_exact")
    base_valid = base_diag.get("valid_anchors", 0)
    best = (score_frame(stop - 1), stop, seg_end_eff, base_diag)

    for cand_stop in range(lo, hi + 1):
        if cand_stop == stop or (cand_stop - 1) not in rois:
            continue
        cand_end_eff = seg_end_eff
        if is_last_shot:
            tail_in_clip = cand_stop / fps_f - c_last_speech
            cand_tail = round(max(0.0, tail_in_clip - (audio_sec - m_last_speech)), 3)
            cand_end_eff = audio_sec + cand_tail
        dur_target = cand_end_eff - seg_start_eff
        if dur_target <= 0:
            continue
        avg_spd = ((cand_stop - first) / fps_f) / dur_target
        if not (min_speed <= avg_spd <= max_speed):
            continue
        try:
            _, c_diag = solve_lsq_segment(
                first, cand_stop, fps_f, seg_start_eff, cand_end_eff, anchors,
                min_speed=min_speed, max_speed=max_speed,
            )
        except ValueError:
            continue
        if c_diag.get("valid_anchors", 0) < base_valid:
            continue
        c_max_ms = c_diag.get("max_abs_ms_exact")
        if base_max_ms is not None and c_max_ms is not None and c_max_ms > base_max_ms + 15.0:
            continue
        sc = score_frame(cand_stop - 1) + 0.08 * abs(cand_stop - stop)
        if sc < best[0] - 0.15:
            best = (sc, cand_stop, cand_end_eff, c_diag)

    changed = best[1] != stop
    return best[1], best[2], best[3], changed


def align(folder, model_name="small", min_speed=0.90, max_speed=1.12, dry_run=False):
    for mod in ("numpy", "scipy", "faster_whisper"):
        check(_has_module(mod), f"align 需要 {mod}")
    folder = Path(folder).resolve()
    info = json.loads(local(folder, "plan.json").read_text(encoding="utf-8"))
    voice = local(folder, "voice.wav")
    n_samples, digest = audio_pcm_info(voice)
    check(digest == info["audio_sha256"], "母带已变化，请重新运行 plan")
    audio_sec = n_samples / HZ

    # Load or compute master ASR
    master_asr_path = folder / "master_asr.json"
    if master_asr_path.is_file():
        master_asr = json.loads(master_asr_path.read_text(encoding="utf-8"))
    else:
        print(f"正在用 faster-whisper ({model_name}) 识别母带词级时间戳...")
        master_asr = _whisper_transcribe(voice, model_name=model_name)
        write_json(master_asr_path, master_asr, overwrite=True)
    master_islands = detect_speech_islands(voice)

    # Load or compute clips ASR
    clips_asr_path = folder / "clips_asr.json"
    clips_asr = json.loads(clips_asr_path.read_text(encoding="utf-8")) if clips_asr_path.is_file() else {}

    shots = info["shots"]
    seg_starts = [0.0] + [float(s["until"]) for s in shots[:-1]]
    seg_ends = [float(s["until"]) for s in shots]

    lead_sec = float(info.get("lead", 0.0))
    tail_sec = float(info.get("tail", 0.0))

    print("=== 自动提取音画锚点并求解平滑 VFR 时间映射 ===")
    residual_alerts = []
    for idx, s in enumerate(shots):
        clip_path = local(folder, s["clip"])
        fps, count = frames_meta(clip_path, (1280, 720))
        fps_f = float(fps)
        clip_dur = count / fps_f
        clip_sha = _file_sha256(clip_path)

        c_entry = clips_asr.get(s["clip"])
        cache_ok = bool(c_entry and "asr" in c_entry and c_entry.get("sha256") == clip_sha)
        if not cache_ok:
            if c_entry and c_entry.get("sha256") and c_entry.get("sha256") != clip_sha:
                print(f"  检测到 {s['clip']} 原片已更换，重新识别音频...")
            else:
                print(f"  识别 {s['clip']} 原片音频...")
            c_asr = _whisper_transcribe(clip_path, model_name=model_name)
            c_islands = detect_speech_islands(clip_path)
            clips_asr[s["clip"]] = {
                "shot_index": idx + 1,
                "sha256": clip_sha,
                "fps": str(fps),
                "frames": count,
                "duration": round(clip_dur, 3),
                "islands": c_islands,
                "asr": c_asr,
            }
        else:
            c_asr = c_entry["asr"]
            c_islands = c_entry.get("islands") or detect_speech_islands(clip_path)

        m_start = seg_starts[idx]
        m_end = seg_ends[idx]
        m_words_seg = [
            w for w in master_asr["words"] if w["end"] >= m_start - 0.15 and w["start"] <= m_end + 0.15
        ]
        m_islands_seg = [
            (max(a, m_start), min(b, m_end))
            for a, b in master_islands
            if b > m_start + 0.02 and a < m_end - 0.02
        ]

        anchors = _extract_segment_anchors(
            c_asr, c_islands, m_words_seg, m_islands_seg, clip_dur, m_start, m_end
        )

        # Smart trim & lead/tail calculation so average speed stays comfortably near 1.0x
        c_first_speech = c_islands[0][0] if c_islands else (anchors[0][0] if anchors else 0.4)
        c_last_speech = c_islands[-1][1] if c_islands else (anchors[-1][0] if anchors else clip_dur - 0.3)
        m_first_speech = m_islands_seg[0][0] if m_islands_seg else (anchors[0][1] if anchors else m_start + 0.2)
        m_last_speech = m_islands_seg[-1][1] if m_islands_seg else (anchors[-1][1] if anchors else m_end - 0.2)

        first = 0
        stop = count

        if idx == 0:
            # Keep natural opening breath (<= 0.75s) before first word and set master lead accordingly
            max_opening = 0.75
            if c_first_speech > max_opening:
                first = max(0, int(round((c_first_speech - max_opening) * fps_f)))
            opening_in_clip = c_first_speech - first / fps_f
            lead_sec = round(max(0.0, opening_in_clip - m_first_speech), 3)
            seg_start_eff = -lead_sec
        else:
            seg_start_eff = m_start
            # Trim excess leading silence before speech if clip leads more than master pause
            desired_lead = max(0.15, m_first_speech - m_start)
            excess_head = c_first_speech - desired_lead
            if excess_head > 0.15:
                first = min(int(round(excess_head * fps_f)), max(0, int((c_first_speech - 0.12) * fps_f)))

        # Trim excess trailing silence after last speech while keeping natural mouth closure
        if idx == len(shots) - 1:
            # Keep 0.45–0.75s resting gaze at end of final shot
            clip_tail = clip_dur - c_last_speech
            keep_tail = min(max(0.35, clip_tail), 0.75)
            stop = min(count, max(first + 4, int(round((c_last_speech + keep_tail) * fps_f))))
            tail_in_clip = stop / fps_f - c_last_speech
            tail_sec = round(max(0.0, tail_in_clip - (audio_sec - m_last_speech)), 3)
            seg_end_eff = audio_sec + tail_sec
        else:
            desired_tail = max(0.12, m_end - m_last_speech)
            target_stop_sec = c_last_speech + desired_tail
            if target_stop_sec < clip_dur - 0.08:
                stop = min(count, max(first + 4, int(round(target_stop_sec * fps_f))))
            seg_end_eff = m_end

        # Ensure overall segment average speed fits within [min_speed, max_speed]
        dur_target = seg_end_eff - seg_start_eff
        cur_dur = (stop - first) / fps_f
        if cur_dur / dur_target > max_speed - 0.01:
            need_frames = int(math.floor(dur_target * (max_speed - 0.02) * fps_f))
            # Prefer trimming from tail/head outside speech
            excess_frames = (stop - first) - need_frames
            max_tail_trim = max(0, stop - int(math.ceil((c_last_speech + 0.08) * fps_f)))
            t_trim = min(excess_frames, max_tail_trim)
            stop -= t_trim
            excess_frames -= t_trim
            if excess_frames > 0:
                max_head_trim = max(0, int(math.floor((c_first_speech - 0.06) * fps_f)) - first)
                h_trim = min(excess_frames, max_head_trim)
                first += h_trim
        elif cur_dur / dur_target < min_speed + 0.01:
            # Expand back toward full clip bounds if needed
            need_frames = int(math.ceil(dur_target * (min_speed + 0.02) * fps_f))
            short_frames = need_frames - (stop - first)
            add_tail = min(short_frames, count - stop)
            stop += add_tail
            short_frames -= add_tail
            if short_frames > 0:
                add_head = min(short_frames, first)
                first -= add_head

        # Solve initial curve, then gently refine seam end-frame inside safe post-speech silence
        _, diag = solve_lsq_segment(
            first, stop, fps, seg_start_eff, seg_end_eff, anchors, min_speed=min_speed, max_speed=max_speed
        )
        orig_stop = stop
        stop, seg_end_eff, diag, seam_refined = _refine_seam_stop_frame(
            clip_path, first, stop, count, fps_f, c_last_speech, seg_start_eff, seg_end_eff,
            anchors, diag, min_speed, max_speed,
            is_last_shot=(idx == len(shots) - 1), audio_sec=audio_sec, m_last_speech=m_last_speech,
        )
        if idx == len(shots) - 1 and seam_refined:
            tail_sec = round(max(0.0, seg_end_eff - audio_sec), 3)

        seam_note = f"（接缝静音帧微调 {orig_stop}->{stop}）" if seam_refined else ""
        if diag["residual_status"] == "unverified":
            res_str = "未评估（有效锚点 0 个，须人工核验口型）"
            residual_alerts.append(f"段 {idx + 1:02} ({s['clip']}): 有效锚点 0 个，音频拟合未评估")
        else:
            res_str = f"同期声拟合残差中位/最大 {diag['median_abs_ms']:.0f}/{diag['max_abs_ms']:.1f} ms"
            if diag["residual_status"] == "warn":
                residual_alerts.append(
                    f"段 {idx + 1:02} ({s['clip']}): 最大残差 {diag['max_abs_ms']:.1f} ms > {RESIDUAL_WARN_MS:.0f} ms"
                    f"（最差处母带 {diag['worst_master_sec']}s，有效锚点 {diag['valid_anchors']} 个）"
                )
        print(
            f"  段 {idx + 1:02} ({s['clip']}): 帧 [{first}, {stop})/{count}{seam_note}, "
            f"有效锚点 {diag['valid_anchors']}/{len(anchors)} 个, 速度区间 {diag['speed_range']}, {res_str}"
        )
        s["first"] = int(first)
        s["stop"] = int(stop)
        s["anchors_sec"] = [[round(a, 3), round(b, 3)] for a, b in anchors]

    if residual_alerts:
        print("\n[WARN] 以下段落同期声-母带拟合残差偏大或未评估（请务必先看 720p 预览并按需调锚点/补拍，确认后再进官方 1080p）：")
        for alert in residual_alerts:
            print(f"  - {alert}")

    write_json(clips_asr_path, clips_asr, overwrite=True)
    info["lead"] = round(lead_sec, 4)
    info["tail"] = round(tail_sec, 4)
    info["min_speed"] = float(min_speed)
    info["max_speed"] = float(max_speed)
    info["solver"] = "lsq_linear"
    if not dry_run:
        write_json(folder / "plan.json", info, overwrite=True)
        print(f"[OK] 已更新 {folder / 'plan.json'}（lead={info['lead']}s, tail={info['tail']}s）")
    else:
        print("[INFO] dry-run 模式，未修改 plan.json。")


def tiny(p):
    return ff(
        *inp(p),
        "-map",
        "0:v:0",
        "-vf",
        "scale=32:18:flags=area,format=gray",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-",
    )


def match_hd(low, high, count, candidates):
    """Coarse same-frame & cross-segment verification for official 1080p HD clips."""
    a, b = candidates[low], tiny(high)
    stride = 32 * 18
    check(len(a) == len(b) == count * stride, f"{high.name} 高清替换解码帧数与 720p 原片不同")

    def distance(shift):
        x = a[stride:-stride]
        y = b[(1 + shift) * stride : (count - 1 + shift) * stride]
        return sum(abs(m - n) for m, n in zip(x, y)) / len(x)

    scores = [distance(k) for k in (-1, 0, 1)]
    for other, thumb in candidates.items():
        if other != low and len(thumb) == len(b):
            error = sum(
                abs(m - n) for m, n in zip(thumb[stride:-stride], b[stride:-stride])
            ) / (len(b) - 2 * stride)
            check(error + 0.03 >= scores[1], f"{high.name} 更像 {other.name}，请核对段号")
    check(
        scores[1] <= 10 and scores[1] <= min(scores) + 0.01,
        f"{high.name} 画面差异或错位，核对下载顺序和首尾帧 {scores}",
    )
    print(f"  [HD MATCH] {high.name} 相邻帧差 (-1, 0, +1): {[round(s, 3) for s in scores]}")


def build_timeline(folder, info, hd, solver="auto"):
    voice = local(folder, "voice.wav")
    n_samples, digest = audio_pcm_info(voice)
    check(digest == info["audio_sha256"], "母带已变化，请重新分段")
    audio_sec = n_samples / HZ
    lead_sec = float(info.get("lead", 0.0))
    tail_sec = float(info.get("tail", 0.0))
    lead = round(lead_sec * HZ)
    tail = round(tail_sec * HZ)
    check(min(lead, tail) >= 0, "首尾静音不能为负")
    shots = info["shots"]
    lines = read_lines(folder)
    check(lines and lines == [s["line"] for s in shots], "计划与分段稿 lines.txt 不一致")
    check(abs(round(shots[-1]["until"] * HZ) - n_samples) <= 2, "最后一段须覆盖母带全长")

    use_lsq = False
    if solver == "lsq":
        check(_has_module("scipy") and _has_module("av") and _has_module("soundfile"), "lsq 求解器需要 numpy/scipy/av/soundfile")
        use_lsq = True
    elif solver == "auto":
        want_lsq = info.get("solver") == "lsq_linear" or any(s.get("anchors_sec") for s in shots)
        use_lsq = bool(want_lsq and _has_module("scipy") and _has_module("av") and _has_module("soundfile"))

    originals = [local(folder, s["clip"]) for s in shots]
    check(len(set(originals)) == len(shots), "原片重复，请检查段号")
    candidates = {p: tiny(p) for p in originals} if hd else {}

    min_speed = float(info.get("min_speed", 0.90))
    max_speed = float(info.get("max_speed", 1.12))
    check(0.5 <= min_speed <= 1.0 <= max_speed <= 1.5, f"速度范围配置异常：[{min_speed}, {max_speed}]")

    files, trims, pts, cuts, curve = [], [], [], [], []
    total = lead + n_samples + tail
    start_sec = -lead_sec

    for i, s in enumerate(shots):
        low = local(folder, s["clip"])
        rate, count = frames_meta(low, (1280, 720))
        check(count >= 4, f"{low.name} 原片过短")
        src = low
        if hd:
            src = local(folder, s["hd"])
            check(frames_meta(src, (1920, 1080)) == (rate, count), f"{src.name} 高清与预览帧率或帧数不符")
            match_hd(low, src, count, candidates)
        check(src not in files, "重复使用同一段，请按台词重新核对")
        files.append(src)

        left = int(s.get("first", 0))
        right = count if s.get("stop") is None else int(s["stop"])
        check(0 <= left < right <= count, f"第 {i + 1} 段裁帧范围错误: [{left}, {right}) / {count}")
        s["_range"] = (left, right)

        end_sec = audio_sec + tail_sec if i == len(shots) - 1 else float(s["until"])
        check(end_sec > start_sec, "请核对母带切点")
        if i > 0:
            cuts.append(lead + round(start_sec * HZ))

        if use_lsq:
            anchors_sec = list(s.get("anchors_sec") or [])
            if not anchors_sec and s.get("anchors"):
                anchors_sec = [[fr / float(rate), sec] for fr, sec in s["anchors"]]
            pts_sec, diag = solve_lsq_segment(
                left, right, rate, start_sec, end_sec, anchors_sec, min_speed=min_speed, max_speed=max_speed
            )
            seg_pts = [round(float(t) * HZ + lead) for t in pts_sec]
            pts.extend(seg_pts)
            curve.append(
                {
                    "shot_index": i + 1,
                    "clip": s["clip"],
                    "first": left,
                    "last_inclusive": right - 1,
                    **diag,
                }
            )
        else:
            t_start = lead + round(start_sec * HZ) if i > 0 else 0
            t_end = total if i == len(shots) - 1 else lead + round(end_sec * HZ)
            knots = [(left, t_start)]
            raw_anchors = s.get("anchors") or []
            if not raw_anchors and s.get("anchors_sec"):
                raw_anchors = [[round(float(item[0]) * float(rate)), float(item[1])] for item in s["anchors_sec"]]
            for item in raw_anchors:
                frame_idx, second = item[0], item[1]
                check(type(frame_idx) is int and 0 <= second <= audio_sec, "锚点用原片帧号和母带秒数")
                knots.append((frame_idx, lead + round(second * HZ)))
            knots.append((right, t_end))
            for (a, t), (b, u) in zip(knots, knots[1:]):
                check(b > a and u > t, f"第 {i + 1} 段锚点须在裁切内且依次递增")
                spd = (b - a) * HZ / float(rate) / (u - t)
                check(
                    min_speed - 1e-5 <= spd <= max_speed + 1e-5,
                    f"第 {i + 1} 段帧 {a}–{b} 需要 {spd:.3f} 倍，请复核裁切、停顿或重拍",
                )
                offset = len(pts)
                trims.append((offset, offset + b - a, t, u))
                pts.extend(t + round(k * (u - t) / (b - a)) for k in range(b - a))

        start_sec = end_sec

    # Guarantee strict monotonicity in integer PTS
    for k in range(1, len(pts)):
        if pts[k] <= pts[k - 1]:
            pts[k] = pts[k - 1] + 1
    check(pts and pts[-1] < total, "末帧 PTS 超出总时长")
    return use_lsq, files, trims, pts, cuts, total, lead, tail, curve


def inspect_output(path, pts, total, speed):
    tracks = probe(path, "-show_streams")["streams"]
    check([t["codec_type"] for t in tracks] == ["video", "audio"], "需要一条视频和一条音频")
    v, a = tracks
    check(a["codec_name"] == "aac" and int(a["sample_rate"]) == HZ, "音轨格式异常")
    check(all(abs(float(t["start_time"])) < 0.002 for t in tracks), "音视频起点异常")
    check(abs(float(a["duration"]) - total / HZ / speed) <= 0.025, "音频时长异常")
    check(abs(float(v["duration"]) - total / HZ / speed) < 0.001, "视频时长异常")
    packets = probe(
        path,
        "-select_streams",
        "v",
        "-show_packets",
        "-show_entries",
        "packet=pts,dts,duration",
    )["packets"]
    check(len(packets) == len(pts) and Fraction(v["time_base"]) == Fraction(1, HZ), "帧数或时基不符")
    for i, (pkt, t, u) in enumerate(zip(packets, pts, pts[1:] + [total])):
        check(
            abs(pkt["pts"] - t / speed) <= 1
            and pkt["pts"] == pkt["dts"]
            and abs(pkt["duration"] - (u - t) / speed) <= 2,
            f"第 {i} 帧时间戳或时长错误 {pkt}",
        )
    ff(*inp(path), "-map", "0:v", "-map", "0:a", "-f", "null", "-")
    return dict(
        width=int(v["width"]),
        height=int(v["height"]),
        frames=len(pts),
        video=round(float(v["duration"]), 6),
        audio=round(float(a["duration"]), 6),
        hash=ff(*inp(path), "-map", "0:v", "-c", "copy", "-f", "hash", "-").decode().strip(),
    )


def generate_qa_artifacts(video_path, voice_path, work_dir, pts, cuts_samples, lead_samples):
    """Optional audio lag correlation & visual QA contact sheets when numpy/scipy/cv2 are present."""
    qa = {}
    if _has_module("numpy") and _has_module("scipy"):
        import numpy as np
        from scipy.signal import correlate

        raw = audio_float32(voice_path, HZ).astype(float)
        rendered = audio_float32(video_path, HZ).astype(float)
        win = min(len(raw), 5 * HZ)
        if win >= HZ and lead_samples + win + 2400 <= len(rendered):
            x = raw[:win]
            z = rendered[max(0, lead_samples - 2400) : lead_samples + win + 2400]
            offset = min(lead_samples, 2400)
            corr = correlate(z, x, "valid")
            lag = int(np.argmax(corr) - offset)
            seg_aligned = z[offset + lag : offset + lag + len(x)]
            r_coef = float(np.corrcoef(x, seg_aligned)[0, 1]) if len(seg_aligned) == len(x) else 0.0
            qa["audio_lag_samples"] = lag
            qa["audio_correlation"] = round(r_coef, 6)

    if _has_module("cv2") and _has_module("numpy"):
        import cv2
        import numpy as np

        cap = cv2.VideoCapture(str(video_path))
        total_frames = len(pts)
        cut_indices = [
            min(range(total_frames), key=lambda idx: abs(pts[idx] - c))
            for c in cuts_samples
        ] if cuts_samples else []
        sample_indices = set(
            int(round(k * (total_frames - 1) / 11.0)) for k in range(12)
        ) if total_frames >= 12 else set(range(total_frames))

        panel = []
        near_cuts = {}
        end_frames = {}
        for i in range(total_frames):
            ok, img = cap.read()
            if not ok:
                break
            small = cv2.resize(img, (320, 180), interpolation=cv2.INTER_AREA)
            if i in sample_indices and len(panel) < 12:
                panel.append(small)
            if any(abs(i - j) <= 6 for j in cut_indices):
                near_cuts[i] = cv2.resize(img, (240, 135), interpolation=cv2.INTER_AREA)
            if i >= max(0, total_frames - 12):
                end_frames[i] = small
        cap.release()

        if len(panel) >= 4:
            cols = 3
            while len(panel) % cols != 0:
                panel.append(np.zeros_like(panel[0]))
            rows = [np.hstack(panel[k : k + cols]) for k in range(0, len(panel), cols)]
            cv2.imwrite(str(work_dir / "qa_scene.jpg"), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 92])
            qa["scene_sheet"] = "qa_scene.jpg"

        if cut_indices:
            join_rows = []
            for j in cut_indices:
                row = [
                    near_cuts.get(max(0, min(total_frames - 1, j + off)))
                    for off in (-6, -3, -1, 0, 2, 5)
                ]
                if all(im is not None for im in row):
                    join_rows.append(np.hstack(row))
            if join_rows:
                cv2.imwrite(
                    str(work_dir / "qa_joins.jpg"),
                    np.vstack(join_rows),
                    [cv2.IMWRITE_JPEG_QUALITY, 92],
                )
                qa["joins_sheet"] = "qa_joins.jpg"

        if len(end_frames) >= 4:
            keys = sorted(end_frames.keys())[-6:]
            while len(keys) < 6:
                keys.append(keys[-1])
            grid = np.vstack(
                [
                    np.hstack([end_frames[k] for k in keys[:3]]),
                    np.hstack([end_frames[k] for k in keys[3:6]]),
                ]
            )
            cv2.imwrite(str(work_dir / "qa_end.jpg"), grid, [cv2.IMWRITE_JPEG_QUALITY, 92])
            qa["end_sheet"] = "qa_end.jpg"
    return qa


def _encode_pyav_normal(files, shots, pts, total, lead, voice_path, work_dir, hd):
    """Exact frame-preserving VFR encoding with PyAV (matches proven edit.py + compose.py)."""
    import av
    import numpy as np
    import soundfile as sf

    # Build exact padded master audio track without re-warping voice
    raw_pcm = ff(*inp(voice_path), "-map", "0:a:0", "-ar", HZ, "-f", "wav", "-")
    raw, sr = sf.read(io.BytesIO(raw_pcm), dtype="int16", always_2d=True)
    check(sr == HZ, "音频采样率转换异常")
    track = np.zeros((total, raw.shape[1]), dtype=np.int16)
    copy_len = min(len(raw), total - lead)
    track[lead : lead + copy_len] = raw[:copy_len]
    speech_wav = work_dir / "_speech.wav"
    sf.write(str(speech_wav), track, sr, subtype="PCM_16")

    width, height = (1920, 1080) if hd else (1280, 720)
    tb = Fraction(1, HZ)
    mov_path = work_dir / "_native.mov"
    dest = av.open(str(mov_path), "w", options={"video_track_timescale": str(HZ)})
    stream = dest.add_stream("libx264", rate=24)
    stream.width = width
    stream.height = height
    stream.pix_fmt = "yuv420p"
    stream.time_base = tb
    stream.codec_context.time_base = tb
    stream.options = {
        "crf": "15",
        "preset": "fast",
        "bf": "0",
        "x264-params": "colorprim=bt709:transfer=bt709:colormatrix=smpte170m",
    }
    lengths = {s: e - s for s, e in zip(pts, pts[1:] + [total])}

    def emit(pkt):
        pkt.duration = lengths[pkt.pts]
        dest.mux(pkt)

    idx = 0
    for src, s in zip(files, shots):
        left, right = s["_range"]
        with av.open(str(src)) as container:
            for k, frame in enumerate(container.decode(video=0)):
                if k < left:
                    continue
                if k >= right:
                    break
                if frame.width != width or frame.height != height or frame.format.name != "yuv420p":
                    frame = frame.reformat(width=width, height=height, format="yuv420p", interpolation="LANCZOS")
                frame.pts = pts[idx]
                frame.time_base = tb
                frame.pict_type = 0
                for packet in stream.encode(frame):
                    emit(packet)
                idx += 1
    check(idx == len(pts), f"实际编码帧数({idx})与时间表({len(pts)})不一致")
    for packet in stream.encode(None):
        emit(packet)
    dest.close()

    normal = work_dir / "normal.mp4"
    ff(
        *inp(mov_path),
        *inp(speech_wav),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "256k",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-movflags",
        "+faststart",
        "-video_track_timescale",
        HZ,
        normal,
    )
    mov_path.unlink(missing_ok=True)
    speech_wav.unlink(missing_ok=True)
    return normal


def _encode_ffmpeg_normal(files, shots, trims, pts, total, lead, voice_path, work_dir):
    expr = "0"
    for l, r, t, u in reversed(trims):
        expr = f"if(lt(N,{r}),{t}+floor((N-{l})*{u - t}/{r - l}+0.5),{expr})"
    filters = []
    inputs = []
    for i, (src, s) in enumerate(zip(files, shots)):
        inputs.extend(inp(src))
        left, right = s["_range"]
        filters.append(f"[{i}:v:0]trim=start_frame={left}:end_frame={right},setpts=PTS-STARTPTS,setsar=1[v{i}]")
    labels = "".join(f"[v{i}]" for i in range(len(files)))
    filters.append(f"{labels}concat=n={len(files)}:v=1:a=0,settb=1/{HZ},setpts='{expr}'[out]")
    filters.append(
        f"[{len(files)}:a:0]aresample={HZ},asetpts=N/SR/TB,adelay={lead}S:all=1,apad,atrim=end_sample={total}[sound]"
    )
    normal = work_dir / "normal.mp4"
    last = f"setts=duration='if(eq(N,{len(pts) - 1}),{total - pts[-1]},DURATION)'"
    ff(
        *inputs,
        *inp(voice_path),
        "-filter_complex",
        ";".join(filters),
        "-map",
        "[out]",
        "-map",
        "[sound]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        16,
        "-preset",
        "fast",
        "-bf",
        0,
        "-fps_mode",
        "passthrough",
        "-enc_time_base:v",
        "1:48000",
        "-bsf:v",
        last,
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-movflags",
        "+faststart",
        "-video_track_timescale",
        HZ,
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        normal,
    )
    return normal


def _collect_residual_warnings(curve, use_lsq):
    warnings = []
    if not use_lsq:
        return [{"status": "unverified", "reason": "linear 求解模式不计算自动同期声拟合残差，请人工核验口型"}]
    for c in curve:
        st = c.get("residual_status")
        if st == "unverified":
            warnings.append(
                {
                    "shot_index": c["shot_index"],
                    "clip": c["clip"],
                    "status": "unverified",
                    "valid_anchors": 0,
                    "reason": "有效锚点为 0，音频拟合未评估，须人工复看口型",
                }
            )
        elif st == "warn":
            warnings.append(
                {
                    "shot_index": c["shot_index"],
                    "clip": c["clip"],
                    "status": "warn",
                    "max_abs_ms": c["max_abs_ms"],
                    "worst_master_sec": c["worst_master_sec"],
                    "valid_anchors": c["valid_anchors"],
                    "reason": f"同期声-母带拟合最大残差 {c['max_abs_ms']:.1f} ms 超过 {RESIDUAL_WARN_MS:.0f} ms 阈值",
                }
            )
    return warnings


def _hd_overridden_indices(info):
    raw = info.get("hd_override_shots")
    if isinstance(raw, dict):
        return {int(k) for k, v in raw.items() if str(v).strip()}
    if isinstance(raw, list):
        return {int(x) for x in raw}
    return set()


def render(folder, hd, dest, preview=None, speed=None, solver="auto", allow_high_residual=False):
    folder = Path(folder).resolve()
    dest = Path(dest).resolve()
    info = json.loads(local(folder, "plan.json").read_text(encoding="utf-8"))
    check(not dest.exists(), f"{dest} 已存在，请指定新的输出目录")
    out_speed = float(speed if speed is not None else info.get("speed", 1.2))
    check(0.5 <= out_speed <= 2.0, "输出倍速须在 0.5–2.0 之间")

    use_lsq, files, trims, pts, cuts, total, lead, tail, curve = build_timeline(folder, info, hd, solver=solver)
    residual_warnings = _collect_residual_warnings(curve, use_lsq)

    if hd and use_lsq and not allow_high_residual:
        overridden = _hd_overridden_indices(info)
        unacked = [w for w in residual_warnings if w.get("shot_index") not in overridden]
        if unacked:
            desc = "；".join(
                f"段 {w['shot_index']:02}({w['clip']}: {w['reason']})" for w in unacked
            )
            raise ValueError(
                f"高清成片二次兜底已拦下未确认的高残差/未评估段落：{desc}。"
                "请先复看 720p 预览并按需调锚点或补拍；若已人工看样确认放行，请在 plan.json 写入 "
                'hd_override_shots（如 {"7": "已人工核验口型可接受"}）或传 --allow-high-residual。'
            )

    timing = dict(
        hz=HZ,
        solver="lsq_linear" if use_lsq else "linear",
        pts=pts,
        end=total,
        lead=lead,
        tail=tail,
        cuts=cuts,
        voice=info["audio_sha256"],
        sources=[
            [hashlib.sha256(local(folder, s["clip"]).read_bytes()).hexdigest(), *s["_range"]]
            for s in info["shots"]
        ],
    )
    if hd:
        previous = Path(preview).resolve() if preview else (folder / "preview")
        check(previous.is_dir(), "请先做 720p 预览或用 --preview 指定预览目录")
        saved = json.loads(local(previous, "timing.json").read_text(encoding="utf-8"))
        # Verify exact timing parity with 720p preview
        for key in ("hz", "pts", "end", "lead", "cuts", "voice", "sources"):
            check(timing.get(key) == saved.get(key), f"原片、裁帧、时间映射或母带已变化（字段 {key}），请重新预览")
        pts = saved["pts"]

    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        voice_path = folder / "voice.wav"
        if use_lsq:
            normal = _encode_pyav_normal(files, info["shots"], pts, total, lead, voice_path, work, hd)
        else:
            normal = _encode_ffmpeg_normal(files, info["shots"], trims, pts, total, lead, voice_path, work)

        one = inspect_output(normal, pts, total, 1.0)
        report = {
            "solver": timing["solver"],
            "hd": bool(hd),
            "speed": out_speed,
            "normal": one,
            "cuts_normal": [round(t / HZ, 3) for t in cuts],
            "residual_warnings": residual_warnings,
        }
        if curve:
            report["curve_summary"] = [
                {
                    "shot_index": c["shot_index"],
                    "clip": c["clip"],
                    "frames": [c["first"], c["last_inclusive"]],
                    "speed_range": c["speed_range"],
                    "valid_anchors": c["valid_anchors"],
                    "max_abs_ms": c["max_abs_ms"],
                    "worst_master_sec": c["worst_master_sec"],
                    "residual_status": c["residual_status"],
                    "speech_offset_ms": c["speech_offset_ms"],
                }
                for c in curve
            ]

        if abs(out_speed - 1.0) > 1e-6:
            fast = work / "fast.mp4"
            ff(
                *inp(normal),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-c:v",
                "copy",
                "-bsf:v",
                f"setts=pts=round(PTS/{out_speed}):dts=round(DTS/{out_speed}):duration=round(DURATION/{out_speed})",
                "-af",
                f"atempo={out_speed},apad,atrim=end_sample={round(total / out_speed)}",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-movflags",
                "+faststart",
                "-video_track_timescale",
                HZ,
                "-c:a",
                "aac",
                "-b:a",
                "256k",
                fast,
            )
            two = inspect_output(fast, pts, total, out_speed)
            check(one["hash"] == two["hash"], "加速版视频码流变化")
            report["fast"] = two
            report["cuts_fast"] = [round(t / HZ / out_speed, 3) for t in cuts]

        report["qa"] = generate_qa_artifacts(normal, voice_path, work, pts, cuts, lead)
        write_json(work / "check.json", report)
        write_json(work / "timing.json", timing)
        check(not dest.exists(), "输出目录已存在")
        work.rename(dest)

    print(f"[OK] 输出完成: {dest}")
    if residual_warnings and use_lsq:
        print("[WARN] 以下段落存在高同期声拟合残差或未评估（请戴耳机重点复看对应时间段）：")
        for w in residual_warnings:
            print(f"  - 段 {w.get('shot_index', '?')}: {w.get('reason')}")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("提示：技术检查通过不替代人工观影，请戴耳机复看接缝、手势与口型。")


def demo(folder):
    folder = Path(folder).resolve()
    folder.mkdir(parents=True)
    (folder / "lines.txt").write_text("纸船漂过了小桥。\n再往前，就是灯塔。\n", encoding="utf-8")
    ff("-f", "lavfi", "-i", "testsrc2=size=1280x720", "-frames:v", 1, folder / "photo.png")
    ff(
        "-f",
        "lavfi",
        "-i",
        "sine=f=440:r=48000:d=4",
        "-af",
        "volume=0:enable='between(t,1.8,2.2)'",
        folder / "voice.wav",
    )
    plan(folder, [2.0], force=True)
    for i, color in ((2, "blue"), (1, "orange")):
        ff(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1280x720:rate=24:duration=2.5",
            "-vf",
            f"drawbox=w=220:h=220:color={color}:t=fill",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            folder / f"{i:02}.mp4",
        )
        ff(
            *inp(folder / f"{i:02}.mp4"),
            "-vf",
            "scale=1920:1080",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            folder / f"{i:02}-hd.mp4",
        )
    data = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    data.update(lead=0.25, tail=0.25, solver="linear")
    for s in data["shots"]:
        s.update(first=3, stop=57)
    data["shots"][0]["anchors"] = [[30, 0.90]]
    write_json(folder / "plan.json", data, overwrite=True)
    render(folder, False, folder / "preview", solver="linear")
    render(folder, True, folder / "final", solver="linear")
    check(
        (folder / "preview" / "timing.json").read_bytes()
        == (folder / "final" / "timing.json").read_bytes(),
        "两版时间映射不同",
    )
    print("离线练习通过。仅为测试图和提示音，高清素材由本机模拟。")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="检查全流程环境（FFmpeg、Ego、Python 对齐库与可选配音）")
    p_doc.add_argument("--strict", action="store_true", help="要求完整自动生产环境全部就绪")

    p_photo = sub.add_parser("check-photo", help="检查人物底图尺寸与画幅，并可导出干净 PNG 副本")
    p_photo.add_argument("photo", type=Path)
    p_photo.add_argument("--out", type=Path, help="输出去元数据后的 photo.png 路径")

    p_demo = sub.add_parser("demo", help="在新目录做免费离线本地练习")
    p_demo.add_argument("folder", type=Path)

    p_plan = sub.add_parser("plan", help="分析母带停顿并生成分段计划与 Flow 提示词草稿")
    p_plan.add_argument("folder", type=Path)
    p_plan.add_argument("--cuts", type=float, nargs="*", default=[])
    p_plan.add_argument("--whisper", action="store_true", help="用 faster-whisper 自动按台词定位段间切点")
    p_plan.add_argument("--model", default="small", help="Whisper 模型（默认 small）")
    p_plan.add_argument("--lead", type=float, default=0.0)
    p_plan.add_argument("--tail", type=float, default=0.0)
    p_plan.add_argument("--force", action="store_true")

    p_prompt = sub.add_parser("prompt", help="按当前 plan.json 生成可提交给 Flow 的完整或分批拍摄指令")
    p_prompt.add_argument("folder", type=Path)
    p_prompt.add_argument("--out", type=Path)
    p_prompt.add_argument("--batch-size", type=int, default=MAX_BATCH_SHOTS, help="每批对话最多段数（默认 5）")
    p_prompt.add_argument("--shots", type=int, nargs="+", help="仅生成指定段号的补拍指令（如 --shots 3 5 7）")

    p_id = sub.add_parser("identify", help="用 faster-whisper 识别 Flow 原片台词并自动按段排序认领")
    p_id.add_argument("folder", type=Path)
    p_id.add_argument("raw_files", nargs="+", type=Path)
    p_id.add_argument("--model", default="small")
    p_id.add_argument("--apply", action="store_true", help="按认领结果复制到 01.mp4..（保留原下载文件）")
    p_id.add_argument("--force", action="store_true")

    p_align = sub.add_parser("align", help="自动提取原片与母带音画锚点，并求解平滑 VFR 时间映射")
    p_align.add_argument("folder", type=Path)
    p_align.add_argument("--model", default="small")
    p_align.add_argument("--min-speed", type=float, default=0.90)
    p_align.add_argument("--max-speed", type=float, default=1.12)
    p_align.add_argument("--dry-run", action="store_true")

    p_ren = sub.add_parser("render", help="按计划合成原速与保调加速成片，并输出校验与抽帧图")
    p_ren.add_argument("folder", type=Path)
    p_ren.add_argument("--hd", action="store_true", help="使用官方 1080p 高清原片沿用 720p 时间表替换")
    p_ren.add_argument("--preview", type=Path, help="高清替换所用的 720p 预览目录")
    p_ren.add_argument("--out", type=Path, required=True)
    p_ren.add_argument("--speed", type=float, default=None, help="加速版倍速（默认取 plan.json 中的 1.2）")
    p_ren.add_argument("--solver", choices=["auto", "lsq", "linear"], default="auto")
    p_ren.add_argument("--allow-high-residual", action="store_true", help="已人工看样确认放行高残差段落后，允许执行 --hd 渲染")

    args = p.parse_args()
    if args.cmd == "doctor":
        doctor(strict=args.strict)
    elif args.cmd == "check-photo":
        doctor(quiet=True)
        check_photo(args.photo, args.out)
    elif args.cmd == "demo":
        doctor(quiet=True)
        demo(args.folder)
    elif args.cmd == "plan":
        doctor(quiet=True)
        plan(args.folder, args.cuts, use_whisper=args.whisper, whisper_model=args.model,
             lead=args.lead, tail=args.tail, force=args.force)
    elif args.cmd == "prompt":
        write_prompt_cmd(args.folder, args.out, batch_size=args.batch_size, shots=args.shots)
    elif args.cmd == "identify":
        doctor(quiet=True)
        identify(args.folder, args.raw_files, model_name=args.model, apply_copy=args.apply, force=args.force)
    elif args.cmd == "align":
        doctor(quiet=True)
        align(args.folder, model_name=args.model, min_speed=args.min_speed,
              max_speed=args.max_speed, dry_run=args.dry_run)
    elif args.cmd == "render":
        doctor(quiet=True)
        render(
            args.folder, args.hd, args.out, preview=args.preview,
            speed=args.speed, solver=args.solver, allow_high_residual=args.allow_high_residual,
        )


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        IndexError,
        ArithmeticError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ) as exc:
        sys.exit(f"已停止，请检查环境、素材和计划。{exc}")
