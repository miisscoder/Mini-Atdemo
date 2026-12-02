import json
import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx
from .config import settings

logger = logging.getLogger(__name__)


class AgentError(Exception):
    pass


@dataclass
class Completion:
    content: str
    finish_reason: str | None


def safe_response_preview(content: str, limit: int = 300) -> str:
    preview = content
    preview = re.sub(r"(?i)(postgres(?:ql)?(?:\+\w+)?://)[^@\s]+@", r"\1[REDACTED]@", preview)
    preview = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*", r"\1[REDACTED]", preview)
    preview = re.sub(
        r'''(?i)((?:api[_-]?key|password|secret|token|credential|credentials|key\b)["']?\s*[=:]\s*["']?)[^\s,;"'}]+''',
        r"\1[REDACTED]",
        preview,
    )
    preview = re.sub(r"\bsk-[A-Za-z0-9_-]{8,}\b", "[REDACTED_KEY]", preview)
    preview = re.sub(
        r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b",
        "[REDACTED_JWT]",
        preview,
    )
    preview = re.sub(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
        "[REDACTED_GITHUB_TOKEN]",
        preview,
    )
    preview = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED_AWS_KEY]", preview)
    preview = re.sub(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b", "[REDACTED_SLACK_TOKEN]", preview)
    preview = preview.replace("\r", "\\r").replace("\n", "\\n")
    return preview[:limit]


async def call(
    system: str,
    user: str,
    *,
    max_tokens: int | None = None,
    json_mode: bool = False,
) -> Completion:
    if not settings.deepseek_api_key:
        raise AgentError("DeepSeek API key is not configured.")

    payload: dict[str, Any] = {
        "model": settings.deepseek_model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
            response = await client.post(
                settings.deepseek_base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {settings.deepseek_api_key}"},
                json=payload,
            )
            initial_status = response.status_code
            fallback_used = False
            # Bounded fallback for compatible models without JSON mode support.
            if json_mode and response.status_code in (400, 422):
                fallback_used = True
                payload.pop("response_format", None)
                response = await client.post(
                    settings.deepseek_base_url.rstrip("/") + "/chat/completions",
                    headers={"Authorization": f"Bearer {settings.deepseek_api_key}"},
                    json=payload,
                )

        if json_mode:
            logger.info(
                "DeepSeek patch response http_status=%s initial_status=%s json_fallback=%s",
                response.status_code,
                initial_status,
                fallback_used,
            )
        if response.status_code == 429:
            raise AgentError("AI service is busy. Please retry shortly.")
        response.raise_for_status()
        envelope = response.json()
        choices = envelope.get("choices") if isinstance(envelope, dict) else None
        if not isinstance(choices, list):
            if json_mode:
                logger.warning("DeepSeek patch response has invalid choices field; choices_count=0")
            raise AgentError("AI response format is invalid.")

        choice_count = len(choices)
        if not choices or not isinstance(choices[0], dict):
            if json_mode:
                logger.warning(
                    "DeepSeek patch response metadata choices_count=%d finish_reason=None content_empty=True content_length=0",
                    choice_count,
                )
            raise AgentError("AI response is empty or invalid.")

        choice = choices[0]
        finish_reason = choice.get("finish_reason")
        message = choice.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = "".join(
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
        if not isinstance(content, str):
            if json_mode:
                logger.warning(
                    "DeepSeek patch response metadata finish_reason=%s choices_count=%d content_empty=True content_length=0 content_type=%s",
                    finish_reason,
                    choice_count,
                    type(content).__name__,
                )
            raise AgentError("AI response content is invalid.")

        if json_mode:
            logger.info(
                "DeepSeek patch response metadata finish_reason=%s choices_count=%d content_empty=%s content_length=%d preview=%s",
                finish_reason,
                choice_count,
                not bool(content.strip()),
                len(content),
                safe_response_preview(content),
            )
        return Completion(content=content, finish_reason=finish_reason)
    except AgentError:
        raise
    except Exception as exc:
        # Do not log exception text or provider response bodies; they may contain credentials.
        if json_mode:
            logger.warning("DeepSeek patch transport/response failure exception_type=%s", type(exc).__name__)
        raise AgentError("AI request failed. Check service availability and configuration.") from exc


def clean_html(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise AgentError("AI did not return an HTML document.")
    match = re.search(r"<!doctype\s+html\s*>\s*.*?</html\s*>", raw, re.IGNORECASE | re.DOTALL)
    if not match:
        match = re.search(r"<html\b[^>]*>\s*.*?</html\s*>", raw, re.IGNORECASE | re.DOTALL)
    if not match:
        raise AgentError("No complete HTML document was found; no version was saved.")
    document = match.group(0).strip()
    if not re.search(r"<head\b[^>]*>", document, re.IGNORECASE) or not re.search(
        r"<body\b[^>]*>", document, re.IGNORECASE
    ):
        raise AgentError("HTML is missing head or body; no version was saved.")
    return document


def require_complete_html(result: Completion) -> str:
    if result.finish_reason == "length":
        raise AgentError("DeepSeek output reached its length limit; HTML is incomplete and no version was saved.")
    return clean_html(result.content)


def _decode_patch_json(content: str) -> Any:
    text = content.lstrip("\ufeff").strip()
    decoder = json.JSONDecoder()
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        original_error = exc

    fenced = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", text, flags=re.IGNORECASE)
    if fenced:
        return json.loads(fenced.group(1))

    # Find exactly one unambiguous JSON object; any explanatory wrapper is discarded,
    # then the parsed object is subjected to the strict patch schema below.
    candidates: list[tuple[int, int, Any]] = []
    parse_errors: list[json.JSONDecodeError] = []
    cursor = 0
    while cursor < len(text):
        index = text.find("{", cursor)
        if index < 0:
            break
        try:
            value, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError as exc:
            parse_errors.append(exc)
            cursor = index + 1
            continue
        candidates.append((index, end, value))
        cursor = end
    if len(candidates) == 1:
        return candidates[0][2]
    if len(candidates) > 1:
        raise json.JSONDecodeError("Multiple JSON objects are ambiguous", text, candidates[1][0])
    if parse_errors:
        raise parse_errors[-1]
    raise original_error


def parse_patch_operations(result: Completion) -> list[dict[str, str]]:
    if result.finish_reason == "length":
        raise AgentError("DeepSeek patch JSON was truncated; no changes were applied.")
    try:
        payload = _decode_patch_json(result.content)
    except json.JSONDecodeError as exc:
        logger.warning(
            "Patch JSON parse failed exception_type=%s position=%d line=%d column=%d content_length=%d preview=%s",
            type(exc).__name__,
            exc.pos,
            exc.lineno,
            exc.colno,
            len(result.content),
            safe_response_preview(result.content),
        )
        raise AgentError("AI patch is not valid JSON; no changes were applied.") from exc

    if not isinstance(payload, dict) or set(payload) != {"operations"}:
        logger.warning(
            "Patch JSON schema rejected root_type=%s root_key_count=%s preview=%s",
            type(payload).__name__,
            len(payload) if isinstance(payload, dict) else 0,
            safe_response_preview(result.content),
        )
        raise AgentError("AI patch JSON has an unsupported structure; no changes were applied.")

    operations = payload["operations"]
    if not isinstance(operations, list) or not operations or len(operations) > 40:
        raise AgentError("AI patch operation count is invalid; no changes were applied.")

    validated: list[dict[str, str]] = []
    for operation in operations:
        if not isinstance(operation, dict):
            raise AgentError("AI patch operation is malformed; no changes were applied.")
        op = operation.get("op")
        if op == "replace":
            expected, value_key = {"op", "target", "replacement"}, "replacement"
        elif op in ("insert_before", "insert_after"):
            expected, value_key = {"op", "target", "content"}, "content"
        else:
            raise AgentError("AI patch operation type is not supported.")
        if set(operation) != expected:
            raise AgentError("AI patch operation has missing or unexpected fields.")
        target, value = operation["target"], operation[value_key]
        if not isinstance(target, str) or not target or not isinstance(value, str):
            raise AgentError("AI patch target or content is invalid.")
        validated.append({"op": op, "target": target, value_key: value})
    return validated


def validate_html_document(document: str) -> str:
    if not isinstance(document, str):
        raise AgentError("Patch result is not HTML; no version was saved.")
    cleaned = clean_html(document)
    if cleaned != document.strip():
        raise AgentError("Patch result contains text outside the HTML document; no version was saved.")
    return document


def apply_patch_operations(current: str, operations: list[dict[str, str]]) -> str:
    updated = current
    for operation in operations:
        op, target = operation["op"], operation["target"]
        matches = updated.count(target)
        if matches != 1:
            reason = "not found" if matches == 0 else "not unique"
            raise AgentError(f"Patch target is {reason} (matches: {matches}); no changes were applied.")
        index = updated.index(target)
        if op == "replace":
            value = operation["replacement"]
            updated = updated[:index] + value + updated[index + len(target):]
        elif op == "insert_before":
            updated = updated[:index] + operation["content"] + updated[index:]
        elif op == "insert_after":
            end = index + len(target)
            updated = updated[:end] + operation["content"] + updated[end:]
        else:
            raise AgentError("AI patch operation type is not supported.")
    return validate_html_document(updated)


async def generate(prompt: str):
    analysis = (await call(
        "You are a product requirements analyst. Briefly identify the user's need, target users, and key features. Answer in Chinese.",
        prompt,
    )).content
    plan = (await call(
        "You are a senior frontend engineer. Write 3 to 6 actionable steps for implementing the request as a single-file HTML app. Answer in Chinese and output only the plan.",
        f"Requirement: {prompt}\nAnalysis: {analysis}",
    )).content
    result = await call(
        "You generate single-file web apps. Return only one complete runnable HTML document containing <!DOCTYPE html>, html, head, body, and the inline CSS and JavaScript needed for the request. Do not include explanations, Markdown, code fences, or text outside the document. The app must be interactive and must not access the parent page or external resources.",
        f"Requirement: {prompt}\nAnalysis: {analysis}\nPlan: {plan}",
        max_tokens=8192,
    )
    return analysis, plan, require_complete_html(result)


async def modify(prompt: str, current: str) -> str:
    instruction = (
        "Return only a JSON object with an operations array. Supported operations: "
        '{"op":"replace","target":"unique exact source snippet","replacement":"new text"}; '
        '{"op":"insert_before","target":"unique exact anchor","content":"inserted text"}; '
        '{"op":"insert_after","target":"unique exact anchor","content":"inserted text"}. '
        "Each target must match exactly once in the current HTML. Operations run in array order, so later targets may refer to earlier results. "
        "Make only the requested changes and preserve other behavior. No Markdown or explanations."
    )
    result = await call(
        instruction,
        f"Change request: {prompt}\nCurrent complete HTML:\n{current}",
        max_tokens=4096,
        json_mode=True,
    )
    return apply_patch_operations(current, parse_patch_operations(result))
