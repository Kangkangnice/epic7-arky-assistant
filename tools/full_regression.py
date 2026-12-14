"""核验同内容、同环境和相同范围的 GitHub 成功记录。"""

from __future__ import annotations

import argparse
from functools import cache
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
    environment = environment_identity()
    return revision, fingerprint(tree, environment) if environment else None


@cache
def environment_identity():
    runner = [os.environ.get(name, "") for name in ("RUNNER_OS", "RUNNER_ARCH", "ImageOS", "ImageVersion")]
    if not all(runner):
        return []
    packages = subprocess.check_output(
        [sys.executable, "-m", "pip", "freeze", "--all"], text=True,
    ).splitlines()
    return [sys.version, *runner, *sorted(packages)]


def match_job(job, identity, selection, business):
    if job["conclusion"] != "success":
        return None
    passed = {s["name"] for s in job["steps"] if s["conclusion"] == "success"}
    if job["name"] in {"pytest", "release-regression"}:
        if f"Full regression passed ({identity})" in passed:
            return "full"
        if business and f"Business regression passed ({business})" in passed:
            return "docs"
    if (selection and job["name"] in {"quick-checks", "draft-checks", "pytest"}
            and f"Targeted regression passed ({selection})" in passed):
        return "targeted"
    return None


def prior_result(api, revision, identity, selection=None, business=None):
    # 发布可验证产生该提交的合并 PR。尚未合并时只接受本次 head 的分支、手动或 PR 记录。
    head = os.getenv("PR_HEAD")
    refs = [(event, head or revision) for event in ("workflow_dispatch", "push", "pull_request")]
    if not head:
        for pr in api(f"/commits/{revision}/pulls"):
            if pr["merged_at"] and pr["merge_commit_sha"] == revision and pr["base"]["ref"] == "main":
                refs.extend((event, pr["head"]["sha"]) for event in ("pull_request", "workflow_dispatch"))
    for event, sha in refs:
        query = urlencode({"event": event, "head_sha": sha, "status": "success", "per_page": 10})
        for run in api(f"/actions/workflows/tests.yml/runs?{query}")["workflow_runs"]:
            if run["conclusion"] != "success":
                continue
            jobs = api(f"/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs")["jobs"]
            for job in jobs:
                kind = match_job(job, identity, selection, None)
                if kind:
                    return run["id"], kind

    # 同一 PR 仅补说明文字，可复用先前的业务验证。发布从不接受这条证据。
    if head and business and os.getenv("PR_NUMBER"):
        query = urlencode({"event": "pull_request", "branch": os.environ["GITHUB_HEAD_REF"],
                           "status": "success", "per_page": 10})
        for run in api(f"/actions/workflows/tests.yml/runs?{query}")["workflow_runs"]:
            if run["conclusion"] != "success" or not any(
                str(pr["number"]) == os.environ["PR_NUMBER"] for pr in run["pull_requests"]
            ):
                continue
            jobs = api(f"/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs")["jobs"]
            for job in jobs:
                kind = match_job(job, identity, None, business)
                if kind:
                    return run["id"], kind
    return None, None


def find_prior_full(api, revision: str, identity: str) -> int | None:
    return prior_result(api, revision, identity)[0]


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
    selection = os.getenv("SELECTION") if os.getenv("MODE") == "targeted" else None
    selection = fingerprint(selection, [identity]) if selection else None
    family = os.getenv("BUSINESS_TREE")
    business = None
    if family and os.getenv("PR_HEAD"):
        # 与完整凭据共用环境，但去除明确白名单内的说明文件。
        business = fingerprint(family, environment_identity())
    outputs = [f"key={identity}"]
    if business:
        outputs.append(f"business={business}")
    if selection:
        outputs.append(f"selection={selection}")
    if args.reuse:
        try:
            run_id, kind = prior_result(github_api, revision, identity, selection, business)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"[full] Could not verify a previous run ({type(error).__name__}); follow selected scope.")
            run_id = None
        if run_id is not None:
            repository = os.environ["GITHUB_REPOSITORY"]
            server = os.environ["GITHUB_SERVER_URL"]
            message = f"复用 {kind} 验证 {server}/{repository}/actions/runs/{run_id}"
            print(message)
            if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
                with Path(summary).open("a", encoding="utf-8") as stream:
                    stream.write(message + "\n")
            outputs.append("reused=true")
            outputs.append(f"kind={kind}")
        else:
            print("[full] No matching record. Follow the selected scope.")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write("\n".join(outputs) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
