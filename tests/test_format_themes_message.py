import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "src/daily_bosch/scripts" / "format_themes_message.py"


def write_run(run_dir: Path, run_date: str = "2026-09-19"):
    chartbeat = {
        "retrievedAt": f"{run_date}T10:10:41Z",
        "stories": [{"rank": 1}, {"rank": 2}],
    }
    themes = [
        {
            "name": "Test Theme",
            "interpretation": "A verified interpretation.",
            "storyRanks": [1, 2],
        }
    ]
    (run_dir / "chartbeat.json").write_text(json.dumps(chartbeat))
    (run_dir / "themes.json").write_text(json.dumps(themes))
    (run_dir / "manifest.json").write_text(
        json.dumps({"generatedAt": f"{run_date}T10:15:06Z", "themes": themes})
    )


def run_formatter(run_dir: Path, output: Path, run_date: str = "2026-09-19"):
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--run-dir",
            str(run_dir),
            "--date",
            run_date,
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
    )


def test_formats_verified_themes(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    output = tmp_path / "themes.txt"
    write_run(run_dir)

    result = run_formatter(run_dir, output)

    assert result.returncode == 0
    assert "- Test Theme: A verified interpretation." in output.read_text()


def test_rejects_stale_artifacts(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    output = tmp_path / "themes.txt"
    write_run(run_dir, run_date="2026-09-18")

    result = run_formatter(run_dir, output)

    assert result.returncode != 0
    assert "not from the requested date" in result.stderr


def test_rejects_unknown_story_rank(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    output = tmp_path / "themes.txt"
    write_run(run_dir)
    themes_path = run_dir / "themes.json"
    themes = json.loads(themes_path.read_text())
    themes[0]["storyRanks"] = [99]
    themes_path.write_text(json.dumps(themes))
    (run_dir / "manifest.json").write_text(
        json.dumps({"generatedAt": "2026-09-19T10:15:06Z", "themes": themes})
    )

    result = run_formatter(run_dir, output)

    assert result.returncode != 0
    assert "missing Chartbeat story rank" in result.stderr
