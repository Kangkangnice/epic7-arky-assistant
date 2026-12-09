"""Compare reviewed upstream file identities; never download or execute upstream code."""
from __future__ import annotations

import json
import os
import re
from urllib.parse import quote
from urllib.request import Request, urlopen


# Public source references and reviewed Git blob SHA; update only after human review.
SOURCES = (
    ("MaaXYZ/MaaFramework", "main", "source/MaaToolkit/AdbDevice/AdbDeviceWin32Finder.cpp", "8368608ed3198418224d92fb426172cab7e76382"),
    ("MaaXYZ/MaaFramework", "main", "source/MaaToolkit/AdbDevice/AdbDeviceFinder.cpp", "a0b813e3714c10bd1641a0a53976d6c175355f19"),
    ("LmeSzinc/AzurLaneAutoScript", "master", "module/device/platform/emulator_windows.py", "c48a0922a614d9c7113c9a2397092d740a180916"),
    ("MaaAssistantArknights/MaaAssistantArknights", "dev-v2", "docs/zh-cn/manual/device/windows.md", "c19239a88fa43afe9bb0190d4045965b780fc9b5"),
    ("MAA1999/M9A", "main", "docs/zh_cn/manual/connection.md", "7e0efc898441f9596a24f8125a0d2db09e988ef4"),
)


def _get_json(path: str) -> dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ArkyAssistant-upstream-review"}
    if token := os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = Request("https://api.github.com/" + path, headers=headers)
    with urlopen(request, timeout=15) as response:
        raw = response.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("response exceeds limit")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("unexpected response")
    return data


def inspect_sources() -> tuple[list[str], bool]:
    lines = ["# 模拟器上游兼容规则巡检", "", "仅报告文件身份变化，不自动修改规则或执行上游程序。", ""]
    heads: dict[tuple[str, str], str] = {}
    failed = False
    for repo, branch, path, reviewed in SOURCES:
        try:
            key = (repo, branch)
            if key not in heads:
                commit = _get_json(f"repos/{repo}/commits/{quote(branch, safe='')}").get("sha")
                if not isinstance(commit, str) or not re.fullmatch(r"[a-f0-9]{40}", commit):
                    raise ValueError("invalid commit identity")
                heads[key] = commit
            commit = heads[key]
            data = _get_json(f"repos/{repo}/contents/{quote(path)}?ref={commit}")
            blob = data.get("sha")
            if not isinstance(blob, str) or not re.fullmatch(r"[a-f0-9]{40}", blob):
                raise ValueError("invalid file identity")
            state = "无变化" if blob == reviewed else "待审核"
            lines.append(f"- {state}：[ {repo}/{path} ](https://github.com/{repo}/blob/{commit}/{quote(path)})")
            if blob != reviewed:
                lines.append(f"  - 已审阅 blob: `{reviewed}`；当前 blob: `{blob}`")
        except (OSError, ValueError, RecursionError) as error:
            failed = True
            lines.append(f"- 检查失败：{repo}/{path}（{type(error).__name__}），不能判断无变化。")
    lines.extend(["", "待审核项：核对实际差异、许可和适用版本，补充正反测试后通过 PR 更新规则及基线。"])
    return lines, failed


def main() -> int:
    lines, failed = inspect_sources()
    print("\n".join(lines))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
