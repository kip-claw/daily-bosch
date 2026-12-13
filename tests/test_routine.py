"""Full offline rehearsal with a local Git origin and simulated external services."""

import json
import subprocess
import sys
from pathlib import Path

from daily_bosch.config import SCRIPTS, environment


def test_offline_edition(tmp_path, monkeypatch):
    """Run real staging, rendering, publication, verification and duplicate prevention."""
    site = tmp_path / "site"
    site.mkdir()
    remote = tmp_path / "remote.git"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    def git(*args):
        """Run Git against the isolated fixture, e.g. git('status')."""
        return subprocess.check_output(["git", *args], cwd=site, text=True, timeout=15).strip()

    git("init", "-q", "-b", "main")
    git("init", "-q", "--bare", str(remote))
    git("remote", "add", "origin", str(remote))
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    index = site / "src/lib/newsBosch.json"
    index.parent.mkdir(parents=True)
    index.write_text("[]")
    (site / ".gitignore").write_text("node_modules/\n")
    git("add", ".")
    git("commit", "-qm", "fixture")
    git("push", "-qu", "origin", "main")
    commands = tmp_path / "commands"
    commands.mkdir()
    stages = tmp_path / "stages"
    stages.mkdir()

    def executable(path, body):
        """Write a stub program for this fixture only, e.g. executable(node, body)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        path.chmod(0o700)

    executable(site / "node_modules/.bin/prettier", "#!/bin/sh\nexit 0\n")
    executable(commands / "node", "#!/bin/sh\necho v24.0.0\n")
    executable(commands / "npm", "#!/bin/sh\nexit 0\n")
    executable(
        commands / "openclaw",
        f"#!{sys.executable}\n"
        + """import sys,json
from PIL import Image
if sys.argv[1]=='--version':print('fixture')
elif sys.argv[2]=='model':
    themes=[dict(name=f'Topic {i}',interpretation='Test interpretation',storyRanks=[i]) for i in (1,2,3)]
    print(json.dumps({'outputs':[{'text':json.dumps(themes)}],'model':'fixture'}))
elif sys.argv[2]=='image':
    Image.linear_gradient('L').resize((3840,2160)).convert('RGB').save(sys.argv[sys.argv.index('--output')+1],compress_level=1)
    print('{}')
else:sys.exit(9)
""",
    )
    for p in SCRIPTS.glob("*.py"):
        if p.name != "chartbeat_snapshot.py":
            (stages / p.name).symlink_to(p)
    (stages / "chartbeat_snapshot.py").write_text("""import sys,json,datetime,pathlib
stories=[dict(rank=i,title=f'Example title {i}',url=f'https://example.org/story/{i}',readers=10) for i in range(1,8)]
pathlib.Path(sys.argv[sys.argv.index('--output')+1]).write_text(json.dumps(dict(retrievedAt=datetime.datetime.now(datetime.UTC).isoformat().replace('+00:00','Z'),metric='concurrent readers',stories=stories)))
""")
    profile = tmp_path / "fixture.toml"
    profile.write_text(
        (Path(__file__).parents[1] / "examples/profile.toml")
        .read_text()
        .replace("/opt/example", str(tmp_path))
        .replace("/usr/bin/node", str(commands / "node"))
        .replace("publish = false", "publish = true")
    )
    profile.chmod(0o600)
    env = environment(profile, "run")
    env.update(SCRIPTS=str(stages), PATH=str(commands) + ":/usr/bin:/bin")

    def execute():
        """Return a single local runner result, e.g. execute()."""
        return subprocess.run(
            ["/bin/bash", str(SCRIPTS / "run.sh")],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=90,
        )

    result = execute()
    log = tmp_path / "state/logs/daily-bosch.log"
    assert result.returncode == 0, (result.stderr, log.read_text()[-1200:])
    assert json.loads(result.stdout)["published"] is True
    assert git("rev-parse", "HEAD") == git("rev-parse", "origin/main")
    assert len(git("diff", "--name-only", "HEAD~", "HEAD").splitlines()) == 6
    assert not git("status", "--porcelain")
    before = git("rev-parse", "HEAD")
    assert execute().returncode == 0
    assert git("rev-parse", "HEAD") == before
    report = subprocess.run(
        [sys.executable, str(SCRIPTS / "report.py")],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert json.loads(report.stdout)["status"] == "completed", report.stdout
