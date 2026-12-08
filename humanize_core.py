"""大肥鱼“更像真人”的纯逻辑部分：不依赖 AstrBot，便于单测。

- casualize: 发出前把标点改成手机随手打字的样子
- trim_reply: 闲聊时把过长的回复在句子边界截短
- repeated_phrases / repeat_hint: 统计她最近回复里翻来覆去的说法，提示这次别用
- Mood: 隐藏心情标记的解析、记账和随时间消退
- decide_wait: 回复前该等多久（隔了一阵 1–6 分钟，聊得正热几秒）
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import tempfile
import time
from collections import Counter
from pathlib import Path

# ---------------------------------------------------------------- 心情标记
MOODS = ("平常", "开心", "得意", "害羞", "醋", "气", "委屈", "困", "想他", "烦")
LEVEL_WORD = {1: "有一点", 2: "挺明显", 3: "很强烈"}
MOOD_TAG = re.compile(r"[【\[（(]\s*心情\s*[:：]\s*([^\s\d【】\[\]（）()]{1,4})\s*([0-3])?\s*[】\]）)]")


def parse_mood(text: str):
    """返回 (去掉标记后的正文, 心情 或 None, 强度 或 None)。只认最后一个合法标记。"""
    text = text or ""
    found = None
    for m in MOOD_TAG.finditer(text):
        if m.group(1) in MOODS:
            found = m
    mood = found.group(1) if found else None
    level = int(found.group(2)) if found and found.group(2) else (1 if found else None)
    clean = MOOD_TAG.sub("", text)
    clean = re.sub(r"[ \t]+\n", "\n", clean).strip()
    return clean, mood, level


class Mood:
    def __init__(self, data: dict | None = None, decay_minutes: float = 30):
        d = data or {}
        self.mood = d.get("mood", "平常") if d.get("mood") in MOODS else "平常"
        self.level = int(d.get("level", 0) or 0)
        self.since = float(d.get("since", 0) or 0)
        self.ts = float(d.get("ts", 0) or 0)
        self.decay = max(1.0, float(decay_minutes)) * 60

    def current(self, now: float):
        """(心情, 当前强度, 开始了多少分钟)。强度每 decay 分钟掉 1，掉到 0 就是平常。"""
        if self.mood == "平常" or self.level <= 0:
            return "平常", 0, 0
        level = self.level - int(max(0.0, now - self.ts) // self.decay)
        if level <= 0:
            return "平常", 0, 0
        return self.mood, min(level, 3), int(max(0.0, now - self.since) // 60)

    def update(self, mood: str | None, level: int | None, now: float) -> None:
        if not mood or mood not in MOODS:
            return
        level = 0 if level is None else max(0, min(3, int(level)))
        if mood == "平常" or level == 0:
            self.mood, self.level, self.since, self.ts = "平常", 0, now, now
            return
        cur, _, _ = self.current(now)
        if cur != mood:
            self.since = now
        self.mood, self.level, self.ts = mood, level, now

    def to_dict(self) -> dict:
        return {"mood": self.mood, "level": self.level, "since": self.since, "ts": self.ts}

    def hint(self, now: float) -> str:
        rule = ("【心情标记】每条回复的最末尾单独写一个心情标记，格式【心情：X 数字】，"
                "X 只从 " + "、".join(MOODS) + " 里挑，数字 0 到 3 表示有多强，比如【心情：醋 2】。"
                "这是给程序记账的，发出去前会删掉，他看不到，正文里别提它。")
        mood, level, mins = self.current(now)
        if mood == "平常":
            state = "你现在心情平常。"
        else:
            ago = "刚刚" if mins < 2 else f"大约{mins}分钟前"
            state = (f"你现在的心情：{mood}，{LEVEL_WORD[level]}（{ago}开始的）。"
                     "接着这个心情说话，别像什么都没发生过；他哄你、或者聊着聊着，可以慢慢淡下去，但不会一句话就清零。")
        return rule + state


# ---------------------------------------------------------------- 发出前的随手化
PROTECT = re.compile(r"(&&[^&\n]{0,40}&&|\[\[[^\]\n]{0,60}\]\]|【[^】\n]{0,40}】|https?://\S+|(?<!\S)/\S+)")
CJK = r"一-鿿"


def _casual_segment(seg: str, rnd: random.Random, comma_chance: float) -> str:
    # 单个句号：行尾删掉，句中换成空格（连打的。。。是情绪，保留）
    seg = re.sub(r"(?<!。)。(?!。)[ \t]*(?=\n|$)", "", seg)
    seg = re.sub(r"(?<!。)。(?!。)[ \t]*", " ", seg)
    # 叹号：连打的压成一个；一段里只留最后一个
    seg = re.sub(r"[！!]{2,}", "！", seg)
    marks = [m.start() for m in re.finditer(r"[！!]", seg)]
    for pos in reversed(marks[:-1]):
        nxt = seg[pos + 1: pos + 2]
        seg = seg[:pos] + (" " if nxt and nxt not in " \n" else "") + seg[pos + 1:]
    # 行尾的逗号删掉；中文之间的逗号有一部分换成空格
    seg = re.sub(r"[，,][ \t]*(?=\n|$)", "", seg)
    seg = re.sub(rf"(?<=[{CJK}])，(?=[{CJK}])",
                 lambda m: " " if rnd.random() < comma_chance else "，", seg)
    return seg


def casualize(text: str, rnd: random.Random | None = None, comma_chance: float = 0.35) -> str:
    """把回复改成手机上随手打的样子。标记、链接、指令原样保留。"""
    if not text:
        return text
    rnd = rnd or random.Random()
    parts = PROTECT.split(text)
    out = []
    for i, part in enumerate(parts):
        out.append(part if i % 2 else _casual_segment(part, rnd, comma_chance))
    s = "".join(out)
    s = re.sub(r"[ \t　]{2,}", " ", s)
    s = "\n".join(line.strip() for line in s.split("\n"))
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


SERIOUS = ("认真", "正经", "怎么办", "怎么弄", "怎么做", "怎么写", "为什么", "为啥", "帮我", "帮忙", "教我",
           "讲讲", "说说", "解释", "详细", "具体", "推荐", "翻译", "分析", "作业", "考试", "题", "难受",
           "不开心", "委屈", "哭", "烦死", "救命", "生病", "医院", "疼", "别闹")
SENT_END = re.compile(r"[。！？!?…~～]+[”’」』]?|\n+")


def trim_reply(reply: str, owner_msg: str, limit: int = 90) -> str:
    """闲聊时回复太长，就在 limit 字以内最后一个句子边界截住。正事、求助、带指令或链接的不截。"""
    if not reply or limit <= 0 or len(reply) <= limit:
        return reply
    msg = owner_msg or ""
    if not msg.strip() or len(msg) >= 30 or any(k in msg for k in SERIOUS):
        return reply
    if PROTECT.search(re.sub(r"&&[^&\n]{0,40}&&|\[\[[^\]\n]{0,60}\]\]|【[^】\n]{0,40}】", "", reply)):
        return reply  # 有链接或 /指令：多半是正事
    ends = [m.end() for m in SENT_END.finditer(reply) if m.end() <= limit]
    if not ends or ends[-1] < limit * 0.4:
        return reply  # 找不到合适的句子边界，宁可不截
    cut = ends[-1]
    kept, dropped = reply[:cut].rstrip(), reply[cut:]
    tokens = re.findall(r"&&[^&\n]{0,40}&&|\[\[[^\]\n]{0,60}\]\]|【[^】\n]{0,40}】", dropped)
    return kept + "".join(tokens)


# ---------------------------------------------------------------- 防重复
_COMMON = set("的了是我你他她它们在不有这那就也都还吗吧呢啊呀嘛哦么一个什么怎没得着过要会能去来说看想到对好")
MARKERS = re.compile(r"&&[^&\n]{0,40}&&|\[\[[^\]\n]{0,60}\]\]|【[^】\n]{0,40}】")


CHUNK = re.compile(r"[。！？!?…~～\n\s]+")


def norm(text: str) -> str:
    return re.sub(rf"[^{CJK}A-Za-z0-9]", "", MARKERS.sub("", text or "")).lower()


def _boring(gram: str) -> bool:
    return len(set(gram)) == 1 or all(ch in _COMMON for ch in gram) or gram.startswith("哈哈")


def repeated_phrases(replies: list[str], window: int = 40, min_count: int = 3,
                     max_items: int = 10, min_len: int = 4, max_len: int = 10) -> list[str]:
    """最近 window 条回复里，至少出现在 min_count 条里的说法（长的优先，去掉被包含的短的）。"""
    # 按句子切开再统计，免得把两句话的尾巴和开头拼成一个“说法”
    docs = [[norm(x) for x in CHUNK.split(MARKERS.sub("", r or ""))] for r in replies[-window:]]
    docs = [[x for x in d if x] for d in docs]
    counts: dict[str, int] = {}
    for n in range(max_len, min_len - 1, -1):
        c = Counter()
        for d in docs:
            c.update({x[i:i + n] for x in d for i in range(len(x) - n + 1)})
        for g, k in c.items():
            if k >= min_count and not _boring(g):
                counts[g] = k
    chosen: list[tuple[str, int]] = []
    for g, k in sorted(counts.items(), key=lambda x: (-len(x[0]), -x[1], x[0])):
        if any(g in s for s, sk in chosen if k < sk + 2):
            continue  # 只是更长那句的一部分
        chosen = [(s, sk) for s, sk in chosen if not (s in g)]
        chosen.append((g, k))
    chosen.sort(key=lambda x: (-x[1], -len(x[0])))
    return [g for g, _ in chosen[:max_items]]


OPENER_SINGLE = set("哼切啧嗯哦诶欸啊哎呵噗喂")


def repeated_openers(replies: list[str], window: int = 15) -> list[str]:
    docs = [norm(r) for r in replies[-window:]]
    docs = [d for d in docs if d]
    out = []
    two = Counter(d[:2] for d in docs if len(d) >= 2 and not d.startswith("哈哈"))
    out += [g for g, k in two.most_common(3) if k >= 4]
    one = Counter(d[0] for d in docs if d[0] in OPENER_SINGLE)
    out += [g for g, k in one.most_common(2) if k >= 4 and not any(o.startswith(g) for o in out)]
    return out


def question_heavy(replies: list[str], window: int = 10, ratio: float = 0.6) -> bool:
    tail = [r.strip() for r in replies[-window:] if r and r.strip()]
    tail = [MARKERS.sub("", r).strip() for r in tail]
    tail = [r for r in tail if r]
    if len(tail) < 5:
        return False
    return sum(r.endswith(("？", "?")) for r in tail) / len(tail) >= ratio


def repeat_hint(replies: list[str], window: int = 40, min_count: int = 3) -> str:
    phrases = repeated_phrases(replies, window=window, min_count=min_count)
    openers = repeated_openers(replies)
    parts = []
    if phrases:
        parts.append("这些说法你最近翻来覆去地用，这次一个都别用，也别只改一两个字硬凑："
                     + "".join(f"「{p}」" for p in phrases) + "。")
    if openers:
        parts.append("开头也别再用" + "".join(f"「{o}」" for o in openers) + "。")
    if question_heavy(replies):
        parts.append("你最近老拿问句收尾，这次用吐槽、感叹或者陈述收住，别再反问他。")
    return ("【最近说太多次了】" + "".join(parts)) if parts else ""


# ---------------------------------------------------------------- 回复前等多久
def decide_wait(now: float, last_owner: float, last_reply: float, rnd: random.Random,
                cold_after: float = 600, cold: tuple[float, float] = (60, 360),
                hot: tuple[float, float] = (2, 10)) -> float:
    """隔了 cold_after 秒以上没来往：冷启动，随机等 cold 区间；正在来回聊：随机等 hot 区间。"""
    last = max(last_owner or 0, last_reply or 0)
    lo, hi = cold if (not last or now - last > cold_after) else hot
    lo, hi = max(0.0, float(lo)), max(0.0, float(hi))
    return rnd.uniform(min(lo, hi), max(lo, hi))


# ---------------------------------------------------------------- 存储
class Store:
    MAX_REPLIES = 80

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "state.json"
        self.data = self._load()

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d.setdefault("replies", [])
                return d
        except (OSError, ValueError):
            pass
        return {"replies": [], "mood": {}, "last_owner": 0, "last_reply": 0}

    def save(self) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def replies(self) -> list[str]:
        return [r.get("text", "") for r in self.data.get("replies", []) if isinstance(r, dict)]

    def add_reply(self, text: str, now: float | None = None) -> None:
        text = MARKERS.sub("", text or "").strip()
        if not text:
            return
        rs = self.data.setdefault("replies", [])
        rs.append({"t": now or time.time(), "text": text[:400]})
        del rs[:-self.MAX_REPLIES]


# ---------------------------------------------------------------- 作息：她此刻在干嘛、忙不忙
TIMED = re.compile(r"(?<!\d)([01]?\d|2[0-3])\s*[:：]\s*([0-5]\d)(?!\d)")


def pick_current(schedule: str, now_hm: tuple[int, int]) -> str:
    """从带时间点的日程文字里挑“现在或最近开始的那一项”。没有时间点就返回开头一段让模型自己看。"""
    items = []
    for line in re.split(r"[\n；;]+", schedule or ""):
        m = TIMED.search(line)
        if m:
            items.append(((int(m.group(1)), int(m.group(2))), line.strip(" -*·•\t")))
    if not items:
        return (schedule or "").strip()[:300]
    items.sort(key=lambda x: x[0])
    past = [line for t, line in items if t <= tuple(now_hm)]
    return (past[-1] if past else items[-1][1])[:160]  # 凌晨还没到第一项：算前一天最后一项


def activity_from(data, now_hm: tuple[int, int]) -> str:
    """兼容生活日程插件的几种返回：current_activity（字符串或字典）、schedule（文字或列表）。"""
    if isinstance(data, str):
        return pick_current(data, now_hm)
    if not isinstance(data, dict):
        return ""
    cur = data.get("current_activity")
    if isinstance(cur, dict):
        cur = " ".join(str(v) for v in cur.values() if isinstance(v, (str, int, float)) and str(v).strip())
    if isinstance(cur, str) and cur.strip():
        return cur.strip()[:160]
    sched = data.get("schedule")
    if isinstance(sched, list):
        lines = []
        for it in sched:
            if isinstance(it, dict):
                lines.append(" ".join(str(v) for v in it.values() if isinstance(v, (str, int, float))))
            else:
                lines.append(str(it))
        sched = "\n".join(lines)
    if isinstance(sched, str) and sched.strip():
        return pick_current(sched, now_hm)
    return ""


BUSY_SYSTEM = "你是大肥鱼，二十岁的女生，嘴硬傲娇爱吐槽，正在用手机 QQ 跟他聊天。只按要求的格式输出，不解释。"


def busy_prompt(now_text: str, activity: str, msg: str) -> str:
    return (f"现在是{now_text}。按你今天的日程，你这会儿在：{activity}\n"
            f"他刚发来：{(msg or '（一张图或表情）')[:200]}\n\n"
            "判断你此刻能不能马上跟他聊：\n"
            "- 正在做抽不开身的事（打游戏、洗澡、上课、开会、做饭、运动、出门在路上、睡觉这类），只输出一行：忙|你先回他的一句话\n"
            "  这句话只说你在干嘛、等会儿再好好聊，十五个字以内，口语，不用句号，不回答他说的内容，不提问。"
            "在睡觉就写被吵醒、迷迷糊糊的话。\n"
            "- 手机就在手边、有空，只输出：闲")


def parse_busy(text: str):
    """返回 (True, 先回的话) / (False, "") / None（看不懂）。"""
    t = (text or "").strip().strip("`").strip()
    if not t:
        return None
    first = t.splitlines()[0].strip()
    if first.startswith("闲"):
        return False, ""
    if first.startswith("忙"):
        ack = re.split(r"[|｜:：]", first, maxsplit=1)
        ack = ack[1].strip() if len(ack) > 1 else ""
        ack = MOOD_TAG.sub("", ack).strip().strip("「」“”\"'")
        if not ack or len(ack) > 40:
            return None
        return True, ack
    return None


def sleeping(activity: str) -> bool:
    return any(k in (activity or "") for k in ("睡觉", "入睡", "睡着", "熟睡", "补觉", "午睡", "睡眠", "梦"))
