"""infra/deploy.sh: which commit it puts on the server, on a throwaway repository. The commands after the checkout are stand-ins, and the
stand-in for docker-compose stops the script there. Nothing is built or deployed."""

import os
import pathlib
import shutil
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[3] / "infra" / "deploy.sh"
STUBS = {"sudo": 'shift 2; exec "$@"', "install": "exit 0", "systemctl": "exit 0", "journalctl": "echo vacuumed", "compose-stub": "exit 42"}
REACHED_COMPOSE = 42
pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def server(tmp_path):
    """(the app folder on the "server", its commits oldest first): first, second, then one that adds a migration."""
    origin, app, bin_dir = tmp_path / "origin", tmp_path / "app", tmp_path / "bin"
    (origin / "infra").mkdir(parents=True)
    (origin / "infra" / "journald-retention.conf").write_text("x\n")
    git(origin, "init", "-q", "-b", "main")
    commits = []
    for n in ("first", "second", "third"):
        (origin / "code.txt").write_text(n)
        if n == "third":
            versions = origin / "apps" / "api" / "migrations" / "versions"
            versions.mkdir(parents=True)
            (versions / "0002_new.py").write_text("x\n")
        git(origin, "add", "-A")
        git(origin, "commit", "-q", "-m", n)
        commits.append(git(origin, "rev-parse", "HEAD"))
    subprocess.run(["git", "clone", "-q", str(origin), str(app)], check=True)
    bin_dir.mkdir()
    for name, body in STUBS.items():
        (bin_dir / name).write_text(f"#!/usr/bin/env bash\n{body}\n", newline="\n")
        (bin_dir / name).chmod(0o755)
    return app, commits


def deploy(app, *args, **env):
    path = f"{app.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    return subprocess.run([shutil.which("bash"), str(SCRIPT), *args], capture_output=True, text=True,
                          env={**os.environ, "PATH": path, "APP_DIR": app.as_posix(), "COMPOSE": "compose-stub", **env})


def test_without_a_commit_it_deploys_the_newest_main(server):
    app, commits = server
    git(app, "reset", "-q", "--hard", commits[0])
    assert deploy(app).returncode == REACHED_COMPOSE
    assert git(app, "rev-parse", "HEAD") == commits[2]


def test_with_a_commit_it_goes_back_and_the_next_deploy_goes_forward_again(server):
    app, commits = server
    git(app, "reset", "-q", "--hard", commits[1])
    done = deploy(app, commits[0][:7])
    assert done.returncode == REACHED_COMPOSE, done.stdout + done.stderr
    assert git(app, "rev-parse", "HEAD") == commits[0]
    assert git(app, "branch", "--show-current") == "main"  # still on the branch, so `git pull --ff-only` works, in older copies too
    assert deploy(app).returncode == REACHED_COMPOSE
    assert git(app, "rev-parse", "HEAD") == commits[2]


def test_it_refuses_to_go_back_past_a_migration_unless_told_the_database_was_downgraded(server):
    app, commits = server
    refused = deploy(app, commits[1])
    assert refused.returncode == 1 and "0002_new.py" in refused.stdout
    assert git(app, "rev-parse", "HEAD") == commits[2]  # nothing touched
    assert deploy(app, commits[1], MIGRATIONS_DOWNGRADED="1").returncode == REACHED_COMPOSE
    assert git(app, "rev-parse", "HEAD") == commits[1]


def test_it_refuses_a_commit_that_is_not_on_main(server):
    app, commits = server
    refused = deploy(app, "0123456789abcdef")
    assert refused.returncode == 1 and "not a commit on main" in refused.stdout
    assert git(app, "rev-parse", "HEAD") == commits[2]
