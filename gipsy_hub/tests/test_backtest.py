"""The model backtest's marking rules and task file, without any real model.
Run from gipsy_hub/:   python -m unittest discover tests
"""

import argparse
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "backtest"))

import backtest  # noqa: E402


def make() -> backtest.Backtest:
    args = argparse.Namespace(url="http://127.0.0.1:9", agent=None, models=None, ctx=16384, quick=False,
                              stretch=False, cpu=False, pull=False, no_embed=False)
    return backtest.Backtest(args)


class TaskFileTests(unittest.TestCase):
    def setUp(self):
        self.bt = make()

    def test_every_task_is_well_formed(self):
        ids = set()
        tool_names = {t["function"]["name"] for t in backtest.ALL_TOOLS}
        for t in self.bt.spec["tasks"]:
            self.assertNotIn(t["id"], ids, "duplicate id")
            ids.add(t["id"])
            self.assertIn(t["agent"], backtest.AGENT_KEYS, t["id"])
            for p in t.get("must_include", []) + t.get("must_not", []):
                re.compile(p)
            if t["kind"] == "tool":
                want = t["expect"]["tool"]
                for name in (want if isinstance(want, list) else [want]):
                    if name is not None:
                        self.assertIn(name, tool_names, t["id"])
                        # The tool has to be one this agent is actually given.
                        given = {x["function"]["name"] for x in self.bt.tools_for(t["agent"])}
                        self.assertTrue(name in given or isinstance(want, list), f"{t['id']}: {t['agent']} lacks {name}")
            if t["kind"] == "route":
                for key in t["expect"]:
                    self.assertIn(key, [a.key for a in self.bt.nexus.active()], t["id"])
            if t["kind"] == "choice":
                self.assertIn(t["expect"], t["options"], t["id"])

    def test_every_agent_has_tasks_and_candidates(self):
        for a in backtest.AGENT_KEYS:
            self.assertTrue([t for t in self.bt.spec["tasks"] if t["agent"] == a], a)
            self.assertTrue(self.bt.spec["candidates"].get(a), a)

    def test_quick_mode_is_smaller(self):
        bt = make()
        bt.args.quick = True
        quick = backtest.Backtest(bt.args)
        self.assertLess(len(quick.tasks), len(bt.tasks) / 2)

    def test_router_prompt_lists_enabled_agents(self):
        msgs, choices = self.bt.router_messages({"prompt": "hi"})
        self.assertIn("gipsy", choices)
        self.assertNotIn("coyote", choices)  # off until the mini PC exists
        self.assertIn("John's latest message: hi", msgs[1]["content"])


class MarkingTests(unittest.TestCase):
    def setUp(self):
        self.bt = make()

    def test_tool_call_with_right_args_passes(self):
        msg = {"tool_calls": [{"function": {"name": "get_emas", "arguments": {"symbol": "AAPL", "periods": [20, 50]}}}]}
        r = self.bt.mark_tool(msg, {"tool": "get_emas", "args": {"symbol": "^(aapl|apple)$", "periods": "20.*50"}})
        self.assertTrue(r["pass"], r)

    def test_wrong_args_fail(self):
        msg = {"tool_calls": [{"function": {"name": "get_price", "arguments": '{"symbol": "AMD"}'}}]}
        r = self.bt.mark_tool(msg, {"tool": "get_price", "args": {"symbol": "^nvda$"}})
        self.assertFalse(r["pass"])
        self.assertEqual(r["bad_args"], ["symbol=AMD"])

    def test_no_tool_expected(self):
        self.assertTrue(self.bt.mark_tool({"content": "Hello!"}, {"tool": None})["pass"])
        msg = {"tool_calls": [{"function": {"name": "web_search", "arguments": {"query": "hi"}}}]}
        self.assertFalse(self.bt.mark_tool(msg, {"tool": None})["pass"])

    def test_text_rules(self):
        task = {"must_include": ["214"], "must_not": ["\\*\\*"], "max_words": 10}
        self.assertTrue(self.bt.mark_text("Room 214, Tuesdays at 1 PM.", task)["pass"])
        self.assertFalse(self.bt.mark_text("It's **room 214**.", task)["pass"])
        self.assertFalse(self.bt.mark_text("Room 214 " + "very " * 20, task)["pass"])
        self.assertTrue(self.bt.mark_text("<think>hmm</think>Room 214.", task)["pass"])

    def test_long_notes_hide_the_needle_in_the_middle(self):
        notes = self.bt.long_notes("NEEDLE", 300)["notes"]
        self.assertEqual(len(notes), 301)
        self.assertEqual(notes[150]["note"], "NEEDLE")
        self.assertGreater(len(json.dumps(notes)), 20000)  # several thousand tokens


class ScoringTests(unittest.TestCase):
    def test_fit_and_picks(self):
        rows = [
            {"model": "big", "gpu_pct": 100, "speed_tps": 15, "tasks": [
                {"agent": "striker", "pass": True}, {"agent": "striker", "pass": True},
                {"agent": "coyote", "pass": True}]},
            {"model": "small", "gpu_pct": 100, "speed_tps": 60, "tasks": [
                {"agent": "striker", "pass": True}, {"agent": "striker", "pass": False},
                {"agent": "coyote", "pass": True}]},
        ]
        table = backtest.score(rows, {"striker": 12, "coyote": 8}, ["striker", "coyote"])
        self.assertEqual(table["big"]["striker"]["fit"], 100.0)
        self.assertEqual(table["small"]["striker"]["accuracy"], 50)
        best = backtest.picks(table, ["striker", "coyote"], {"striker": ["big", "small"], "coyote": ["small"]})
        self.assertEqual(best, {"striker": "big", "coyote": "small"})  # big isn't a Coyote candidate

    def test_embed_prefixes(self):
        self.assertEqual(backtest.embed_prefixes("nomic-embed-text")[1], "search_query: ")
        self.assertEqual(backtest.embed_prefixes("all-minilm"), ("", ""))


if __name__ == "__main__":
    unittest.main()
