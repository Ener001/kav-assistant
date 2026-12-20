"""Work cut off by a restart goes on; without internet a model on this PC answers (here: a pretend one)."""
import asyncio
import json
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from kav import unfinished
from kav.config import load_config
from kav.llm import claude_code, local
from kav.tools import ToolRegistry, background


class Base(unittest.TestCase):
    def setUp(self):
        self.file = Path(tempfile.mkdtemp()) / "unfinished.json"
        for p in (mock.patch.object(unfinished, "FILE", self.file), mock.patch.object(unfinished, "closing", False)):
            p.start()
            self.addCleanup(p.stop)

    def kept(self) -> dict:
        return json.loads(self.file.read_text("utf-8")) if self.file.exists() else {}


class File(Base):
    def test_only_what_was_cut_off_comes_back(self):
        unfinished.keep("a", "mission", goal="one")
        unfinished.keep("a", "mission", did=["x"])
        unfinished.keep("b", "research", task="two")
        unfinished.over("b")
        unfinished.closing = True
        unfinished.over("a")                                                 # stopped because Kav closes: not over
        go, tell = unfinished.take()
        self.assertEqual([(e["goal"], e["did"]) for e in go], [("one", ["x"])])
        self.assertEqual((tell, unfinished.take()), ([], ([], [])))

    def test_not_for_ever_and_not_days_later(self):
        unfinished.keep("a", "mission", goal="crashes", tries=unfinished.MAX_TRIES)
        unfinished.keep("b", "mission", goal="old", started=time.time() - 3 * 86400)
        go, tell = unfinished.take()
        self.assertEqual((go, len(tell)), ([], 2))

    def test_kept_for_when_the_internet_is_back(self):
        unfinished.keep("later 1", "later", task="weather?")
        self.assertEqual(unfinished.take(), ([], []))                        # not "cut off"; still there
        self.assertEqual(unfinished.later(remove=True), ["weather?"])
        self.assertEqual(unfinished.later(), [])

    def test_a_broken_file_is_ignored(self):
        self.file.write_text('{"a": ', "utf-8")
        self.assertEqual(unfinished.take(), ([], []))


class Research(Base):
    def test_notes_survive_and_are_used(self):
        sent = []

        class Stream:
            def __init__(self, **kw):
                sent.append(kw["messages"][0]["content"])
                self.cut = len(sent) == 1

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                pass

            async def __aiter__(self):
                yield types.SimpleNamespace(type="content_block_stop", content_block=types.SimpleNamespace(
                    type="text", text="Flat A costs 900."))
                if self.cut:
                    await asyncio.sleep(60)

            async def get_final_message(self):
                return types.SimpleNamespace(stop_reason="end_turn", usage=types.SimpleNamespace(
                    input_tokens=1, output_tokens=1), content=[types.SimpleNamespace(type="text", text="Done\nSPOKEN: Done.")])
        fake = types.SimpleNamespace(AsyncAnthropic=lambda: types.SimpleNamespace(
            messages=types.SimpleNamespace(stream=lambda **kw: Stream(**kw))))
        ctx = types.SimpleNamespace(cfg=load_config(), extra={})
        self.addCleanup(background.TASKS.clear)

        async def first():
            background._start(ctx, "find a flat")
            await asyncio.sleep(0.05)
            unfinished.closing = True                                        # Kav closes: asyncio cancels what runs

        async def second():
            unfinished.closing = False
            (e,), _ = unfinished.take()
            background.TASKS.clear()
            background._start(ctx, e["task"], e["learn_as"], e["person"], resumed=e)
            await next(iter(background.TASKS.values()))["_task"]
        with mock.patch.object(background, "anthropic", fake), mock.patch("kav.usage.record"):
            asyncio.run(first())
            self.assertEqual(len(self.kept()), 1)
            asyncio.run(second())
        self.assertNotIn("Flat A", sent[0])
        self.assertIn("Flat A costs 900.", sent[1])
        self.assertEqual(self.kept(), {})


class MissionTest(Base):
    def test_goes_on_from_its_steps(self):
        from kav import agent
        prompts = []
        reg = ToolRegistry()
        reg.tool("browser_read", "", {"tab": {"type": "integer"}})(lambda ctx, tab=0: "price: 12 euro")
        cfg = load_config()
        cfg["safety"]["audit_log"] = False
        done = []
        orch = types.SimpleNamespace(cfg=cfg, lang=types.SimpleNamespace(stt_language="en"), agent_done=done.append,
                                     bus=types.SimpleNamespace(status=types.SimpleNamespace(emit=lambda *_a: None)),
                                     ctx=types.SimpleNamespace(extra={}, cfg=cfg, audit=types.SimpleNamespace(write=lambda **k: None)))

        async def work(self, system, prompt, registry):
            prompts.append(prompt)
            if len(prompts) == 1:
                await self._tool("update_plan", {"steps": ["look", "compare"], "current": 2}, reg)
                await self._tool("browser_read", {"tab": 3}, reg)
                await asyncio.sleep(60)
            await self._tool("finish", {"spoken": "ok", "report": "r"}, reg)

        async def start(resumed=None, close=False):
            m = agent.Mission(orch, "cheapest ticket", resumed=resumed)
            m.task = asyncio.create_task(m.run())
            await asyncio.sleep(0.05)
            if close:
                unfinished.closing = True
            else:
                await m.task
        with mock.patch.object(agent.Mission, "_run_api", work), mock.patch.object(agent, "REPORTS", self.file.parent), \
                mock.patch("kav.tools.registry", reg):
            asyncio.run(start(close=True))
            self.assertEqual(done, [])                                       # not announced as stopped
            unfinished.closing = False
            (e,), _ = unfinished.take()
            asyncio.run(start(e))
        self.assertIn("price: 12 euro", prompts[1])
        self.assertIn("look | compare", prompts[1])
        self.assertIn("never send, pay", prompts[1])
        self.assertEqual((len(done), self.kept()), (1, {}))


class Offline(Base):
    """The model's replies are scripted; what matters is that Kav acts on them, and never claims more."""

    def agent(self, *replies):
        reg = ToolRegistry()
        self.ran = []
        reg.tool("set_timer", "A timer", {"seconds": {"type": "integer"}}, ["seconds"])(
            lambda ctx, seconds: self.ran.append(seconds) or "set")
        reg.tool("run_powershell", "Run", {"command": {"type": "string"}}, ["command"], risk="confirm")(
            lambda ctx, command: self.ran.append(command) or "ran")
        reg.tool("weather", "The weather", {})(lambda ctx: "sun")
        a = local.LocalAgent(load_config(), types.SimpleNamespace(stt_language="en"), reg)
        self.asked, left = [], list(replies)

        async def chat(_c, _m, messages, form=None, on_text=None):
            self.asked.append((messages[-1]["content"], form))
            out = left.pop(0)
            if on_text:
                on_text(out)
            return out if isinstance(out, str) else json.dumps(out)

        async def ready():
            return "m"
        a._chat, a.ready = chat, ready
        return a

    def turn(self, a, text="hi", ok=True):
        self.confirmed = []

        async def confirm(t):
            self.confirmed.append(t)
            return ok
        cfg = load_config()
        cfg["safety"]["never_ask"] = True
        ctx = types.SimpleNamespace(extra={"mode": "private"}, cfg=cfg, confirm=confirm,
                                    audit=types.SimpleNamespace(write=lambda **k: None))
        cb = types.SimpleNamespace(on_text=lambda s: None, on_tool_start=lambda *x: None, on_tool_end=lambda *x: None)
        with mock.patch("kav.memory.facts", lambda: []):
            got = asyncio.run(a.run_turn([{"type": "text", "text": text}], ctx, cb))
        self.assertIsNone(ctx.extra.get("careful"))
        return got

    def test_picks_fills_runs_answers(self):
        a = self.agent({"tool": "set_timer"}, {"seconds": 60}, {"tool": "answer"}, "Timer set.")
        self.assertEqual(self.turn(a), "Timer set.")
        self.assertEqual(self.ran, [60])
        self.assertIn("set_timer", self.asked[-1][0])
        self.assertNotIn("weather", self.asked[0][1]["properties"]["tool"]["enum"])      # needs the internet

    def test_just_talk_claims_nothing(self):
        self.turn(self.agent({"tool": "answer"}, "Hello!"))
        self.assertIn("nothing was done", self.asked[-1][0])

    def test_risky_things_are_asked_even_with_never_ask(self):
        a = self.agent({"tool": "run_powershell"}, {"command": "del x"}, {"tool": "answer"}, "No.")
        self.turn(a, ok=False)
        self.assertEqual((len(self.confirmed), self.ran), (1, []))

    def test_does_not_go_in_circles(self):
        step = [{"tool": "set_timer"}, {"seconds": 5}]
        self.turn(self.agent(*step, *step, "Done."))
        self.assertEqual(self.ran, [5])

    def test_keeps_what_needs_the_internet(self):
        self.turn(self.agent({"tool": "when_online"}, {"task": "weather tomorrow"}, {"tool": "answer"}, "Later."))
        self.assertEqual(unfinished.later(), ["weather tomorrow"])

    def test_switching(self):
        cfg, used = load_config(), []

        class Fake:
            def __init__(self, name):
                self.name = name

            async def run_turn(self, *_a):
                used.append(self.name)
                return self.name

            def reset(self):
                pass
        sw = claude_code.SwitchableAgent(cfg, types.SimpleNamespace(stt_language="en"), ToolRegistry(), Fake("claude"))
        sw.local = Fake("local")
        net = {"on": True}

        async def online(*_a):
            return net["on"]

        async def go():
            with mock.patch.object(local, "online", online):
                await sw.run_turn([], None, None)
                net["on"], sw._seen_online = False, -1e9
                await sw.run_turn([], None, None)
                sw.offline_mode = "off"
                await sw.run_turn([], None, None)
                net["on"], sw.offline_mode = True, "always"
                await sw.run_turn([], None, None)
        asyncio.run(go())
        self.assertEqual(used, ["claude", "local", "claude", "local"])


if __name__ == "__main__":
    unittest.main()
