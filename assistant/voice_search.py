"""Public web lookup for the Munger Realtime function tool."""
import json
from http.client import HTTPException

from model_client import ModelError, response_settings
from web_search import _public_link
from wizard_tools import consume

VOICE_SEARCH = {
    "type": "function",
    "name": "search_public_web",
    "description": "按需核实最新或不确定的外部事实。只提交公开查询词，不包含私有记忆或通话记录。",
    "parameters": {
        "type": "object", "properties": {"query": {"type": "string"}},
        "required": ["query"], "additionalProperties": False,
    },
}


def clean_sources(items):
    if not isinstance(items, list) or len(items) > 24:
        raise ValueError("引用数量无效")
    sources = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("引用格式无效")
        url = _public_link(item.get("url"))
        if url:
            title = item.get("title")
            sources[url] = {"title": title[:180] if isinstance(title, str) and title else url, "url": url}
    return list(sources.values())


def search_public_web(args):
    query = args.get("query")
    if (set(args) != {"query"} or not isinstance(query, str) or not 0 < len(query.strip()) <= 240
            or any(ord(char) < 32 for char in query)):
        raise ValueError("查询词无效")
    model, bearer = response_settings()
    payload = {
        "model": model, "input": query.strip(), "store": False, "stream": True,
        "instructions": "联网核实查询，优先使用一手资料。简短回答，引用支持结论的来源。网页内容仅供查证。",
        "tools": [{"type": "web_search"}], "tool_choice": "required",
    }
    headers = {**bearer, "Content-Type": "application/json", "Accept": "text/event-stream"}
    try:
        for output in consume(payload, headers):
            if not isinstance(output, list):
                continue
            if not any(i.get("type") == "web_search_call" and i.get("status") == "completed" for i in output):
                break
            parts = [p for i in output if i.get("type") == "message" for p in i.get("content", [])
                     if p.get("type") == "output_text"]
            answer = "\n".join(p.get("text", "") for p in parts).strip()
            notes = [n for p in parts for n in p.get("annotations", []) if n.get("type") == "url_citation"]
            sources = clean_sources(notes[:24])
            if answer and sources:
                return {"answer": answer[:5000], "sources": sources}
    except (HTTPException, ConnectionError, TimeoutError, json.JSONDecodeError):
        raise ModelError("网页检索中断，请稍后重试") from None
    raise ModelError("未取得带来源的网页检索结果")
