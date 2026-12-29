"""公共流程「动作验收」表态机制的护栏测试。

## 为什么要这套东西

2026-09-25 实跑翻车暴露一个盲区：项目早有「每个动作都要长眼睛」的硬规矩，
但它的检查点是**路线 Runner 经 `machine.next_action()` 发的动作**
（`runner_base._require_transition_contract`）。而
`navigation` / `home_return` / `global_popups` 这些
**公共流程**同样在发动作，却**不经过任何路线的状态机** ⇒ 完全在管辖外。

（`unknown_screen` 当时也在这一串里：它靠「点屏幕中央」唤醒，那一下没有判据，
只能给它开豁免。2026-09-26 把「点中央」整段删掉之后它已经不发动作了 ——
它从清单和表态表里都划掉，豁免名单因此变成空的，见本文件末尾那条测试。）

`return_home_v2` 重写时把老实现的验收整段丢了，实跑出现「同一层连按两次 ESC」，
**没有任何机制拦下这个改动**。

`games/epic7/public_flow_verification.py` 就是补这个洞：给公共流程建一张
「表态表 + 加载期自查」，与 `modes.RESUME_EXEMPT` / `TRANSITION_EXEMPT` 同构。

## 这个文件守什么

1. **表态机制本身能发现漏**：漏登记、漏表态、表态不合规，都要报错。
2. **反向护栏**：源码里实际带动作的模块必须都在清单里 ——
   防「新写了公共流程忘了登记」，那种漏**不会让任何测试变红**。
3. **清单不能是摆设**：每个模块的表态内容要能对上真实的代码
   （比如声称用某个判据，那个判据就得真在代码里）。
"""

import ast
import collections
import unittest
from pathlib import Path

from auto_game_unified.games.epic7 import public_flow_verification as pfv


PACKAGE_DIR = Path(pfv.__file__).resolve().parent


class DeclarationGateTests(unittest.TestCase):
    """表态机制本身：漏了必须报错（fail-closed）。"""

    def test_the_real_repository_satisfies_both_checks(self):
        """当前仓库状态必须是合规的 —— 这是基线。"""
        pfv.assert_module_inventory_matches(PACKAGE_DIR)
        pfv.assert_public_flow_verification_declared()

    def test_the_load_time_check_is_wired_into_production_code(self):
        """AST 验证 main._install_finish_home 实际调用公共流程声明检查，而非只导入。"""
        source = (PACKAGE_DIR.parents[1] / "main.py").read_text(encoding="utf-8")
        tree = ast.parse(source)

        called = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertIn(
            "assert_public_flow_verification_declared",
            called,
            "公共流程的表态自查必须被生产代码真正调用，"
            "否则它和 modes._assert_resume_declared 一样只是摆设",
        )

        # 蹭车确认：它应当跟 `_assert_finish_home_declared()` 在同一个函数里，
        # 而不是散落在某个不相干的位置（那样会在错误的时机触发或永不触发）。
        installers = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "_install_finish_home"
        ]
        self.assertTrue(installers, "找不到 _install_finish_home")
        install_src = ast.get_source_segment(source, installers[0]) or ""
        self.assertIn(
            "_assert_finish_home_declared",
            install_src,
            "两个加载期自查应当并排放在一起，便于对照维护",
        )

    def test_a_missing_declaration_is_rejected(self):
        """模块带动作却不在清单里 ⇒ 报错（**这条就是抓 `return_home_v2` 那种漏**）。"""
        original = pfv.ACTION_BEARING_MODULES
        pfv.ACTION_BEARING_MODULES = frozenset(set(original) - {"home_return.py"})
        try:
            with self.assertRaises(RuntimeError) as caught:
                pfv.assert_module_inventory_matches(PACKAGE_DIR)
            self.assertIn("home_return.py", str(caught.exception))
        finally:
            pfv.ACTION_BEARING_MODULES = original

    def test_a_module_without_a_stance_is_rejected(self):
        """在清单里、却不在表态表里 ⇒ 报错。"""
        original = dict(pfv.PUBLIC_FLOW_VERIFICATION)
        try:
            del pfv.PUBLIC_FLOW_VERIFICATION["home_return.py"]
            with self.assertRaises(RuntimeError) as caught:
                pfv.assert_public_flow_verification_declared()
            self.assertIn("home_return.py", str(caught.exception))
        finally:
            pfv.PUBLIC_FLOW_VERIFICATION.clear()
            pfv.PUBLIC_FLOW_VERIFICATION.update(original)

    def test_a_stance_cannot_be_both_ways(self):
        """``mechanism`` 与 ``exempt_reason`` **都写** ⇒ 报错（只能二选一）。"""
        original = pfv.PUBLIC_FLOW_VERIFICATION["navigation.py"]
        try:
            pfv.PUBLIC_FLOW_VERIFICATION["navigation.py"] = (
                pfv.PublicFlowVerification(
                    module="navigation.py",
                    mechanism="有机制",
                    exempt_reason="又说不必",
                )
            )
            with self.assertRaises(RuntimeError):
                pfv.assert_public_flow_verification_declared()
        finally:
            pfv.PUBLIC_FLOW_VERIFICATION["navigation.py"] = original

    def test_a_stance_cannot_be_neither(self):
        """两边**都不写** ⇒ 报错（不许用空白充数）。"""
        original = pfv.PUBLIC_FLOW_VERIFICATION["navigation.py"]
        try:
            pfv.PUBLIC_FLOW_VERIFICATION["navigation.py"] = (
                pfv.PublicFlowVerification(module="navigation.py")
            )
            with self.assertRaises(RuntimeError):
                pfv.assert_public_flow_verification_declared()
        finally:
            pfv.PUBLIC_FLOW_VERIFICATION["navigation.py"] = original

    def test_the_table_and_the_inventory_must_agree(self):
        """表态表里有、清单里没有 ⇒ 报错（两边必须一致）。"""
        original = pfv.ACTION_BEARING_MODULES
        pfv.ACTION_BEARING_MODULES = frozenset(set(original) - {"navigation.py"})
        try:
            with self.assertRaises(RuntimeError) as caught:
                pfv.assert_public_flow_verification_declared()
            self.assertIn("navigation.py", str(caught.exception))
        finally:
            pfv.ACTION_BEARING_MODULES = original


class InventoryMatchesSourceTests(unittest.TestCase):
    """反向护栏：清单必须与真实源码一致（防「新模块忘了登记」）。"""

    def test_every_action_bearing_module_is_declared(self):
        """源码里所有真正调用 ``X.click/back/swipe`` 的公共流程模块都要在清单里。"""
        # 从生产派生函数取路线模块，避免测试另维护名单。
        routes = pfv.route_module_names()
        # 与 ``pfv.assert_module_inventory_matches`` 的 skip 保持一致：两个 Runner
        # 基类都是「路线 Runner 的骨架」，由路线级的三张表管，不算公共流程。
        skip = {
            "modes.py",
            "runner_base.py",
            "transactional_runner_base.py",
            "__init__.py",
            "public_flow_verification.py",
        }

        for path in sorted(PACKAGE_DIR.glob("*.py")):
            name = path.name
            if name.startswith("_") or name in skip or name in routes:
                continue
            has_action = pfv._calls_runtime_action(
                path, {"click", "back", "swipe"}
            )
            if has_action:
                self.assertIn(
                    name,
                    pfv.ACTION_BEARING_MODULES,
                    f"{name} 带动作但没登记进 ACTION_BEARING_MODULES",
                )

    def test_the_scanner_ignores_mentions_in_text(self):
        """扫描必须用 AST、不能看字符串 —— 否则文档里提一句 `runtime.click(` 就误报。

        这条不是假想：``public_flow_verification.py`` 自己的 docstring 里就写着
        ``runtime.click(``，字符串匹配会把它当成「带动作的模块」。
        """
        self.assertFalse(
            pfv._calls_runtime_action(Path(pfv.__file__), {"click", "back", "swipe"}),
            "本模块只在文档里提到动作，不该被判成带动作的模块",
        )

    def test_the_scanner_does_find_real_calls(self):
        """反向确认扫描不是「恒为 False」——那会让上一条变成空测试。"""
        self.assertTrue(
            pfv._calls_runtime_action(
                PACKAGE_DIR / "home_return.py", {"click", "back", "swipe"}
            )
        )


class StanceContentTests(unittest.TestCase):
    """表态的内容要能对上真实代码，不能是空话。"""

    def test_home_return_declares_the_observe_mechanism(self):
        """核对页面身份验收器的真实 AST 调用：点击、ESC、停用门槛及 observe 参数。

        统计调用次数而非关键词或方法名集合，避免漏掉某个输入分支。
        """
        source = (PACKAGE_DIR / "home_return.py").read_text(encoding="utf-8")
        tree = ast.parse(source)

        classes = {
            node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
        }
        self.assertIn(
            "_ActionVerifier", classes, "v2 的验收器必须是个真实的类"
        )

        calls = collections.Counter(
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "verifier"
        )
        # 现行五个点击入口均须经过验收；已退役的骑士团活动整屏专用关闭不再授权。
        # 在名称层面检查所有真实动作，避免只按数量判断安全。
        self.assertEqual(
            5,
            calls["act"],
            f"现行5处点击必须全部经过验收，实际 {calls['act']} 处",
        )
        # 2 处 ESC：局内 / 兜底
        self.assertEqual(
            2,
            calls["press_esc"],
            f"应当有 2 处 ESC 经过验收，实际 {calls['press_esc']} 处",
        )
        # 现行五个点击入口与停用闸门一一对应；首任务中心探测是一次性
        # 独立输入，复用「打开快捷菜单」停用作为额外否决，不能替代任何原闸门。
        verifier_calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "verifier"
        ]
        act_names = collections.Counter(
            ast.literal_eval(node.args[0])
            for node in verifier_calls if node.func.attr == "act"
        )
        self.assertEqual(
            collections.Counter({
                "点酒馆": 1, "打开快捷菜单": 1, "放弃战斗": 1,
                "结束（放弃战斗）": 1, "关闭整屏提示": 1,
            }),
            act_names,
        )
        retired_names = collections.Counter(
            ast.literal_eval(node.args[0])
            for node in verifier_calls if node.func.attr == "is_retired"
        )
        probe_guards = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.If)
            and any(
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and isinstance(child.func.value, ast.Name)
                and child.func.value.id == "runtime"
                and child.func.attr == "click"
                and len(child.args) >= 2
                and isinstance(child.args[1], ast.Constant)
                and child.args[1].value == "opening-resume-probe"
                for statement in node.body if isinstance(statement, ast.With)
                for child in ast.walk(statement)
            )
        ]
        self.assertEqual(1, len(probe_guards))
        probe_veto = [
            node for node in ast.walk(probe_guards[0].test)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "verifier"
            and node.func.attr == "is_retired"
        ]
        self.assertEqual(1, len(probe_veto))
        self.assertEqual("打开快捷菜单", ast.literal_eval(probe_veto[0].args[0]))
        self.assertEqual(act_names + collections.Counter({"打开快捷菜单": 1}), retired_names)
        self.assertEqual(
            {"act", "press_esc", "is_retired"},
            set(calls),
            "验收器上不该出现计划外的调用入口",
        )

        functions = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "return_home_v2"
        }
        self.assertIn("return_home_v2", functions)
        arguments = {
            arg.arg
            for arg in (
                functions["return_home_v2"].args.args
                + functions["return_home_v2"].args.kwonlyargs
            )
        }
        self.assertIn("observe", arguments, "页面识别必须是真形参")

    def test_no_public_flow_module_is_exempt_from_the_rule(self):
        """所有登记公共流程均须有验收机制，不允许静默新增豁免。"""
        exempt = {
            name
            for name, entry in pfv.PUBLIC_FLOW_VERIFICATION.items()
            if entry.exempt_reason
        }
        self.assertEqual(set(), exempt)


if __name__ == "__main__":
    unittest.main()
