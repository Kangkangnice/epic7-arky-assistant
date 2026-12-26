"""预览、送测和重新送审共用合并差异。只有正式候选可以申请一次完整回归。"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from auto_game_unified.tools import check, regression_scope


GOVERNANCE = {
    "status_doc", "docs_index", "doc_review", "new_decision", "governance_selfcheck",
    "core_dependencies", "route_acceptance", "check_gate", "cloud_scope", "hero_roster_check",
    "full_regression", "full_regression_shards", "unicode_path_guard",
}


def decision(scope, stage):
    if scope.unknown or not scope.tests:
        return "blocked"
    if not scope.full or stage == "develop":
        return "targeted"
    return "full" if stage == "submit" else "resubmit"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=check.PACKAGE_DIR).decode("utf-8-sig")


def plan(base, head="HEAD"):
    files = check.git(base, head)
    before = set(git("ls-tree", "-r", "--name-only", "-z", base).split("\0"))
    after = set(git("ls-tree", "-r", "--name-only", "-z", head).split("\0"))

    def contents(path):
        old = git("show", f"{base}:{path}") if path in before else ""
        new = git("show", f"{head}:{path}") if path in after else ""
        return old, new

    return files, regression_scope.select(files, contents, deleted_files=before - after)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="PR 取 HEAD^1，主题分支取与 origin/main 的共同祖先")
    parser.add_argument("--stage", choices=("develop", "submit", "update"), default="develop")
    parser.add_argument("--plan", action="store_true", help="仅预览")
    parser.add_argument("--after-governance", action="store_true", help="当轮治理检查已通过，去掉重复项")
    parser.add_argument("--export", action="store_true", help="向工作流交付选测结论")
    args = parser.parse_args()
    try:
        files, scope = plan(args.base)
    except (OSError, RuntimeError, ValueError, SyntaxError, subprocess.CalledProcessError) as error:
        print(f"差异读取失败，不启动回归。{error}")
        return 2
    mode = decision(scope, args.stage)
    def test_paths(items):
        targets = []
        for item in sorted(items):
            file, sep, node = item.partition("::")
            targets.append(f"{check.PACKAGE}/tests/test_{file}.py{sep}{node}")
        return targets

    targets = test_paths(scope.tests - GOVERNANCE if args.after_governance else scope.tests)
    reason = "、".join(scope.full) or "未命中全局行为"
    details = [
        f"阶段 {args.stage} · {mode} · {os.getenv('GITHUB_SHA', '本地预览')}",
        f"检查依据 {reason}", f"路线 {', '.join(sorted(scope.routes)) or '专项检查'}",
        f"改动 {', '.join(files)}", f"定向 {', '.join(sorted(scope.tests))}",
    ]
    if mode == "blocked":
        details.append("待核对，补充调用方和必测项后重新推送：" + "、".join(scope.unknown or ["无有效测试"]))
    if mode == "resubmit":
        details.append("候选已更新。无有效记录时请退回草稿、完成修改再转为待审。")
    summary = "\n\n".join(details)
    print(summary, flush=True)
    if args.export:
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as output:
            output.write(summary + "\n")
        signature = hashlib.sha256("\n".join(targets).encode()).hexdigest()
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            target_plan = json.dumps(test_paths(scope.tests - GOVERNANCE), ensure_ascii=True, separators=(",", ":"))
            target_hash = hashlib.sha256(target_plan.encode("ascii")).hexdigest()
            output.write(f"mode={mode}\nselection={signature}\ntargeted_plan={target_plan}\ntargeted_hash={target_hash}\n")
        return 0
    if not args.plan and mode == "full":
        print("本入口仅选测。全量只由正式工作流核验后执行。")
        return 2
    if not args.plan and targets:
        status = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--durations=10", *targets], cwd=check.WORKSPACE
        ).returncode
        if status:
            return status
    return 2 if mode == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
