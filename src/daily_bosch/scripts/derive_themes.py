#!/usr/bin/env python3
"""Derive 3-6 editorial themes from a Chartbeat snapshot using a model.

The Daily Bosch requires an AI-authored editorial synthesis. If the model is
unavailable or returns invalid structured output, this script fails so the
orchestrator stops before generating or publishing an edition.

themes.json is written as a LIST of {name, interpretation, storyRanks} so it
stays compatible with build_manifest.py and publish_to_site.py. Concrete
motifs and the theme source are reported on stdout for the orchestrator.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SOURCE = os.environ.get("BOSCH_SOURCE", "news")

MIN_THEMES = 3
MAX_THEMES = 6


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def build_prompt(stories: list[dict], direction: dict) -> str:
    story_lines = "\n".join(
        f"- rank {s['rank']}: {s['title']} "
        f"(sections: {', '.join(s.get('sections', []) or ['n/a'])}; "
        f"{s.get('readers', 0)} readers)"
        for s in stories
    )
    ranks = ", ".join(str(s["rank"]) for s in stories)
    return (
        f"You are an editorial analyst. From the ranked {SOURCE} most-read stories "
        "below, derive themes that capture the day's news for an allegorical "
        "illustration.\n\n"
        "Return ONLY a JSON array (no prose, no code fences) of "
        f"{MIN_THEMES} to {MAX_THEMES} objects. Each object must have:\n"
        '  "name": short title (3-6 words),\n'
        '  "interpretation": one sentence on what it means,\n'
        '  "storyRanks": array of integers, each an existing rank,\n'
        '  "motifs": array of 1-2 concrete, original visual nouns, each encoding '
        "a specific detail from a cited story (an object, place-type, number, or "
        "action) rendered symbolically, never a brand, logo, or real person.\n\n"
        f"Valid ranks: {ranks}. Every storyRanks entry MUST be one of these. "
        "Each theme must cite at least one rank. Weight higher-ranked stories "
        "more, but treat reader counts only as a timestamped attention signal.\n\n"
        f"Creative direction for {direction.get('date', 'today')}: "
        f"symbol families {', '.join(direction.get('symbolFamilies', []))}; "
        f"narrative motion {direction.get('narrativeMotion', '')}.\n\n"
        "Ranked stories:\n"
        f"{story_lines}\n"
    )


def call_model(prompt: str, model: str | None, timeout: int) -> dict:
    command = [
        "openclaw",
        "infer",
        "model",
        "run",
        "--json",
        "--thinking",
        "low",
        "--prompt",
        prompt,
    ]
    if model:
        command[4:4] = ["--model", model]
    # Only retry a transport interruption, never a refusal or invalid output.
    import time

    for attempt in (1, 2):
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired:
            # str(TimeoutExpired) includes the entire command and source prompt.
            raise RuntimeError(f"theme CLI timed out after {timeout}s") from None
        if not result.returncode:
            return json.loads(result.stdout)
        detail = result.stderr or result.stdout or ""
        categories = (
            ("attribution or permission", r"attribution|permission|unauthorized|forbidden|denied"),
            ("thinking level incompatible", r"thinking level|unsupported thinking"),
            ("runtime incompatible", r"node.js|node version|requires node"),
            ("quota or rate limit", r"quota|429|rate limit"),
            ("connection interrupted", r"ECONNRESET|connection reset|EAI_AGAIN|socket hang up"),
        )
        reason = next(
            (label for label, pattern in categories if re.search(pattern, detail, re.I)),
            "unclassified CLI error",
        )
        if reason != "connection interrupted" or attempt == 2:
            raise RuntimeError(
                f"model CLI exited {result.returncode}: {reason} (attempt {attempt})"
            )
        print("Theme connection interrupted; retrying same CLI in 10s", file=sys.stderr)
        time.sleep(10)
    raise RuntimeError("Theme attempts exhausted")


def extract_text(envelope: dict) -> str:
    outputs = envelope.get("outputs") or []
    if not outputs or not isinstance(outputs[0], dict):
        raise ValueError("model response has no outputs")
    text = outputs[0].get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("model response has empty text")
    return text


def parse_themes_text(text: str) -> list[dict]:
    cleaned = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    data = json.loads(cleaned)
    if not isinstance(data, list):
        raise ValueError("themes payload is not a list")
    return data


def validate_themes(themes: list[dict], valid_ranks: set[int]) -> tuple[list[dict], list[str]]:
    if not MIN_THEMES <= len(themes) <= MAX_THEMES:
        raise ValueError(f"expected {MIN_THEMES}-{MAX_THEMES} themes, got {len(themes)}")
    normalized: list[dict] = []
    motifs: list[str] = []
    for theme in themes:
        if not isinstance(theme, dict):
            raise ValueError("theme is not an object")
        name = str(theme.get("name", "")).strip()
        interpretation = str(theme.get("interpretation", "")).strip()
        if not name or not interpretation:
            raise ValueError("theme missing name or interpretation")
        raw_ranks = theme.get("storyRanks") or []
        if not isinstance(raw_ranks, list) or not raw_ranks:
            raise ValueError(f"theme '{name}' has no storyRanks")
        ranks: list[int] = []
        for value in raw_ranks:
            rank = int(value)
            if rank not in valid_ranks:
                raise ValueError(f"theme '{name}' cites unknown rank {rank}")
            ranks.append(rank)
        normalized.append({"name": name, "interpretation": interpretation, "storyRanks": ranks})
        for motif in theme.get("motifs") or []:
            motif = str(motif).strip()
            if motif:
                motifs.append(motif)
    return normalized, list(dict.fromkeys(motifs))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chartbeat", type=Path, required=True)
    parser.add_argument("--direction", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--model",
        default=None,
        help="Optional provider/model override; defaults to the configured model.",
    )
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()

    snapshot = read_json(args.chartbeat)
    direction = read_json(args.direction)
    stories = snapshot.get("stories", [])
    if len(stories) < 5:
        print("Need at least five stories in the snapshot", file=sys.stderr)
        return 1
    valid_ranks = {story["rank"] for story in stories}
    try:
        prompt = build_prompt(stories, direction)
        envelope = call_model(prompt, args.model, args.timeout)
        text = extract_text(envelope)
        parsed = parse_themes_text(text)
        themes, motifs = validate_themes(parsed, valid_ranks)
    except (
        subprocess.SubprocessError,
        RuntimeError,
        json.JSONDecodeError,
        ValueError,
        OSError,
    ) as exc:
        print(f"Theme model call failed: {exc}", file=sys.stderr)
        return 1

    theme_source = "model"
    used_model = envelope.get("model")
    used_provider = envelope.get("provider")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(themes, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    meta = {
        "themeSource": theme_source,
        "model": used_model,
        "provider": used_provider,
        "themeCount": len(themes),
        "motifs": motifs,
    }
    (args.output.parent / "themes-meta.json").write_text(
        json.dumps(meta, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"output": str(args.output), **meta}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
