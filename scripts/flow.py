#!/usr/bin/env python3
"""Local, audio-first talking head assembly. All times in seconds unless noted."""
import argparse
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HZ = 48000


def check(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args):
    p = subprocess.run(list(map(str, args)), stdin=subprocess.DEVNULL, capture_output=True)
    if p.returncode:
        raise ValueError(p.stderr.decode(errors="replace")[-1200:] or f"{args[0]} 执行失败")
    return p.stdout


def ff(*args):
    return run("ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-n", *args)


def doctor():
    check(sys.version_info >= (3, 9), "请使用 Python 3.9 或更新版")
    for name in ("ffmpeg", "ffprobe"):
        check(shutil.which(name), f"缺少 {name}，请安装完整 FFmpeg 并加入 PATH")
        print(run(name, "-version").decode().splitlines()[0])
    for option, required in [("-encoders", ["libx264", "aac"]), ("-bsfs", ["setts"]),
                             ("-filters", ["atempo", "silencedetect", "setpts", "testsrc2"])]:
        found = run("ffmpeg", "-hide_banner", option).decode().split()
        for feature in required:
            check(feature in found, f"FFmpeg 缺少 {feature}，请更换完整构建")
    print("本地工具就绪。未检查网页、账号或积分。")


def inp(path):
    return ["-protocol_whitelist", "file,pipe", "-i", str(path.resolve())]


def probe(path, *extra):
    return json.loads(run("ffprobe", "-v", "error", *extra, "-of", "json", *inp(path)))


def write(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def local(folder, name):
    p = folder / name
    check(Path(name).name == name and p.is_file() and not p.is_symlink(),
          f"请把本地文件 {name} 放在计划同一目录，使用普通文件名")
    return p


def audio(path):
    # Decode once to count actual samples, including compressed input with encoder delay.
    data = ff(*inp(path), "-map", "0:a:0", "-ar", HZ, "-ac", 1, "-f", "s16le", "-")
    check(len(data) > 0, "母带为空")
    return len(data) // 2, hashlib.sha256(data).hexdigest()


def pauses(path):
    log = subprocess.run(["ffmpeg", "-nostdin", "-v", "info", *inp(path),
                          "-map", "0:a:0", "-af", "silencedetect=n=-36dB:d=0.18",
                          "-f", "null", "-"], capture_output=True, check=True).stderr.decode(errors="replace")
    times = [float(t) for t in re.findall(r"silence_(?:start|end): ([0-9.e+-]+)", log)]
    return [round((a+b)/2, 4) for a, b in zip(times[::2], times[1::2])]


def plan(folder, cuts):
    voice = local(folder, "voice.wav")
    photo = local(folder, "photo.png")
    ff(*inp(photo), "-map", "0:v:0", "-frames:v", 1, "-f", "null", "-")
    lines = [s.strip() for s in local(folder, "lines.txt").read_text(encoding="utf-8-sig").splitlines() if s.strip()]
    samples, digest = audio(voice)
    seconds = samples/HZ
    print("母带秒数", seconds, "候选停顿中点（秒）", pauses(voice))
    if not cuts and len(lines) > 1:
        print("尚未写计划。试听后用 --cuts 指定段间秒数，数量比段数少一。")
        return
    check(lines and len(cuts) == len(lines)-1, "每行一段，请用 --cuts 指定段间秒数，数量比段数少一")
    bounds = [0, *cuts, seconds]
    shots = []
    for i, (line, a, b) in enumerate(zip(lines, bounds, bounds[1:]), 1):
        check(b > a, "切点须递增且在母带内")
        shots.append(dict(line=line, until=b, clip=f"{i:02}.mp4", hd=f"{i:02}-hd.mp4",
                          first=0, stop=None, anchors=[]))
        print(f"{i:02}  {a:.3f}–{b:.3f}s  建议申请约 {math.ceil(b-a+0.5)} 秒，核对网页可选时长。{line}")
    write(folder/"plan.json", dict(audio_sha256=digest, lead=0, tail=0, shots=shots))


def frames(path, size):
    meta = probe(path, "-select_streams", "v:0", "-show_streams", "-show_frames",
                 "-show_entries", "stream=width,height,avg_frame_rate:frame=best_effort_timestamp_time")
    stream = meta["streams"][0]
    check((stream["width"], stream["height"]) == size, f"{path.name} 分辨率应为 {size}")
    fps = Fraction(stream["avg_frame_rate"])
    times = [float(f["best_effort_timestamp_time"]) for f in meta["frames"]]
    check(times and all(abs(t-i/float(fps)) < 0.001 for i, t in enumerate(times)),
          f"{path.name} 需要从零开始的恒帧率原片")
    return fps, len(times)


def tiny(p):
    return ff(*inp(p), "-map", "0:v:0", "-vf", "scale=32:18:flags=area,format=gray",
              "-fps_mode", "passthrough", "-f", "rawvideo", "-")


def match(low, high, count, candidates):
    # A coarse same-frame check. It does not identify a person or verify dialogue.
    a, b = candidates[low], tiny(high)
    stride = 32*18
    check(len(a) == len(b) == count*stride, "高清替换解码帧数不同")
    def distance(shift):
        x = a[stride:-stride]
        y = b[(1+shift)*stride:(count-1+shift)*stride]
        return sum(abs(m-n) for m, n in zip(x, y))/len(x)
    scores = [distance(k) for k in (-1, 0, 1)]
    for other, thumb in candidates.items():
        if other != low and len(thumb) == len(b):
            error = sum(abs(m-n) for m, n in zip(thumb[stride:-stride], b[stride:-stride])) / (len(b)-2*stride)
            check(error + 0.03 >= scores[1], f"{high.name} 更像 {other.name}，请核对段号")
    check(scores[1] <= 10 and scores[1] <= min(scores)+0.01,
          f"{high.name} 画面差异或错位，核对下载顺序和首尾帧 {scores}")
    print(high.name, "相邻帧差", [round(s, 3) for s in scores])


def timeline(folder, info, hd):
    voice = local(folder, "voice.wav")
    n, digest = audio(voice)
    check(digest == info["audio_sha256"], "母带已变化，请重新分段")
    lead, tail = [round(info[k]*HZ) for k in ("lead", "tail")]
    check(min(lead, tail) >= 0, "首尾静音不能为负")
    shots = info["shots"]
    lines = [s.strip() for s in local(folder, "lines.txt").read_text(encoding="utf-8-sig").splitlines() if s.strip()]
    check(lines and lines == [s["line"] for s in shots], "计划与分段稿不一致")
    check(round(shots[-1]["until"]*HZ) == n, "最后一段须覆盖母带全长")
    files, trims, pts, cuts = [], [], [], []
    start = 0
    originals = [local(folder, s["clip"]) for s in shots]
    check(len(set(originals)) == len(shots), "原片重复，请检查段号")
    candidates = {p: tiny(p) for p in originals} if hd else {}
    for i, s in enumerate(shots):
        low = local(folder, s["clip"])
        rate, count = frames(low, (1280, 720))
        check(count >= 4, "原片过短")
        src = low
        if hd:
            src = local(folder, s["hd"])
            check(frames(src, (1920, 1080)) == (rate, count), "高清与预览帧率或帧数不符")
            match(low, src, count, candidates)
        check(src not in files, "重复使用同一段，请按台词重新核对")
        files.append(src)
        left = s["first"]
        right = count if s["stop"] is None else s["stop"]
        check(type(left) is type(right) is int and 0 <= left < right <= count, "裁帧范围错误")
        end = lead+round(s["until"]*HZ)
        check(start < end <= lead+n, "请核对母带切点")
        if i == len(shots)-1:
            end += tail
        else:
            cuts.append(end)
        knots = [(left, start)]
        for frame, second in s["anchors"]:
            check(type(frame) is int and 0 <= second <= n/HZ, "锚点用原片帧号和母带秒数")
            knots.append((frame, lead+round(second*HZ)))
        knots.append((right, end))
        for (a, t), (b, u) in zip(knots, knots[1:]):
            check(b > a and u > t, f"第 {i+1} 段锚点须在裁切内且依次递增")
            speed = (b-a)*HZ/float(rate)/(u-t)
            check(.90-1e-5 <= speed <= 1.12+1e-5,
                  f"第 {i+1} 段帧 {a}–{b} 需要 {speed:.3f} 倍，请复核裁切、停顿或重拍")
            offset = len(pts)
            trims.append((offset, offset+b-a, t, u))
            pts.extend(t+round(k*(u-t)/(b-a)) for k in range(b-a))
        start = end
        s["_range"] = (left, right)
    return files, trims, pts, cuts, start, lead


def inspect(path, pts, total, speed):
    tracks = probe(path, "-show_streams")["streams"]
    check([t["codec_type"] for t in tracks] == ["video", "audio"], "需要一条视频和一条音频")
    v, a = tracks
    check(a["codec_name"] == "aac" and int(a["sample_rate"]) == HZ, "音轨格式异常")
    check(all(abs(float(t["start_time"])) < .002 for t in tracks), "音视频起点异常")
    check(abs(float(a["duration"])-total/HZ/speed) <= .025, "音频时长异常")
    check(abs(float(v["duration"])-total/HZ/speed) < .0001, "视频时长异常")
    packets = probe(path, "-select_streams", "v", "-show_packets", "-show_entries",
                    "packet=pts,dts,duration")["packets"]
    check(len(packets) == len(pts) and Fraction(v["time_base"]) == Fraction(1, HZ), "帧数或时基不符")
    for i, (pkt, t, u) in enumerate(zip(packets, pts, pts[1:]+[total])):
        check(abs(pkt["pts"]-t/speed) <= 1 and pkt["pts"] == pkt["dts"]
              and abs(pkt["duration"]-(u-t)/speed) <= 2, f"第 {i} 帧时间戳或时长错误 {pkt}")
    ff(*inp(path), "-map", "0:v", "-map", "0:a", "-f", "null", "-")
    return dict(frames=len(pts), video=float(v["duration"]), audio=float(a["duration"]),
                hash=ff(*inp(path), "-map", "0:v", "-c", "copy", "-f", "hash", "-").decode().strip())


def render(folder, hd, dest, preview=None):
    info = json.loads(local(folder, "plan.json").read_text(encoding="utf-8"))
    check(not dest.exists(), f"{dest} 已存在，请指定新的输出目录")
    files, trims, pts, cuts, total, lead = timeline(folder, info, hd)
    timing = dict(hz=HZ, pts=pts, end=total, lead=lead, cuts=cuts,
                  voice=info["audio_sha256"], sources=[
                      [hashlib.sha256(local(folder, s["clip"]).read_bytes()).hexdigest(), *s["_range"]]
                      for s in info["shots"]])
    if hd:
        previous = preview or folder/"preview"
        check(previous.is_dir(), "请先做 720p 预览或用 --preview 指定预览目录")
        saved = json.loads(local(previous, "timing.json").read_text(encoding="utf-8"))
        check(timing == saved, "原片、裁帧、时间映射或母带已变化，请重新预览")
        pts = saved["pts"]
    expr = "0"
    for l, r, t, u in reversed(trims):
        expr = f"if(lt(N,{r}),{t}+floor((N-{l})*{u-t}/{r-l}+0.5),{expr})"
    filters = []
    inputs = []
    for i, (src, s) in enumerate(zip(files, info["shots"])):
        inputs.extend(inp(src))
        left, right = s["_range"]
        filters.append(f"[{i}:v:0]trim=start_frame={left}:end_frame={right},setpts=PTS-STARTPTS,setsar=1[v{i}]")
    labels = "".join(f"[v{i}]" for i in range(len(files)))
    filters.append(f"{labels}concat=n={len(files)}:v=1:a=0,settb=1/{HZ},setpts='{expr}'[out]")
    filters.append(f"[{len(files)}:a:0]aresample={HZ},asetpts=N/SR/TB,adelay={lead}S:all=1,"
                   f"apad,atrim=end_sample={total}[sound]")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        normal, fast = work/"normal.mp4", work/"fast.mp4"
        opts = ["-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart",
                "-video_track_timescale", HZ, "-c:a", "aac", "-b:a", "192k"]
        last = f"setts=duration='if(eq(N,{len(pts)-1}),{total-pts[-1]},DURATION)'"
        ff(*inputs, *inp(folder/"voice.wav"), "-filter_complex", ";".join(filters),
           "-map", "[out]", "-map", "[sound]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-crf", 16, "-preset", "fast", "-bf", 0, "-fps_mode", "passthrough",
           "-enc_time_base:v", "1:48000", "-bsf:v", last, *opts, normal)
        one = inspect(normal, pts, total, 1)
        ff(*inp(normal), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
           "-bsf:v", "setts=pts=round(PTS/1.2):dts=round(DTS/1.2):duration=round(DURATION/1.2)",
           "-af", f"atempo=1.2,apad,atrim=end_sample={round(total/1.2)}", *opts, fast)
        two = inspect(fast, pts, total, 1.2)
        check(one["hash"] == two["hash"], "加速版视频码流变化")
        report = dict(normal=one, fast=two, cuts_normal=[t/HZ for t in cuts],
                      cuts_fast=[t/HZ/1.2 for t in cuts])
        write(work/"check.json", report)
        write(work/"timing.json", timing)
        check(not dest.exists(), "输出目录已存在")
        work.rename(dest)
    print(dest, report, "仍需人工回看接缝、手势和口型。")


def demo(folder):
    folder.mkdir(parents=True)
    (folder/"lines.txt").write_text("纸船漂过了小桥。\n再往前，就是灯塔。\n", encoding="utf-8")
    ff("-f", "lavfi", "-i", "testsrc2=size=1280x720", "-frames:v", 1, folder/"photo.png")
    ff("-f", "lavfi", "-i", "sine=f=440:r=48000:d=4", "-af",
       "volume=0:enable='between(t,1.8,2.2)'", folder/"voice.wav")
    plan(folder, [2.0])
    for i, color in ((2, "blue"), (1, "orange")):
        ff("-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24:duration=2.5",
           "-vf", f"drawbox=w=220:h=220:color={color}:t=fill", "-pix_fmt", "yuv420p",
           "-c:v", "libx264", "-preset", "ultrafast", folder/f"{i:02}.mp4")
        ff(*inp(folder/f"{i:02}.mp4"), "-vf", "scale=1920:1080", "-c:v", "libx264",
           "-preset", "ultrafast", folder/f"{i:02}-hd.mp4")
    data = json.loads((folder/"plan.json").read_text(encoding="utf-8"))
    data.update(lead=.25, tail=.25)
    for s in data["shots"]:
        s.update(first=3, stop=57)
    data["shots"][0]["anchors"] = [[30, .90]]
    (folder/"plan.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    render(folder, False, folder/"preview")
    render(folder, True, folder/"final")
    check((folder/"preview/timing.json").read_bytes() == (folder/"final/timing.json").read_bytes(),
          "两版时间映射不同")
    print("练习通过。仅为色块、测试图和提示音，高清素材由本机模拟。")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="检查本地工具")
    for cmd, helptext in [("demo", "在新目录做离线练习"), ("plan", "按母带停顿和分段稿排镜"),
                          ("render", "按确认后的计划合成并验片")]:
        q = sub.add_parser(cmd, help=helptext)
        q.add_argument("folder", type=Path)
        if cmd == "plan":
            q.add_argument("--cuts", type=float, nargs="*", default=[])
        if cmd == "render":
            q.add_argument("--hd", action="store_true")
            q.add_argument("--preview", type=Path, help="高清替换所用的原速预览目录")
            q.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    doctor()
    if args.cmd == "demo":
        demo(args.folder.resolve())
    elif args.cmd == "plan":
        plan(args.folder.resolve(), args.cuts)
    elif args.cmd == "render":
        render(args.folder.resolve(), args.hd, args.out.resolve(), args.preview)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, IndexError, ArithmeticError,
            subprocess.CalledProcessError) as exc:
        sys.exit(f"已停止，请检查环境、素材和计划。{exc}")
