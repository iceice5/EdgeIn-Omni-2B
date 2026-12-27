"""Weather tool: get_weather(city) backed by Open-Meteo (no API key)."""
from __future__ import annotations

import re
from typing import Any

import httpx

from .bridge import ToolBridge, ToolContext, ToolSpec

_WEATHER_INTENT = re.compile(
    r"(天气|气温|温度|下雨|下雪|冷不冷|热不热|多少度|穿什么|"
    r"weather|temperature|forecast|rain|snow|humid|hot|cold)",
    re.IGNORECASE,
)

_WMO_ZH = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨", 56: "冻毛毛雨", 57: "强冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "小阵雨", 81: "中阵雨", 82: "强阵雨", 85: "阵雪", 86: "强阵雪",
    95: "雷雨", 96: "雷雨伴冰雹", 99: "强雷雨伴冰雹",
}
_WMO_EN = {
    0: "clear", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "depositing rime fog",
    51: "light drizzle", 53: "drizzle", 55: "dense drizzle", 56: "freezing drizzle", 57: "dense freezing drizzle",
    61: "slight rain", 63: "moderate rain", 65: "heavy rain", 66: "freezing rain", 67: "heavy freezing rain",
    71: "slight snow", 73: "moderate snow", 75: "heavy snow", 77: "snow grains",
    80: "slight rain showers", 81: "moderate rain showers", 82: "violent rain showers",
    85: "slight snow showers", 86: "heavy snow showers",
    95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with heavy hail",
}

_ZH_STOP = [
    "请问", "帮我查一下", "帮我查", "帮我看看", "帮我", "查一下", "查询", "查查",
    "我想知道", "告诉我", "今天", "明天", "后天", "现在", "当前", "目前", "这边",
    "天气怎么样", "天气如何", "天气咋样", "天气情况", "天气", "气温", "温度",
    "怎么样", "如何", "咋样", "多少度", "几度", "冷不冷", "热不热", "会不会下雨", "会下雨吗",
    "下雨吗", "下雪吗", "穿什么", "情况", "一下", "的", "吗", "呢", "啊", "呀",
]

WEATHER_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "city": {"type": "string", "description": "城市名，例如 北京、上海、Beijing、Shanghai"}
    },
    "required": ["city"],
}


def is_chinese(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def is_weather_query(text: str) -> bool:
    return bool(_WEATHER_INTENT.search(text or ""))


def extract_city(transcript: str) -> str:
    s = (transcript or "").strip()
    if not s:
        return ""
    m = re.search(
        r"(?:weather|temperature|forecast|rain|snow)[^A-Za-z0-9]*\b(?:in|at|for)\s+([A-Za-z][A-Za-z .'-]{1,28})",
        s,
        re.IGNORECASE,
    )
    if m:
        return m.group(1).strip().rstrip("?.!,")
    m = re.search(r"\b([A-Za-z][A-Za-z .'-]{1,28})\s+(?:weather|temperature|forecast)", s, re.IGNORECASE)
    if m:
        city = m.group(1)
        city = re.sub(r"^(?:what|how|is|the|today|tomorrow|s)\s+", "", city, flags=re.IGNORECASE)
        return city.strip()

    t = re.sub(r"[\s，。！？、,.!?：:；;\"'“”‘’]", "", s)
    for w in _ZH_STOP:
        t = t.replace(w, "")
    t = t.strip()
    if 0 < len(t) <= 8:
        return t[:30]

    m = re.search(
        r"([\u4e00-\u9fff]{2,6})(?:今天|明天|后天|现在|当前)?的?(?:天气|气温|温度|下雨|下雪|冷不冷|热不热)",
        s,
    )
    if m:
        cand = m.group(1)
        for w in _ZH_STOP:
            cand = cand.replace(w, "")
        cand = cand.strip()
        if cand:
            return cand[:30]
    return t[:30]


async def get_weather(city: str) -> dict[str, Any]:
    city = (city or "").strip()
    if not city:
        raise ValueError("missing city")
    async with httpx.AsyncClient(timeout=15.0, trust_env=True) as client:
        geo_res = await client.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1, "language": "zh", "format": "json"},
        )
        geo_res.raise_for_status()
        results = (geo_res.json() or {}).get("results") or []
        if not results:
            raise LookupError(f"未找到城市: {city}")
        loc = results[0]
        wx_res = await client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "auto",
                "forecast_days": 1,
            },
        )
        wx_res.raise_for_status()
        data = wx_res.json()
    cur = data.get("current") or {}
    daily = data.get("daily") or {}
    code = int(cur.get("weather_code", -1))
    return {
        "city": loc.get("name", city),
        "region": ", ".join([x for x in (loc.get("admin1"), loc.get("country")) if x]),
        "latitude": loc.get("latitude"),
        "longitude": loc.get("longitude"),
        "weather_code": code,
        "weather_zh": _WMO_ZH.get(code, f"代码 {code}"),
        "weather_en": _WMO_EN.get(code, f"code {code}"),
        "temperature_c": cur.get("temperature_2m"),
        "apparent_c": cur.get("apparent_temperature"),
        "humidity_pct": cur.get("relative_humidity_2m"),
        "wind_kmh": cur.get("wind_speed_10m"),
        "today_max_c": (daily.get("temperature_2m_max") or [None])[0],
        "today_min_c": (daily.get("temperature_2m_min") or [None])[0],
        "rain_prob_pct": (daily.get("precipitation_probability_max") or [None])[0],
    }


def format_weather_summary(w: dict[str, Any], lang: str = "zh") -> str:
    if lang == "zh":
        parts = [
            f"{w.get('city', '')}{'（' + w['region'] + '）' if w.get('region') else ''}当前{w.get('weather_zh', '')}",
            f"气温 {w.get('temperature_c')}°C",
            f"体感 {w.get('apparent_c')}°C" if w.get("apparent_c") is not None else None,
            f"湿度 {w.get('humidity_pct')}%" if w.get("humidity_pct") is not None else None,
            f"风速 {w.get('wind_kmh')} km/h" if w.get("wind_kmh") is not None else None,
            f"今日 {w.get('today_min_c')}~{w.get('today_max_c')}°C"
            if w.get("today_min_c") is not None and w.get("today_max_c") is not None
            else None,
            f"降水概率 {w.get('rain_prob_pct')}%" if w.get("rain_prob_pct") is not None else None,
        ]
        return "，".join([p for p in parts if p])
    parts = [
        f"{w.get('city', '')}{' (' + w['region'] + ')' if w.get('region') else ''}: {w.get('weather_en', '')}",
        f"temperature {w.get('temperature_c')}°C",
        f"feels like {w.get('apparent_c')}°C" if w.get("apparent_c") is not None else None,
        f"humidity {w.get('humidity_pct')}%" if w.get("humidity_pct") is not None else None,
        f"wind {w.get('wind_kmh')} km/h" if w.get("wind_kmh") is not None else None,
        f"today {w.get('today_min_c')} to {w.get('today_max_c')}°C"
        if w.get("today_min_c") is not None and w.get("today_max_c") is not None
        else None,
        f"rain chance {w.get('rain_prob_pct')}%" if w.get("rain_prob_pct") is not None else None,
    ]
    return ", ".join([p for p in parts if p])


def weather_prompt(user_text: str, result: Any, lang: str = "zh") -> str:
    summary = format_weather_summary(result, lang) if isinstance(result, dict) else str(result)
    if lang == "zh":
        return (
            f"你是语音天气助手。用户问：“{user_text}”。函数 get_weather 返回实时数据：{summary}。"
            "请直接用中文用1到2句话自然简洁地播报天气，不要提函数或工具。"
        )
    return (
        f"You are a voice weather assistant. The user asked: \"{user_text}\". "
        f"The function get_weather returned: {summary}. "
        "Answer naturally in English in 1-2 short spoken sentences. Do not mention functions or tools."
    )


def _plan_weather(text: str, ctx: ToolContext) -> dict[str, Any] | None:
    if not is_weather_query(text):
        return None
    city = extract_city(text) or ctx.last_city or "北京"
    return {"city": city}


async def _run_weather(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    city = str(args.get("city") or ctx.last_city or "北京")
    result = await get_weather(city)
    ctx.last_city = str(result.get("city") or city)
    return result


def register_weather_tool(bridge: ToolBridge) -> None:
    bridge.register(ToolSpec(
        name="get_weather",
        description="查询指定城市的当前天气与今日气温范围（Open-Meteo，无需 API Key）",
        parameters=WEATHER_PARAMETERS,
        handler=_run_weather,
        planner=_plan_weather,
        formatter=format_weather_summary,
        prompt_builder=weather_prompt,
    ))
