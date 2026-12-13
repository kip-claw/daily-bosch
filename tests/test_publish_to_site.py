from __future__ import annotations

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from daily_bosch.scripts import publish_to_site


class PushWithRetryTests(unittest.TestCase):
    def setUp(self) -> None:
        """Model a clean checkout unless a test supplies a conflict."""
        self.status = self.enterContext(patch.object(subprocess, "check_output", return_value=b""))

    def test_conflict_stops_immediately(self) -> None:
        """Do not retry Git when the checkout has unresolved changes."""
        self.status.return_value = b"UU src/lib/newsBosch.json"
        failure = subprocess.CalledProcessError(1, ["git", "pull"])
        with patch.object(publish_to_site, "run", side_effect=failure) as command:
            with self.assertRaises(subprocess.CalledProcessError):
                publish_to_site.push_with_retry(Path("/tmp/repo"))
            command.assert_called_once()

    def test_succeeds_after_transient_failures(self) -> None:
        calls: list[list[str]] = []
        failures = {"count": 2}

        def fake_run(command: list[str], cwd: Path) -> None:
            calls.append(command)
            if command[:2] == ["git", "push"] and failures["count"] > 0:
                failures["count"] -= 1
                raise subprocess.CalledProcessError(1, command)

        with (
            patch.object(publish_to_site, "run", fake_run),
            patch.object(publish_to_site.time, "sleep"),
        ):
            publish_to_site.push_with_retry(Path("/tmp/repo"), attempts=4)

        pushes = [c for c in calls if c[:2] == ["git", "push"]]
        pulls = [c for c in calls if c[:2] == ["git", "pull"]]
        self.assertEqual(len(pushes), 3)
        self.assertEqual(len(pulls), 3)

    def test_raises_after_exhausting_attempts(self) -> None:
        def always_fail(command: list[str], cwd: Path) -> None:
            if command[:2] == ["git", "push"]:
                raise subprocess.CalledProcessError(1, command)

        with (
            patch.object(publish_to_site, "run", always_fail),
            patch.object(publish_to_site.time, "sleep"),
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                publish_to_site.push_with_retry(Path("/tmp/repo"), attempts=3)


class LatestImageTests(unittest.TestCase):
    def test_copies_dated_image_to_stable_alias(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dated = root / "2026/07/17.webp"
            latest = root / "latest.webp"
            dated.parent.mkdir(parents=True)
            dated.write_bytes(b"daily-bosch")

            publish_to_site.update_latest_image(dated, latest)

            self.assertEqual(latest.read_bytes(), b"daily-bosch")


class EinkImageTests(unittest.TestCase):
    def test_creates_a_dithered_trmnl_sized_png(self) -> None:
        import tempfile

        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            output = root / "eink.png"
            Image.linear_gradient("L").resize((1536, 1024)).save(source)

            publish_to_site.render_eink_image(source, output)

            with Image.open(output) as image:
                self.assertEqual(image.size, (800, 480))
                self.assertEqual(image.mode, "1")
                self.assertEqual(set(image.convert("L").tobytes()), {0, 255})


class PublishPreconditionTests(unittest.TestCase):
    @staticmethod
    def _init_repo(path: Path) -> None:
        subprocess.run(["git", "init", "-q", str(path)], check=True)
        subprocess.run(["git", "-C", str(path), "checkout", "-q", "-b", "main"], check=True)
        subprocess.run(
            ["git", "-C", str(path), "config", "user.email", "t@example.com"],
            check=True,
        )
        subprocess.run(["git", "-C", str(path), "config", "user.name", "Test"], check=True)
        (path / "seed.txt").write_text("seed", encoding="utf-8")
        subprocess.run(["git", "-C", str(path), "add", "seed.txt"], check=True)
        subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "seed"], check=True)

    def test_clean_main_passes(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self._init_repo(repo)
            publish_to_site.assert_publish_preconditions(repo)

    def test_wrong_branch_fails(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self._init_repo(repo)
            subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-b", "feature"], check=True)
            with self.assertRaises(ValueError):
                publish_to_site.assert_publish_preconditions(repo)

    def test_staged_changes_fail(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            self._init_repo(repo)
            (repo / "extra.txt").write_text("unrelated", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "extra.txt"], check=True)
            with self.assertRaises(ValueError):
                publish_to_site.assert_publish_preconditions(repo)


if __name__ == "__main__":
    unittest.main()
