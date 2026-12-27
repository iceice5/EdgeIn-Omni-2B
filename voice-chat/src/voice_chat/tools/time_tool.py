"""Time tool: get_time(timezone) using Python stdlib zoneinfo."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .bridge import ToolBridge, ToolContext, ToolSpec

_TIME_INTENT = re.compile(
    r"(几点|什么时间|现在时间|当前时间|时间是多少|几号|星期几|周几|今天日期|今天几号|"
    r"what time|current time|time in|what day|what date|today's date)",
    re.IGNORECASE,
)

TIME_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "timezone": {
            "type": "string",
            "description": "IANA 时区名（如 Asia/Shanghai、America/New_York）或城市名（北京/上海/东京/伦敦/纽约）",
        }
    },
    "required": ["timezone"],
}

_CITY_TZ = {
    "北京": "Asia/Shanghai", "上海": "Asia/Shanghai", "深圳": "Asia/Shanghai",
    "广州": "Asia/Shanghai", "中国": "Asia/Shanghai", "香港": "Asia/Hong_Kong",
    "台北": "Asia/Taipei", "东京": "Asia/Tokyo", "日本": "Asia/Tokyo",
    "首尔": "Asia/Seoul", "新加坡": "Asia/Singapore", "伦敦": "Europe/London",
    "巴黎": "Europe/Paris", "柏林": "Europe/Berlin", "莫斯科": "Europe/Moscow",
    "纽约": "America/New_York", "华盛顿": "America/New_York", "洛杉矶": "America/Los_Angeles",
    "旧金山": "America/Los_Angeles", "芝加哥": "America/Chicago", "悉尼": "Australia/Sydney",
    "迪拜": "Asia/Dubai", "utc": "UTC", "gmt": "UTC",
    "beijing": "Asia/Shanghai", "shanghai": "Asia/Shanghai", "tokyo": "Asia/Tokyo",
    "london": "Europe/London", "paris": "Europe/Paris", "new york": "America/New_York",
    "los angeles": "America/Los_Angeles", "sydney": "Australia/Sydney",
}

_WEEKDAY_ZH = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
_WEEKDAY_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

_ZH_STOP = [
    "请问", "帮我查一下", "帮我查", "帮我看看", "帮我", "查一下", "查询",
    "我想知道", "告诉我", "现在", "当前", "今天", "这边", "那里",
    "现在几点", "现在几点了", "几点了", "几点", "什么时间", "时间是多少",
    "现在时间", "当前时间", "今天日期", "今天几号", "几号", "星期几", "周几", "时间",
    "的", "吗", "呢", "啊", "呀", "是", "啦", "吧", "哦", "嘛", "呐", "了", "哈",
]


def is_time_query(text: str) -> bool:
    return bool(_TIME_INTENT.search(text or ""))


def extract_timezone(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return "Asia/Shanghai"
    low = s.lower()
    # Explicit IANA zone like Asia/Shanghai
    m = re.search(r"\b([A-Za-z]+/[A-Za-z_]+)\b", s)
    if m:
        return m.group(1)
    # English city after "in"
    m = re.search(r"\b(?:time|date|day)[^A-Za-z0-9]*\b(?:in|at|for)\s+([A-Za-z][A-Za-z .'-]{1,28})", s, re.IGNORECASE)
    if m:
        cand = m.group(1).strip().rstrip("?.!,")
        return _CITY_TZ.get(cand.lower(), cand)
    # Known city anywhere
    for key, tz in _CITY_TZ.items():
        if key in low:
            return tz
    # Chinese: strip question words, remaining city name
    t = re.sub(r"[\s，。！？、,.!?：:；;\"'“”‘’]", "", s)
    for w in _ZH_STOP:
        t = t.replace(w, "")
    t = t.strip()
    if t:
        mapped = _CITY_TZ.get(t.lower(), t)
        try:
            ZoneInfo(mapped)
            return mapped
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return "Asia/Shanghai"


def resolve_timezone(name: str) -> ZoneInfo:
    name = (name or "").strip() or "Asia/Shanghai"
    tz_name = _CITY_TZ.get(name.lower(), name)
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        # Try case-insensitive IANA lookup
        for cand in ("Asia/Shanghai", "UTC"):
            if tz_name.lower() == cand.lower():
                return ZoneInfo(cand)
        raise LookupError(f"未找到时区: {name}")


async def get_time(timezone: str = "Asia/Shanghai") -> dict[str, Any]:
    tz = resolve_timezone(timezone)
    now = datetime.now(tz)
    offset = now.strftime("%z")
    offset = offset[:3] + ":" + offset[3:] if len(offset) == 5 else offset
    return {
        "timezone": tz.key,
        "requested": timezone,
        "datetime": now.isoformat(timespec="seconds"),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "hour_minute": now.strftime("%H:%M"),
        "weekday_zh": _WEEKDAY_ZH[now.weekday()],
        "weekday_en": _WEEKDAY_EN[now.weekday()],
        "utc_offset": offset,
    }


def format_time_summary(t: dict[str, Any], lang: str = "zh") -> str:
    tz = t.get("timezone", "")
    if lang == "zh":
        return (
            f"{tz} 当前时间 {t.get('date')} {t.get('hour_minute')}（{t.get('weekday_zh')}，"
            f"UTC{t.get('utc_offset')}）"
        )
    return (
        f"{tz}: {t.get('date')} {t.get('hour_minute')} {t.get('weekday_en')} "
        f"(UTC{t.get('utc_offset')})"
    )


def time_prompt(user_text: str, result: Any, lang: str = "zh") -> str:
    summary = format_time_summary(result, lang) if isinstance(result, dict) else str(result)
    if lang == "zh":
        return (
            f"你是语音助手。用户问：“{user_text}”。函数 get_time 返回：{summary}。"
            "请直接用中文用1到2句话自然简洁地告诉用户当前时间，不要提函数或工具。"
        )
    return (
        f'You are a voice assistant. The user asked: "{user_text}". '
        f"The function get_time returned: {summary}. "
        "Answer naturally in English in 1-2 short spoken sentences. Do not mention functions or tools."
    )


def _plan_time(text: str, ctx: ToolContext) -> dict[str, Any] | None:
    if not is_time_query(text):
        return None
    return {"timezone": extract_timezone(text)}


async def _run_time(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    return await get_time(str(args.get("timezone") or "Asia/Shanghai"))


def register_time_tool(bridge: ToolBridge) -> None:
    bridge.register(ToolSpec(
        name="get_time",
        description="查询指定时区或城市的当前时间、日期与星期（支持 Asia/Shanghai、北京、东京、伦敦、纽约等）",
        parameters=TIME_PARAMETERS,
        handler=_run_time,
        planner=_plan_time,
        formatter=format_time_summary,
        prompt_builder=time_prompt,
    ))
