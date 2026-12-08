import random, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from examples import POOL, examples_hint
from humanize_core import (Mood, Store, activity_from, casualize, decide_wait, parse_busy, parse_mood, pick_current,
                           question_heavy, repeat_hint, repeated_openers, repeated_phrases, sleeping, trim_reply)


class Casual(unittest.TestCase):
    def setUp(self):
        self.r = random.Random(0)

    def test_periods(self):
        self.assertEqual(casualize("好啊。", self.r), "好啊")
        self.assertEqual(casualize("知道了。你快睡吧。", self.r, 0), "知道了 你快睡吧")
        self.assertEqual(casualize("我……无语。。。", self.r), "我……无语。。。")
        self.assertEqual(casualize("第一行。\n第二行。", self.r), "第一行\n第二行")

    def test_exclaim_and_comma(self):
        self.assertEqual(casualize("卧槽！！！真的假的！", self.r, 0), "卧槽 真的假的！")
        self.assertEqual(casualize("行吧，", self.r, 0), "行吧")
        self.assertEqual(casualize("你说，我听着", random.Random(0), 1.0), "你说 我听着")
        self.assertEqual(casualize("你说，我听着", random.Random(0), 0.0), "你说，我听着")

    def test_protected_tokens(self):
        s = "去看看这个。https://v.douyin.com/abc。/改稿 3 新正文。&&偏好图:a1&&"
        out = casualize(s, self.r, 0)
        self.assertIn("https://v.douyin.com/abc。", out)
        self.assertIn("/改稿", out)
        self.assertIn("&&偏好图:a1&&", out)
        self.assertNotIn("这个。", out)


class Trim(unittest.TestCase):
    long = "哈哈哈你也太好笑了吧。我跟你说我今天也遇到一个奇葩，排队的时候插队还理直气壮。我当场就怼回去了。后来他灰溜溜走了。然后我买完东西回家路上又看到一只小猫特别可爱。我蹲着看了好久。"

    def test_trims_casual(self):
        out = trim_reply(self.long, "哈哈哈", 60)
        self.assertLessEqual(len(out), 60)
        self.assertTrue(out.endswith("。"))

    def test_keeps_serious_or_short(self):
        self.assertEqual(trim_reply(self.long, "认真问你个事", 60), self.long)
        self.assertEqual(trim_reply(self.long, "这题怎么做", 60), self.long)
        self.assertEqual(trim_reply("短的", "哈", 60), "短的")
        self.assertEqual(trim_reply(self.long, "", 60), self.long)
        cmd = self.long + "你发 /改稿 3 新正文 就行"
        self.assertEqual(trim_reply(cmd, "哈", 60), cmd)

    def test_keeps_trailing_markers(self):
        s = self.long + "&&开心&&"
        out = trim_reply(s, "哈哈", 60)
        self.assertTrue(out.endswith("&&开心&&"))

    def test_no_boundary_no_cut(self):
        s = "一" * 200
        self.assertEqual(trim_reply(s, "哈", 60), s)


class MoodTag(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_mood("哦 那你找她去\n【心情：醋 2】"), ("哦 那你找她去", "醋", 2))
        self.assertEqual(parse_mood("好【心情:开心3】")[1:], ("开心", 3))
        self.assertEqual(parse_mood("好(心情：困)")[1:], ("困", 1))
        self.assertEqual(parse_mood("我心情不好")[1:], (None, None))
        clean, mood, _ = parse_mood("好【心情：乱写 2】")
        self.assertIsNone(mood)
        self.assertEqual(clean, "好")

    def test_decay_and_inertia(self):
        m = Mood(decay_minutes=30)
        m.update("醋", 3, 0)
        self.assertEqual(m.current(0)[:2], ("醋", 3))
        self.assertEqual(m.current(31 * 60)[:2], ("醋", 2))
        self.assertEqual(m.current(95 * 60)[:2], ("平常", 0))
        m.update("醋", 2, 600)
        self.assertEqual(m.current(1200)[2], 20)  # 还是同一阵醋，从 0 秒开始算
        m.update("开心", 1, 1300)
        self.assertEqual(m.current(1300)[2], 0)
        m.update("平常", 0, 1400)
        self.assertEqual(m.current(1400)[:2], ("平常", 0))
        self.assertIn("醋", Mood({"mood": "醋", "level": 2, "since": 0, "ts": 0}).hint(60))
        self.assertIn("心情平常", Mood().hint(0))
        self.assertEqual(Mood({"mood": "瞎写", "level": 9}).current(0)[0], "平常")


class Repeat(unittest.TestCase):
    def test_phrases(self):
        rs = ["土怎么了管用就行 你懂啥", "哼 土怎么了管用就行", "今天好冷", "土怎么了，管用就行！", "随便"]
        got = repeated_phrases(rs, min_count=3)
        self.assertIn("土怎么了管用就行", got)
        self.assertFalse(any(g != "土怎么了管用就行" and g in "土怎么了管用就行" for g in got))

    def test_ignores_common_and_laughs(self):
        rs = ["哈哈哈哈哈哈", "哈哈哈哈哈", "哈哈哈哈哈哈哈", "你是不是傻", "你是不是", "你是不是啊"]
        self.assertEqual(repeated_phrases(rs, min_count=3), [])

    def test_openers_and_questions(self):
        rs = ["哼 才不是", "哼 你说呢", "哼 不理你", "哼 走开", "哼 行吧", "好的"]
        self.assertIn("哼", repeated_openers(rs))
        qs = ["你干嘛？", "然后呢？", "真的吗？", "好", "谁啊？", "几点了？"]
        self.assertTrue(question_heavy(qs))
        hint = repeat_hint(rs + qs)
        self.assertIn("「哼」", hint)
        self.assertEqual(repeat_hint([]), "")


class Wait(unittest.TestCase):
    def test_cold_and_hot(self):
        r = random.Random(1)
        cold = [decide_wait(10_000, 0, 0, r) for _ in range(50)]
        self.assertTrue(all(60 <= w <= 360 for w in cold))
        hot = [decide_wait(10_000, 9_900, 9_950, r) for _ in range(50)]
        self.assertTrue(all(2 <= w <= 10 for w in hot))
        self.assertTrue(60 <= decide_wait(10_000, 9_000, 9_100, r) <= 360)  # 900 秒没来往 → 冷


class Life(unittest.TestCase):
    S = "07:30 起床洗漱\n09:00-11:30 上课\n12:00 食堂吃饭\n14:00 回宿舍打两把排位\n19:00 洗澡\n23:30 睡觉"

    def test_pick_current(self):
        self.assertEqual(pick_current(self.S, (14, 40)), "14:00 回宿舍打两把排位")
        self.assertEqual(pick_current(self.S, (2, 0)), "23:30 睡觉")  # 凌晨算前一天最后一项
        self.assertEqual(pick_current("今天宅家", (1, 1)), "今天宅家")

    def test_activity_from(self):
        self.assertEqual(activity_from({"current_activity": "在打排位", "schedule": self.S}, (9, 0)), "在打排位")
        self.assertEqual(activity_from({"schedule": self.S}, (19, 5)), "19:00 洗澡")
        sched = [{"time": "10:00", "activity": "逛街"}, {"time": "15:00", "activity": "看电影"}]
        self.assertEqual(activity_from({"schedule": sched}, (16, 0)), "15:00 看电影")
        self.assertEqual(activity_from({"current_activity": {"time": "20:00", "activity": "追剧"}}, (20, 1)), "20:00 追剧")
        self.assertEqual(activity_from(None, (1, 1)), "")
        self.assertEqual(activity_from({}, (1, 1)), "")

    def test_parse_busy(self):
        self.assertEqual(parse_busy("忙|在打排位 等我这把"), (True, "在打排位 等我这把"))
        self.assertEqual(parse_busy("忙｜「洗澡呢 等会」【心情：开心 1】"), (True, "洗澡呢 等会"))
        self.assertEqual(parse_busy("闲"), (False, ""))
        self.assertIsNone(parse_busy("我在打游戏呢"))
        self.assertIsNone(parse_busy("忙|"))
        self.assertIsNone(parse_busy(""))
        self.assertTrue(sleeping("23:30 关灯睡觉"))
        self.assertFalse(sleeping("19:00 洗澡"))


class StoreAndExamples(unittest.TestCase):
    def test_store_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(Path(d))
            for i in range(100):
                s.add_reply(f"第{i}句&&开心&&")
            s.add_reply("   ")
            s.save()
            s2 = Store(Path(d))
            self.assertEqual(len(s2.replies()), Store.MAX_REPLIES)
            self.assertEqual(s2.replies()[-1], "第99句")
            (Path(d) / "state.json").write_text("坏的", encoding="utf-8")
            self.assertEqual(Store(Path(d)).replies(), [])

    def test_examples_clean(self):
        for him, her in POOL:
            self.assertNotIn("。", her)
            self.assertNotRegex(her, r"[（(]")
        h = examples_hint(random.Random(3), 3)
        self.assertEqual(h.count("他："), 3)
        self.assertEqual(examples_hint(random.Random(3), 0), "")


if __name__ == "__main__":
    unittest.main()
