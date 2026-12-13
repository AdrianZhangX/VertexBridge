"""
OpenAI Chat Completions <-> Vertex AI Gemini REST API protocol converter.
Handles:
  - System / Developer instructions
  - Multi-turn user / assistant / tool messages
  - Multimodal inputs (base64 data URI images & remote URLs)
  - Function / Tool calling (including thoughtSignature passthrough for Gemini 3+)
  - Reasoning / Thinking content -> reasoning_content
  - JSON mode & structured output schemas
  - Non-streaming & SSE streaming translation
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple


_FINISH_REASON_MAP = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "BLOCKLIST": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
    "SPII": "content_filter",
    "MALFORMED_FUNCTION_CALL": "stop",
    "OTHER": "stop",
}


def _parse_data_uri(uri: str) -> Optional[Tuple[str, str]]:
    """Parse 'data:<mime>;base64,<data>' into (mime_type, base64_data)."""
    if not uri.startswith("data:") or ";base64," not in uri:
        return None
    header, b64_data = uri.split(";base64,", 1)
    mime_type = header[5:] or "image/png"
    return mime_type, b64_data


def _convert_content_to_parts(content: Any) -> List[Dict[str, Any]]:
    """Convert OpenAI message content (string or content-part array) to Vertex AI parts."""
    if content is None:
        return []
    if isinstance(content, str):
        return [{"text": content}] if content else []
    if not isinstance(content, list):
        return [{"text": str(content)}]

    parts: List[Dict[str, Any]] = []
    for item in content:
        if isinstance(item, str):
            if item:
                parts.append({"text": item})
            continue
        if not isinstance(item, dict):
            continue
        item_type = item.get("type", "")
        if item_type in ("text", "input_text"):
            text = item.get("text", "")
            if text:
                parts.append({"text": text})
        elif item_type == "image_url":
            img = item.get("image_url", {})
            url = img.get("url", "") if isinstance(img, dict) else str(img)
            parsed = _parse_data_uri(url)
            if parsed:
                mime_type, b64_data = parsed
                parts.append({"inlineData": {"mimeType": mime_type, "data": b64_data}})
            elif url:
                parts.append({"fileData": {"mimeType": "image/jpeg", "fileUri": url}})
        elif item_type == "input_audio":
            audio = item.get("input_audio", {})
            b64_data = audio.get("data", "")
            fmt = audio.get("format", "wav")
            if b64_data:
                parts.append(
                    {"inlineData": {"mimeType": f"audio/{fmt}", "data": b64_data}}
                )
    return parts


def _clean_json_schema(schema: Any) -> Any:
    """Strip fields occasionally rejected by older Vertex AI JSON schema validators."""
    if isinstance(schema, list):
        return [_clean_json_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    cleaned: Dict[str, Any] = {}
    for k, v in schema.items():
        if k in ("$schema", "additionalProperties", "default"):
            continue
        cleaned[k] = _clean_json_schema(v)
    return cleaned


def openai_to_vertex_request(openai_req: Dict[str, Any]) -> Dict[str, Any]:
    """Convert an OpenAI /v1/chat/completions payload to a Vertex AI generateContent payload."""
    messages = openai_req.get("messages", [])
    system_parts: List[Dict[str, Any]] = []
    contents: List[Dict[str, Any]] = []

    # Map tool_call_id -> function name for role="tool" responses
    tool_id_to_name: Dict[str, str] = {}

    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content")

        if role in ("system", "developer"):
            system_parts.extend(_convert_content_to_parts(content))
            continue

        if role == "user":
            parts = _convert_content_to_parts(content)
            if not parts:
                parts = [{"text": ""}]
            if contents and contents[-1]["role"] == "user":
                contents[-1]["parts"].extend(parts)
            else:
                contents.append({"role": "user", "parts": parts})
            continue

        if role == "assistant":
            parts = _convert_content_to_parts(content)
            tool_calls = msg.get("tool_calls") or []
            for tc in tool_calls:
                fn = tc.get("function", {})
                fn_name = fn.get("name", "")
                tc_id = tc.get("id", "")
                if tc_id and fn_name:
                    tool_id_to_name[tc_id] = fn_name
                raw_args = fn.get("arguments", "{}")
                try:
                    args_obj = (
                        json.loads(raw_args)
                        if isinstance(raw_args, str)
                        else (raw_args or {})
                    )
                except json.JSONDecodeError:
                    args_obj = {"raw": raw_args}
                part: Dict[str, Any] = {
                    "functionCall": {"name": fn_name, "args": args_obj}
                }
                # Preserve thought_signature if client echoes it back (required by Gemini 3+)
                extra_sig = (
                    tc.get("thought_signature")
                    or (tc.get("extra_content") or {})
                    .get("google", {})
                    .get("thought_signature")
                )
                if extra_sig:
                    part["thoughtSignature"] = extra_sig
                parts.append(part)

            if not parts:
                parts = [{"text": ""}]
            if contents and contents[-1]["role"] == "model":
                contents[-1]["parts"].extend(parts)
            else:
                contents.append({"role": "model", "parts": parts})
            continue

        if role == "tool":
            tc_id = msg.get("tool_call_id", "")
            fn_name = msg.get("name") or tool_id_to_name.get(tc_id) or "unknown_tool"
            if isinstance(content, str):
                try:
                    resp_obj = json.loads(content)
                    if not isinstance(resp_obj, dict):
                        resp_obj = {"result": resp_obj}
                except json.JSONDecodeError:
                    resp_obj = {"result": content}
            else:
                resp_obj = {"result": content}
            tool_part = {
                "functionResponse": {
                    "name": fn_name,
                    "response": resp_obj,
                }
            }
            if contents and contents[-1]["role"] == "user":
                contents[-1]["parts"].append(tool_part)
            else:
                contents.append({"role": "user", "parts": [tool_part]})
            continue

    payload: Dict[str, Any] = {"contents": contents or [{"role": "user", "parts": [{"text": ""}]}]}

    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}

    # Generation config
    gen_config: Dict[str, Any] = {}
    if openai_req.get("temperature") is not None:
        gen_config["temperature"] = openai_req["temperature"]
    if openai_req.get("top_p") is not None:
        gen_config["topP"] = openai_req["top_p"]
    max_tokens = openai_req.get("max_completion_tokens") or openai_req.get("max_tokens")
    if max_tokens is not None:
        gen_config["maxOutputTokens"] = int(max_tokens)
    if openai_req.get("stop"):
        stop = openai_req["stop"]
        gen_config["stopSequences"] = [stop] if isinstance(stop, str) else list(stop)
    if openai_req.get("presence_penalty") is not None:
        gen_config["presencePenalty"] = openai_req["presence_penalty"]
    if openai_req.get("frequency_penalty") is not None:
        gen_config["frequencyPenalty"] = openai_req["frequency_penalty"]
    if openai_req.get("seed") is not None:
        gen_config["seed"] = int(openai_req["seed"])

    # Structured output / JSON mode
    resp_fmt = openai_req.get("response_format")
    if isinstance(resp_fmt, dict):
        fmt_type = resp_fmt.get("type")
        if fmt_type == "json_object":
            gen_config["responseMimeType"] = "application/json"
        elif fmt_type == "json_schema":
            gen_config["responseMimeType"] = "application/json"
            schema = (resp_fmt.get("json_schema") or {}).get("schema")
            if schema:
                gen_config["responseSchema"] = _clean_json_schema(schema)

    # Optional reasoning_effort -> thinkingConfig
    reasoning_effort = openai_req.get("reasoning_effort")
    if reasoning_effort in ("low", "medium", "high"):
        budget_map = {"low": 1024, "medium": 8192, "high": 24576}
        gen_config["thinkingConfig"] = {
            "includeThoughts": True,
            "thinkingBudget": budget_map[reasoning_effort],
        }

    if gen_config:
        payload["generationConfig"] = gen_config

    # Tools / Function declarations
    tools = openai_req.get("tools")
    if tools and isinstance(tools, list):
        declarations: List[Dict[str, Any]] = []
        for t in tools:
            if t.get("type") == "function" and isinstance(t.get("function"), dict):
                fn = t["function"]
                decl: Dict[str, Any] = {"name": fn.get("name", "")}
                if fn.get("description"):
                    decl["description"] = fn["description"]
                if fn.get("parameters"):
                    decl["parametersJsonSchema"] = fn["parameters"]
                declarations.append(decl)
        if declarations:
            payload["tools"] = [{"functionDeclarations": declarations}]

        tool_choice = openai_req.get("tool_choice")
        if tool_choice == "none":
            payload["toolConfig"] = {"functionCallingConfig": {"mode": "NONE"}}
        elif tool_choice == "required":
            payload["toolConfig"] = {"functionCallingConfig": {"mode": "ANY"}}
        elif isinstance(tool_choice, dict) and tool_choice.get("type") == "function":
            fn_name = (tool_choice.get("function") or {}).get("name")
            if fn_name:
                payload["toolConfig"] = {
                    "functionCallingConfig": {
                        "mode": "ANY",
                        "allowedFunctionNames": [fn_name],
                    }
                }

    return payload


def _extract_usage(vertex_resp: Dict[str, Any]) -> Optional[Dict[str, int]]:
    meta = vertex_resp.get("usageMetadata")
    if not isinstance(meta, dict):
        return None
    prompt_tokens = int(meta.get("promptTokenCount", 0))
    completion_tokens = int(
        meta.get("candidatesTokenCount", 0) + meta.get("thoughtsTokenCount", 0)
    )
    total_tokens = int(meta.get("totalTokenCount", prompt_tokens + completion_tokens))
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
    }


def _extract_parts(
    parts: List[Dict[str, Any]],
) -> Tuple[str, str, List[Dict[str, Any]]]:
    """Return (text_content, reasoning_content, tool_calls) from Vertex AI parts."""
    text_chunks: List[str] = []
    thought_chunks: List[str] = []
    tool_calls: List[Dict[str, Any]] = []

    for part in parts:
        if not isinstance(part, dict):
            continue
        if "text" in part:
            if part.get("thought"):
                thought_chunks.append(part["text"])
            else:
                text_chunks.append(part["text"])
        elif "functionCall" in part:
            fc = part["functionCall"]
            tc: Dict[str, Any] = {
                "id": f"call_{uuid.uuid4().hex[:24]}",
                "type": "function",
                "function": {
                    "name": fc.get("name", ""),
                    "arguments": json.dumps(
                        fc.get("args", {}), ensure_ascii=False
                    ),
                },
            }
            if part.get("thoughtSignature"):
                tc["extra_content"] = {
                    "google": {"thought_signature": part["thoughtSignature"]}
                }
            tool_calls.append(tc)

    return "".join(text_chunks), "".join(thought_chunks), tool_calls


def vertex_to_openai_response(
    vertex_resp: Dict[str, Any], model: str
) -> Tuple[Dict[str, Any], Optional[Dict[str, int]]]:
    """Convert a non-streaming Vertex AI generateContent response to OpenAI format."""
    candidates = vertex_resp.get("candidates") or []
    choices: List[Dict[str, Any]] = []

    for idx, cand in enumerate(candidates):
        parts = (cand.get("content") or {}).get("parts") or []
        text, reasoning, tool_calls = _extract_parts(parts)
        raw_finish = cand.get("finishReason", "STOP")
        finish_reason = "tool_calls" if tool_calls else _FINISH_REASON_MAP.get(raw_finish, "stop")

        message: Dict[str, Any] = {
            "role": "assistant",
            "content": text if (text or not tool_calls) else None,
        }
        if reasoning:
            message["reasoning_content"] = reasoning
        if tool_calls:
            message["tool_calls"] = tool_calls

        choices.append(
            {
                "index": idx,
                "message": message,
                "logprobs": None,
                "finish_reason": finish_reason,
            }
        )

    if not choices:
        choices.append(
            {
                "index": 0,
                "message": {"role": "assistant", "content": ""},
                "logprobs": None,
                "finish_reason": "stop",
            }
        )

    usage = _extract_usage(vertex_resp)
    resp: Dict[str, Any] = {
        "id": f"chatcmpl-{uuid.uuid4().hex[:24]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": choices,
    }
    if usage:
        resp["usage"] = usage
    return resp, usage


def vertex_stream_chunk_to_openai(
    vertex_chunk: Dict[str, Any],
    model: str,
    completion_id: str,
    created: int,
    sent_role: bool,
    tool_index_offset: int = 0,
) -> Tuple[Optional[Dict[str, Any]], bool, int, Optional[Dict[str, int]]]:
    """
    Convert one Vertex AI SSE JSON chunk into an OpenAI chat.completion.chunk dict.
    Returns (openai_chunk_or_None, new_sent_role, new_tool_index_offset, usage_or_None).
    """
    usage = _extract_usage(vertex_chunk)
    candidates = vertex_chunk.get("candidates") or []
    if not candidates:
        return None, sent_role, tool_index_offset, usage

    cand = candidates[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text, reasoning, tool_calls = _extract_parts(parts)

    delta: Dict[str, Any] = {}
    if not sent_role:
        delta["role"] = "assistant"
        sent_role = True
    if reasoning:
        delta["reasoning_content"] = reasoning
    if text:
        delta["content"] = text
    if tool_calls:
        indexed_tcs: List[Dict[str, Any]] = []
        for tc in tool_calls:
            tc_copy = dict(tc)
            tc_copy["index"] = tool_index_offset
            tool_index_offset += 1
            indexed_tcs.append(tc_copy)
        delta["tool_calls"] = indexed_tcs

    raw_finish = cand.get("finishReason")
    finish_reason: Optional[str] = None
    if raw_finish:
        finish_reason = (
            "tool_calls"
            if (tool_calls or tool_index_offset > 0) and raw_finish == "STOP"
            else _FINISH_REASON_MAP.get(raw_finish, "stop")
        )

    if not delta and finish_reason is None:
        return None, sent_role, tool_index_offset, usage

    chunk = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "logprobs": None,
                "finish_reason": finish_reason,
            }
        ],
    }
    return chunk, sent_role, tool_index_offset, usage
