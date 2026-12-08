"""插件流程测试。哥哥电脑上用真 AstrBot（REQUIRE_ASTRBOT=1, PYTHONPATH=<core>）；本机没有时用 tests/stub 替身。"""
import asyncio, importlib, os, sys, tempfile, types, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
try:
    import astrbot.api  # noqa: F401
    REAL = True
except Exception:
    if os.environ.get("REQUIRE_ASTRBOT"):
        raise
    sys.path.insert(0, str(Path(__file__).resolve().parent / "stub"))
    REAL = False

from astrbot.api.message_components import Plain, Record  # noqa: E402
from astrbot.api.star import StarTools  # noqa: E402

OWNER = "10001"
UMO = f"dafeiyu_qq:FriendMessage:{OWNER}"


class FakeEvent:
    def __init__(self, text, umo=UMO, sender=OWNER, parts=None):
        self.message_str, self.unified_msg_origin, self._sender = text, umo, sender
        self._parts = parts if parts is not None else [Plain(text)]
        self._extra, self.stopped, self._result = {}, False, None

    def get_sender_id(self): return self._sender
    def get_messages(self): return self._parts
    def get_extra(self, k, default=None): return self._extra.get(k, default)
    def set_extra(self, k, v): self._extra[k] = v
    def stop_event(self): self.stopped = True
    def get_result(self): return self._result


class ProactiveMessageEvent(FakeEvent):
    pass


class FakeLife:
    def __init__(self, data=None, boom=False):
        self.data, self.boom = data, boom

    async def get_life_context(self, *, allow_generate=True):
        if self.boom:
            raise RuntimeError("x")
        return self.data


class FakeProvider:
    def __init__(self, text="", boom=False):
        self.text, self.boom, self.calls = text, boom, []

    async def text_chat(self, **kw):
        self.calls.append(kw)
        if self.boom:
            raise RuntimeError("x")
        return types.SimpleNamespace(completion_text=self.text)


class FakeContext:
    def __init__(self, life=None, provider=None):
        self.life, self.provider, self.sent = life, provider, []

    def get_all_stars(self):
        return [types.SimpleNamespace(name="astrbot_plugin_life_scheduler", star_cls=self.life)] if self.life else []

    def get_using_provider(self, umo=None):
        return self.provider

    async def send_message(self, umo, chain):
        self.sent.append((umo, "".join(getattr(p, "text", "") for p in chain.chain)))
        return True


class FakeResult:
    def __init__(self, *texts, llm=True):
        self.chain = [Plain(t) for t in texts]
        self.llm = llm

    def is_llm_result(self): return self.llm


def run(coro):
    return asyncio.run(coro)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        sys.path.insert(0, str(ROOT.parent))
        self.patch = mock.patch.object(StarTools, "get_data_dir", return_value=Path(self.tmp.name))
        self.patch.start()
        self.mod = importlib.import_module(f"{ROOT.name}.main")
        self.cfg = {"owner_qq": OWNER, "adapter_id": "dafeiyu_qq", "cold_min_seconds": 0.3, "cold_max_seconds": 0.3,
                    "hot_min_seconds": 0.01, "hot_max_seconds": 0.02, "comma_to_space_chance": 0}
        self.p = self.mod.DafeiyuHumanize(types.SimpleNamespace(), self.cfg)

    def plugin_with(self, ctx):
        return self.mod.DafeiyuHumanize(ctx, self.cfg)


class Flow(Base):

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_not_owner_untouched(self):
        e = FakeEvent("在吗", umo="dafeiyu_qq:FriendMessage:999", sender="999")
        run(self.p.pace(e))
        self.assertFalse(e.stopped)
        req = types.SimpleNamespace(prompt="在吗", system_prompt="人设")
        run(self.p.inject(e, req))
        self.assertEqual(req.system_prompt, "人设")

    def test_wait_and_merge(self):
        async def scene():
            first, second = FakeEvent("在吗"), FakeEvent("我有个事跟你说")
            pic = FakeEvent("", parts=[types.SimpleNamespace()])
            t = asyncio.create_task(self.p.pace(first))
            await asyncio.sleep(0.05)
            await self.p.pace(second)
            self.assertTrue(second.stopped)
            self.assertFalse(t.done())  # 冷启动还在等
            await t
            self.assertFalse(first.stopped)
            req = types.SimpleNamespace(prompt="在吗", system_prompt="")
            await self.p.merge_prompt(first, req)
            self.assertEqual(req.prompt, "在吗\n我有个事跟你说")
            # 图片等不合并，也不截停
            await self.p.pace(pic)
            self.assertFalse(pic.stopped)
        run(scene())

    def test_commands_and_proactive_not_delayed(self):
        async def scene():
            loop = asyncio.get_running_loop(); t0 = loop.time()
            await self.p.pace(FakeEvent("/日记"))
            await self.p.pace(ProactiveMessageEvent(""))
            self.assertLess(loop.time() - t0, 0.1)
        run(scene())

    def test_inject_mood_and_finish(self):
        e = FakeEvent("你今天跟谁聊天了")
        req = types.SimpleNamespace(prompt=e.message_str, system_prompt="人设")
        run(self.p.inject(e, req))
        self.assertIn("【说话手感参考】", req.system_prompt)
        self.assertIn("【心情标记】", req.system_prompt)
        resp = types.SimpleNamespace(completion_text="哦。那你去找她聊啊。\n【心情：醋 2】", result_chain=None)
        run(self.p.read_mood(e, resp))
        self.assertEqual(resp.completion_text, "哦。那你去找她聊啊。")
        self.assertEqual(self.p.store.data["mood"]["mood"], "醋")
        e._result = FakeResult("哦。那你去找她聊啊。【心情：醋 2】")
        run(self.p.strip_tag(e))
        run(self.p.finish(e))
        self.assertEqual(e._result.chain[0].text, "哦 那你去找她聊啊")
        self.assertEqual(self.p.store.replies()[-1], "哦。那你去找她聊啊。")
        req2 = types.SimpleNamespace(prompt="", system_prompt="")
        run(self.p.inject(e, req2))
        self.assertIn("你现在的心情：醋", req2.system_prompt)

    def test_voice_and_non_llm_untouched(self):
        e = FakeEvent("说句话")
        e._result = FakeResult("好的。")
        e._result.chain.append(Record(file="x.wav", text="好的。") if not REAL else Record.fromFileSystem("x.wav"))
        run(self.p.finish(e))
        self.assertEqual(e._result.chain[0].text, "好的。")
        e2 = FakeEvent("/日记")
        e2._result = FakeResult("日记如下。", llm=False)
        run(self.p.finish(e2))
        self.assertEqual(e2._result.chain[0].text, "日记如下。")

    def test_repeat_hint_after_repeats(self):
        for i in range(4):
            e = FakeEvent("哈哈")
            e._result = FakeResult(f"土怎么了，管用就行！第{i}次")
            run(self.p.finish(e))
        req = types.SimpleNamespace(prompt="", system_prompt="")
        run(self.p.inject(FakeEvent("哈"), req))
        self.assertIn("「土怎么了管用就行」", req.system_prompt)


class Schedule(Base):
    def timed(self, p, ev):
        async def go():
            loop = asyncio.get_running_loop(); t0 = loop.time()
            await p.pace(ev)
            return loop.time() - t0
        return run(go())

    def test_busy_sends_ack_then_waits(self):
        ctx = FakeContext(FakeLife({"current_activity": "14:00 回宿舍打两把排位"}), FakeProvider("忙|在打排位。等我这把"))
        p = self.plugin_with(ctx)
        ev = FakeEvent("在干嘛")
        took = self.timed(p, ev)
        self.assertGreaterEqual(took, 0.25)  # 冷启动的等待
        self.assertEqual(ctx.sent, [(UMO, "在打排位 等我这把")])
        self.assertEqual(ev.get_extra(self.mod.ACK)["ack"], "在打排位。等我这把")
        req = types.SimpleNamespace(prompt="在干嘛", system_prompt="")
        run(p.inject(ev, req))
        self.assertIn("【刚才】你刚才在14:00 回宿舍打两把排位", req.system_prompt)
        self.assertIn("打两把排位", ctx.provider.calls[0]["prompt"])

    def test_sleeping_note(self):
        ctx = FakeContext(FakeLife({"current_activity": "23:30 关灯睡觉"}), FakeProvider("忙|嗯…被你吵醒了"))
        p = self.plugin_with(ctx)
        ev = FakeEvent("睡了吗")
        self.timed(p, ev)
        req = types.SimpleNamespace(prompt="", system_prompt="")
        run(p.inject(ev, req))
        self.assertIn("被他吵醒", req.system_prompt)

    def test_free_replies_fast(self):
        ctx = FakeContext(FakeLife({"current_activity": "躺床上刷手机"}), FakeProvider("闲"))
        p = self.plugin_with(ctx)
        ev = FakeEvent("在吗")
        self.assertLess(self.timed(p, ev), 0.2)
        self.assertEqual(ctx.sent, [])
        self.assertIsNone(ev.get_extra(self.mod.ACK))

    def test_fallbacks_keep_old_behaviour(self):
        for ctx in (FakeContext(FakeLife(boom=True), FakeProvider("忙|x")),
                    FakeContext(FakeLife({"current_activity": "打游戏"}), FakeProvider(boom=True)),
                    FakeContext(FakeLife({"current_activity": "打游戏"}), FakeProvider("我在打游戏呢")),
                    FakeContext(None, None)):
            p = self.plugin_with(ctx)
            p.store.data["last_owner"] = p.store.data["last_reply"] = 0  # 每种情况都从“隔了一阵”开始
            ev = FakeEvent("在吗")
            self.assertGreaterEqual(self.timed(p, ev), 0.25)
            self.assertEqual(ctx.sent, [])


if __name__ == "__main__":
    unittest.main()
