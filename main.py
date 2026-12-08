"""大肥鱼更像真人：回复前等一等并合并连发、发出前随手化、防口头禅复读、心情有惯性。只作用于主人私聊。"""
from __future__ import annotations

import asyncio
import json
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.event.filter import EventMessageType
from astrbot.api.message_components import Plain, Record
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, StarTools

from .examples import examples_hint
from .humanize_core import (BUSY_SYSTEM, Mood, Store, activity_from, busy_prompt, casualize, parse_busy, parse_mood,
                            repeat_hint, sleeping, trim_reply)

PLUGIN = "astrbot_plugin_dafeiyu_humanize"
MERGED = "_dafeiyu_humanize_merged"
ACK = "_dafeiyu_humanize_ack"
CST = timezone(timedelta(hours=8))
MERGEABLE = {"Plain", "Face", "At"}


def is_proactive(event) -> bool:
    return (type(event).__name__ == "ProactiveMessageEvent"
            or bool(event.get_extra("_dafeiyu_contact_reservation")))


class DafeiyuHumanize(Star):
    def __init__(self, context: Context, config: dict | None = None) -> None:
        super().__init__(context)
        self.config = config or {}
        self.store = Store(Path(StarTools.get_data_dir(PLUGIN)))
        self.rnd = random.Random()
        self.pending: dict[str, dict] = {}
        if not self.owner:
            logger.warning("[真人感] owner_qq 未填，插件不会作用于任何消息。")

    # ---------- 配置与身份 ----------
    def cfg(self, key, default):
        v = self.config.get(key, default)
        return default if v is None or v == "" else v

    @property
    def owner(self) -> str:
        return str(self.config.get("owner_qq", "") or "").strip()

    def is_owner(self, event: AstrMessageEvent) -> bool:
        umo = f"{self.cfg('adapter_id', 'dafeiyu_qq')}:FriendMessage:{self.owner}"
        return bool(self.owner) and event.unified_msg_origin == umo and str(event.get_sender_id()) == self.owner

    def mood(self) -> Mood:
        return Mood(self.store.data.get("mood"), float(self.cfg("mood_decay_minutes", 30)))

    def _save(self) -> None:
        try:
            self.store.save()
        except OSError as exc:
            logger.warning(f"[真人感] 状态保存失败: {type(exc).__name__}")

    # ---------- 1) 回复前等一等，期间连发的文字合并成一轮 ----------
    @filter.event_message_type(EventMessageType.PRIVATE_MESSAGE, priority=900)
    async def pace(self, event: AstrMessageEvent):
        # 900：在主动消息插件（999）登记“他回了”之后、普通聊天和指令之前
        if not self.is_owner(event) or is_proactive(event) or not self.cfg("delay_enabled", True):
            return
        text = (event.message_str or "").strip()
        if text.startswith("/"):
            return  # 指令不等
        now = time.time()
        umo = event.unified_msg_origin
        last_owner = float(self.store.data.get("last_owner", 0) or 0)
        self.store.data["last_owner"] = now
        self._save()
        kinds = {type(c).__name__ for c in (event.get_messages() or [])}
        mergeable = bool(text) and kinds <= MERGEABLE and "http" not in text
        pend = self.pending.get(umo)
        if pend and not pend["done"]:
            if mergeable:
                pend["extra"].append(text)
                event.stop_event()  # 这句并进她正在“看”的那一轮，一起回
                return
            await asyncio.sleep(max(0.0, pend["deadline"] - time.time()) + 1)
            return  # 图片、链接等不合并：等她“回来”后单独接
        last_reply = float(self.store.data.get("last_reply", 0) or 0)
        last = max(last_owner, last_reply)
        cold = not last or now - last > float(self.cfg("cold_after_minutes", 10)) * 60
        hot_rng = (float(self.cfg("hot_min_seconds", 2)), float(self.cfg("hot_max_seconds", 10)))
        cold_rng = (float(self.cfg("cold_min_seconds", 60)), float(self.cfg("cold_max_seconds", 360)))
        rng = cold_rng if cold else hot_rng
        # 先占位：查作息、发“先回一句”的这几秒里他再发的话也要并进来
        pend = {"deadline": now + max(rng), "extra": [], "done": False}
        self.pending[umo] = pend
        try:
            if cold and self.cfg("schedule_enabled", True):
                got = await self.busy_check(event, text)
                if got is not None:
                    busy, ack, activity = got
                    if busy and await self.send_ack(umo, ack):
                        event.set_extra(ACK, {"ack": ack, "activity": activity})
                    elif not busy:
                        rng = hot_rng  # 她空着：几秒就回
            wait = self.rnd.uniform(min(rng), max(rng))
            pend["deadline"] = now + wait
            await asyncio.sleep(max(0.0, now + wait - time.time()))
        finally:
            pend["done"] = True
            if self.pending.get(umo) is pend:
                self.pending.pop(umo, None)
        if pend["extra"]:
            event.set_extra(MERGED, list(pend["extra"]))

    @filter.on_llm_request(priority=8_000_000)
    async def merge_prompt(self, event: AstrMessageEvent, req: ProviderRequest):
        extra = event.get_extra(MERGED)
        if extra and self.is_owner(event):
            req.prompt = ((req.prompt or "").rstrip() + "\n" + "\n".join(extra)).strip()

    # ---------- 作息：她此刻在干嘛、忙不忙 ----------
    async def life_activity(self) -> str:
        now = datetime.now(CST)
        hm = (now.hour, now.minute)
        inst = None
        try:
            for md in self.context.get_all_stars() or []:
                if "life_scheduler" in str(getattr(md, "name", "") or ""):
                    inst = getattr(md, "star_cls", None)
                    break
        except Exception:
            inst = None
        if inst is not None and hasattr(inst, "get_life_context"):
            try:
                try:
                    data = await inst.get_life_context(allow_generate=False)
                except TypeError:
                    data = await inst.get_life_context()
                act = activity_from(data, hm)
                if act:
                    return act
            except Exception as exc:
                logger.warning(f"[真人感] 读生活日程失败: {type(exc).__name__}")
        try:  # 旧版没有接口时，直接读它存的日程文件
            base = Path(StarTools.get_data_dir(PLUGIN)).parent
            for f in base.glob("*life_scheduler*/schedule_data.json"):
                d = json.loads(f.read_text(encoding="utf-8"))
                entry = d.get(now.strftime("%Y-%m-%d")) if isinstance(d, dict) else None
                act = activity_from(entry, hm) if entry is not None else ""
                if act:
                    return act
        except Exception:
            pass
        return ""

    async def busy_check(self, event: AstrMessageEvent, text: str):
        """返回 (忙不忙, 先回的话, 在干嘛)；读不到作息或模型没按格式答就返回 None（按原来的冷启动等）。"""
        try:
            activity = await self.life_activity()
            if not activity:
                return None
            prov = self.context.get_using_provider(umo=event.unified_msg_origin)
            if prov is None:
                return None
            prompt = busy_prompt(datetime.now(CST).strftime("%H:%M"), activity, text)
            resp = await asyncio.wait_for(prov.text_chat(prompt=prompt, system_prompt=BUSY_SYSTEM, contexts=[]),
                                          float(self.cfg("busy_check_timeout", 15)))
            got = parse_busy(getattr(resp, "completion_text", "") or "")
            return None if got is None else (got[0], got[1], activity)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"[真人感] 忙闲判断失败: {type(exc).__name__}")
            return None

    async def send_ack(self, umo: str, ack: str) -> bool:
        try:
            await self.context.send_message(umo, MessageChain().message(casualize(ack, self.rnd, 0.0)))
        except Exception as exc:
            logger.warning(f"[真人感] 先回的那句没发出去: {type(exc).__name__}")
            return False
        self.store.add_reply(ack)
        self.store.data["last_reply"] = time.time()
        self._save()
        return True

    # ---------- 2) 每轮注入：手感示范 + 别再说的话 + 心情 ----------
    @filter.on_llm_request(priority=-50_000)
    async def inject(self, event: AstrMessageEvent, req: ProviderRequest):
        if not self.is_owner(event):
            return
        blocks = []
        ack = event.get_extra(ACK)
        if ack:
            note = (f"【刚才】你刚才在{ack['activity']}，已经先回了他一句「{ack['ack']}」，现在忙完回来了。"
                    "接着回他说的事，别再重复说自己在干嘛，可以顺口带一句刚才怎么样了。")
            if sleeping(ack["activity"]):
                note += "你是被他吵醒的，迷迷糊糊，话少一点、软一点。"
            blocks.append(note)
        if self.cfg("examples_enabled", True):
            blocks.append(examples_hint(self.rnd, int(self.cfg("examples_per_turn", 3))))
        if self.cfg("repeat_enabled", True):
            blocks.append(repeat_hint(self.store.replies(), window=int(self.cfg("repeat_window", 40)),
                                      min_count=int(self.cfg("repeat_min_count", 3))))
        if self.cfg("mood_enabled", True):
            blocks.append(self.mood().hint(time.time()))
        text = "\n\n".join(b for b in blocks if b)
        if text:
            req.system_prompt = (req.system_prompt or "") + "\n\n" + text

    # ---------- 3) 读心情标记并记账 ----------
    @filter.on_llm_response(priority=10_000_000)
    async def read_mood(self, event: AstrMessageEvent, resp: LLMResponse):
        if not self.is_owner(event):
            return
        raw = getattr(resp, "completion_text", "") or ""
        clean, mood, level = parse_mood(raw)
        if mood and self.cfg("mood_enabled", True):
            m = self.mood()
            m.update(mood, level, time.time())
            self.store.data["mood"] = m.to_dict()
            self._save()
        if clean != raw:  # 尽量不让标记进历史；改不动也没关系，发出前还会再删一次
            try:
                chain = getattr(getattr(resp, "result_chain", None), "chain", None)
                if chain:
                    for p in chain:
                        if isinstance(p, Plain):
                            p.text = parse_mood(p.text)[0]
                else:
                    resp.completion_text = clean
            except Exception:
                pass

    # ---------- 4) 发出前：先删标记（最早），最后随手化并记录（最晚） ----------
    @filter.on_decorating_result(priority=2_000_000)
    async def strip_tag(self, event: AstrMessageEvent):
        if not self.is_owner(event):
            return
        result = event.get_result()
        for p in getattr(result, "chain", None) or []:
            if isinstance(p, Plain) and p.text and "心情" in p.text:
                p.text = parse_mood(p.text)[0]

    @filter.on_decorating_result(priority=-1_000_000)
    async def finish(self, event: AstrMessageEvent):
        if not self.is_owner(event):
            return
        result = event.get_result()
        if result is None or not result.is_llm_result():
            return
        chain = getattr(result, "chain", None) or []
        if any(isinstance(p, Record) for p in chain):
            return  # 语音回复不改字
        proactive = is_proactive(event)
        texts = []
        for p in chain:
            if not isinstance(p, Plain) or not p.text:
                continue
            p.text = parse_mood(p.text)[0]
            if not proactive:
                p.text = trim_reply(p.text, event.message_str or "", int(self.cfg("trim_chars", 90)))
            texts.append(p.text)  # 记录随手化之前的原话，统计重复更准
            if self.cfg("casual_enabled", True):
                p.text = casualize(p.text, self.rnd, float(self.cfg("comma_to_space_chance", 0.35)))
        text = "\n".join(t for t in texts if t)
        if text:
            self.store.add_reply(text)
            self.store.data["last_reply"] = time.time()
            self._save()
