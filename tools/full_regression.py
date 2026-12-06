"""在发布检查中核验可以复用的 GitHub 全量回归记录。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from auto_game_unified.tools import check


def fingerprint(tree: str, environment: list[str]) -> str:
    return hashlib.sha256(json.dumps([tree, environment]).encode("utf-8")).hexdigest()


def current_identity() -> tuple[str, str | None]:
    revision, tree = subprocess.check_output(
        ["git", "rev-parse", "HEAD", "HEAD^{tree}"], cwd=check.PACKAGE_DIR, text=True,
    ).splitlines()
    runner = [os.environ.get(name, "") for name in ("RUNNER_OS", "RUNNER_ARCH", "ImageOS", "ImageVersion")]
    if not all(runner):
        return revision, None
    packages = subprocess.check_output(
        [sys.executable, "-m", "pip", "freeze", "--all"], text=True,
    ).splitlines()
    return revision, fingerprint(tree, [sys.version, *runner, *sorted(packages)])


def find_prior_full(api, revision: str, identity: str) -> int | None:
    # 只信任这个提交自己的运行，以及产生这个提交的已合并 PR。
    refs = [("workflow_dispatch", revision), ("push", revision)]
    for pr in api(f"/commits/{revision}/pulls"):
        if pr["merged_at"] and pr["merge_commit_sha"] == revision and pr["base"]["ref"] == "main":
            head = pr["head"]["sha"]
            refs.extend((("pull_request", head), ("workflow_dispatch", head)))

    for event, sha in refs:
        query = urlencode({"event": event, "head_sha": sha, "status": "success", "per_page": 10})
        for run in api(f"/actions/workflows/tests.yml/runs?{query}")["workflow_runs"]:
            if run["conclusion"] != "success":
                continue
            jobs = api(f"/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs")["jobs"]
            job_name = "pytest" if event == "pull_request" else "release-regression"
            for job in jobs:
                if job["name"] == job_name and job["conclusion"] == "success" and any(
                    step["name"] == f"Full regression passed ({identity})"
                    and step["conclusion"] == "success" for step in job["steps"]
                ):
                    return run["id"]
    return None


def github_api(endpoint: str):
    repository = os.environ["GITHUB_REPOSITORY"]
    request = Request(
        f"{os.environ['GITHUB_API_URL']}/repos/{repository}{endpoint}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse", action="store_true", help="核验此前的完整通过记录")
    args = parser.parse_args()
    try:
        revision, identity = current_identity()
    except (OSError, subprocess.CalledProcessError, ValueError):
        print("[full] Could not identify this environment; previous evidence cannot be reused.")
        return 0
    if identity is None:
        print("[full] Runner identity is incomplete; previous evidence cannot be reused.")
        return 0
    outputs = [f"key={identity}"]
    if args.reuse:
        try:
            run_id = find_prior_full(github_api, revision, identity)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"[full] Could not verify a previous run ({type(error).__name__}); run the suite.")
            run_id = None
        if run_id is not None:
            repository = os.environ["GITHUB_REPOSITORY"]
            server = os.environ["GITHUB_SERVER_URL"]
            print(f"[full] Reusing {server}/{repository}/actions/runs/{run_id}")
            outputs.append("reused=true")
        else:
            print("[full] No matching full regression evidence; run the suite.")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write("\n".join(outputs) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
