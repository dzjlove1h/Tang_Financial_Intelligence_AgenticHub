"""026 quality observations on deterministic fixtures, independent of functional pass counts."""

import json
import re
import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont

from app.evidence_ocr import recognize_png
from app.video_audio import _recognize
from app.video_frames import scan_window, windows
from app.video_probe import probe
from app.video_timeline import align
from tests.check_video_c5 import event
from tests.video_samples import render


def _table():
    if recognize_png is None:
        return {"state": "local_ocr_removed"}
    # One observation includes the instrument, year, explicit sign, decimal value and unit.
    # Define the answer before rendering. Missing lines keep their slot in the denominator.
    labels = [
        f"FUND{i // 5 + 1:02d}  {2022 + i % 5}  {'+' if i % 2 else '-'}{(i * 7) % 97 + 1}.{i * 31 % 100:02d}%"
        for i in range(100)
    ]
    font = ImageFont.load_default(size=34)
    image = Image.new("RGB", (610, 60 * len(labels) + 12), "white")
    draw = ImageDraw.Draw(image)
    for i, label in enumerate(labels):
        draw.text((12, i * 60 + 5), label, font=font, fill="black")
    buffer = BytesIO()
    image.save(buffer, "PNG")
    actual = [[] for _ in labels]
    for word in recognize_png(buffer.getvalue(), *image.size):
        box = word["bbox"]
        row = int((box[1] + box[3]) * image.height / 120)
        if 0 <= row < len(actual):
            actual[row].append((box[0], word["text"]))
    lines = ["".join(text for _, text in sorted(words)).replace(" ", "") for words in actual]
    exact = sum(label.replace(" ", "") == line for label, line in zip(labels, lines, strict=True))
    rate = sum(line.endswith(label.split()[-1]) for label, line in zip(labels, lines, strict=True))
    return {
        "n": len(labels),
        "exact_row": exact,
        "signed_percent": rate,
        "missing": lines.count(""),
    }


def _alignment():
    merged = conflicts = 0
    for i in range(100):
        text = f"甲公司{2022 + i % 5}年收入+{i + 1}.25万元"
        alt = text.replace("+", "-") if i % 2 else text.replace("万元", "美元")
        same = align([event(text), event(text + "。", "subtitle", 250, 3100)], 4000)
        different = align([event(text), event(alt, "screen_text", 250, 3100)], 4000)
        merged += len(same) == 1 and len(same[0]["sources"]) == 2
        conflicts += len(different) == 2 and all(g["possible_conflicts"] for g in different)
    return {"pairs": 100, "merged": merged, "conflicts": conflicts}


def _asr():
    ref = "今天我们来测试语音识别公司公布了新的季度报告"
    audio = subprocess.run(
        ["espeak-ng", "-v", "cmn", "-s", "130", "--stdout", ref],
        check=True,
        capture_output=True,
        timeout=10,
    )
    reference = "该文章将使用AI摘要来解读"  # scripts/build_listen_prompts.py
    prompts = sorted((Path(__file__).parents[1] / "app" / "listen_prompts").glob("*.flac"))
    if len(prompts) != 4:
        raise ValueError("Expected four prebuilt local voice fixtures")
    return {
        "espeak": _distance(audio.stdout, ref),
        "prompts": {p.stem: _distance(p.read_bytes(), reference) for p in prompts},
    }


def _distance(audio: bytes, ref: str) -> dict:
    pcm = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            "pipe:0",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        input=audio,
        check=True,
        capture_output=True,
        timeout=10,
    )
    hyp = re.sub(r"[^\w]", "", _recognize(pcm.stdout).strip())
    ref, hyp = ref.casefold(), hyp.casefold()
    dist = list(range(len(ref) + 1))
    for i, c in enumerate(hyp, 1):
        row = [i]
        for j, b in enumerate(ref, 1):
            row.append(min(row[-1] + 1, dist[j] + 1, dist[j - 1] + (c != b)))
        dist = row
    return {"chars": len(ref), "edits": dist[-1], "cer": round(dist[-1] / len(ref), 4)}


def _cuts():
    with TemporaryDirectory() as folder:
        # Four scene changes per full window. Count a hit only within 500 ms of the target.
        path = render(
            Path(folder) / "cuts.mp4",
            duration=90,
            visual="color=black:s=320x180:r=10,drawbox=c=white:t=fill:enable='between(mod(t,30),4,8)+between(mod(t,30),12,16)'",
        )
        info = probe(path, "video/mp4")
        shots = [
            p["at_ms"]
            for a, b in windows(90000)
            for p in scan_window(path, "video/mp4", info, a, b)["frames"]
            if "scene" in p["reasons"]
        ]
        expected = [base + t for base in (0, 30000, 60000) for t in (4000, 8100, 12000, 16100)]
        errors = [min((abs(pts - t) for pts in shots), default=90000) for t in expected]
        return {
            "changes": len(expected),
            "hits": sum(e <= 500 for e in errors),
            "max_error_ms": max(errors),
        }


if __name__ == "__main__":
    scores = dict(ocr=_table(), alignment=_alignment(), scenes=_cuts(), asr=_asr())
    print("QUALITY", json.dumps(scores))
    if scores["ocr"].get("state") == "local_ocr_removed":
        print("SKIP: local table OCR removed. No recognition score.")
    elif scores["ocr"]["exact_row"] / scores["ocr"]["n"] < 0.95:
        print("HOLD: exact synthetic financial row accuracy is below 95%.")
    if scores["asr"]["espeak"]["cer"] > 1:
        print("HOLD: speech edits exceed the length of the reference.")
