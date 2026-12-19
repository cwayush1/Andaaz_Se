"""Adapters keep the supplied Colab code independent of the web app's dependencies."""

import json
import os
import subprocess
import sys
from pathlib import Path

import av
import numpy as np

from .config import ROOT
from .models import ClipError
from .recipe import ACTION, VAGUE, draft, parse_notes


def transcribe(clip, model_name, language):
    from faster_whisper import WhisperModel

    try:
        model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=4)
    except Exception as exc:
        raise ClipError(
            "The speech model isn't available. Check the first-run download or add timestamped notes."
        ) from exc
    chunks, _ = model.transcribe(
        str(clip),
        language=None if language == "auto" else language,
        task="translate",
        vad_filter=True,
        word_timestamps=True,
        condition_on_previous_text=False,
        beam_size=4,
    )
    segments = []
    for chunk in chunks:
        words = chunk.words or []
        if not words:
            if chunk.text.strip():
                segments.append(
                    {"start_s": chunk.start, "end_s": chunk.end, "text": chunk.text.strip()}
                )
            continue
        group = []
        for i, word in enumerate(words):
            group.append(word)
            if (
                word.word.endswith((".", "?", "!", "।"))
                or (
                    word.word.endswith((",", ";"))
                    and i + 1 < len(words)
                    and ACTION.match(words[i + 1].word.strip())
                )
                or word.end - group[0].start >= 9
                or i == len(words) - 1
            ):
                text = "".join(x.word for x in group).strip().rstrip(",;")
                if text:
                    segments.append({"start_s": group[0].start, "end_s": word.end, "text": text})
                group = []
    return segments


def motion_peaks(clip: Path):
    """Suggest a replay point near vague speech, discounting full-frame camera movement."""
    peaks = []
    prev = None
    next_sample = 0
    with av.open(str(clip)) as reader:
        for frame in reader.decode(video=0):
            if frame.time is None or frame.time < next_sample:
                continue
            next_sample = frame.time + 0.18
            small = (
                frame.reformat(width=80, height=60, format="gray").to_ndarray().astype(np.int16)
            )
            if prev is not None:
                delta = np.abs(small - prev)
                contrast = float(delta[8:54, 10:70].mean() - np.median(delta))
                peaks.append((contrast, round(frame.time, 2)))
            prev = small
    return peaks


def local(folder, options, duration, settings, progress):
    clip = folder / "clip.mp4"
    if options["notes"]:
        segments = parse_notes(options["notes"], duration)
    else:
        progress("Listening to the cook")
        segments = transcribe(clip, settings.whisper, options["language"])
    progress("Checking gestures near the narration")
    recipe = draft(
        options["title"],
        segments,
        duration,
        method="notes" if options["notes"] else "cpu",
    )
    vague = [s for s in recipe["steps"] if VAGUE.search(recipe["sources"][s["source"]]["quote"])]
    if vague:
        peaks = motion_peaks(clip)
        for step in vague:
            source = recipe["sources"][step["source"]]
            nearby = [
                (v, t)
                for v, t in peaks
                if source["start"] - 0.7 <= t <= source["end"] + 2 and t < duration
            ]
            if nearby and max(nearby)[0] > 4:
                step["moment"] = source["suggested"] = max(nearby)[1]
                source["motion"] = True
    return recipe


def adapt_gpu(run, recipe, duration, title):
    evidence = json.loads((run / "evidence.json").read_text(encoding="utf8"))
    actions = []
    for step in recipe["steps"]:
        flags = step["flags"].copy()
        cues = step["candidate_frames"]
        actions.append(
            {
                "ids": step["speech_ids"],
                "instruction": step["instruction"],
                "flags": flags,
                "cue": "",
                "moment": cues[0]["timestamp_s"] if cues else step["start_s"],
            }
        )
    items = [
        {"name": x["name"][:120], "amount": (x["quantity"] or "")[:80]}
        for x in recipe["ingredients"][:80]
    ]
    result = draft(
        title or recipe["title"],
        evidence["segments"],
        duration,
        evidence["frames"],
        actions,
        items,
        "gpu",
    )
    checks = run / "checks.json"
    if checks.exists():
        result["checks"] = json.loads(checks.read_text(encoding="utf8"))["checks"]
        for check in result["checks"]:
            if check["status"] == "possible conflict":
                for ingredient in items:
                    if ingredient["name"].lower().endswith(check["ingredient"].lower()):
                        ingredient["amount"] = ""
                for step in result["steps"]:
                    source = result["sources"][step["source"]]
                    if check["ingredient"].lower() in source["quote"].lower():
                        step["instruction"] = (
                            f"Confirm the amount of {check['ingredient']} before continuing. Listen to the original step."
                        )
                        source["flags"].append(
                            f"Spoken {check['generated']} vs on-screen {check['screen']}. Confirm the unit."
                        )
    return result


def gpu(folder, options, duration, settings, progress):
    progress("Running Whisper and Qwen on the GPU")
    output = folder / "gpu"
    args = [
        settings.gpu_python or sys.executable,
        str(ROOT / "ml/inference.py"),
        str(folder / "clip.mp4"),
        "--language",
        options["language"],
        "--out",
        str(output),
    ]
    if settings.ocr:
        args.append("--ocr")
    subprocess.run(
        args,
        env=dict(os.environ, PYTHONUTF8="1"),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=1800,
    )
    (run,) = (output / "runs").iterdir()
    return adapt_gpu(
        run,
        json.loads((run / "recipe.json").read_text(encoding="utf8")),
        duration,
        options["title"],
    )
