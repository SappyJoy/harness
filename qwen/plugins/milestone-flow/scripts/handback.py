"""What a subagent hands back, for the hooks that check it (runner_stop.py, evaluator_stop.py).

Qwen Code 0.x has no SubagentHandback tool: a subagent ends with text, its report goes to
the caller when it completes, and a SubagentStop block reaches it before that (the block
reason becomes its next task). The SubagentHandback paths below stay for the Claude and
preview builds, where the tool exists and only a PreToolUse deny makes the subagent redo
a refused report. Python standard library only.
"""
import json
from pathlib import Path


def blocks_of(entry: dict) -> list[dict]:
    """The entry's parts as blocks: text, tool_use (functionCall), tool_result
    (functionResponse)."""
    message = entry.get("message")
    parts = message.get("parts") if isinstance(message, dict) else None
    out = []
    for p in parts if isinstance(parts, list) else []:
        if not isinstance(p, dict):
            continue
        if isinstance(p.get("functionCall"), dict):
            fc = p["functionCall"]
            out.append({"type": "tool_use", "id": fc.get("id"), "name": fc.get("name"), "input": fc.get("args")})
        elif isinstance(p.get("functionResponse"), dict):
            fr = p["functionResponse"]
            resp = fr.get("response")
            out.append({"type": "tool_result", "tool_use_id": fr.get("id"),
                        "is_error": isinstance(resp, dict) and resp.get("error") is not None})
        elif "text" in p and not p.get("thought"):
            out.append({"type": "text", "text": p["text"]})
    return out


def last(transcript) -> tuple[str | None, str]:
    """(the last SubagentHandback message that was delivered, or None; the last report the subagent
    tried to give: its last assistant text, or a hand-back a hook denied, whichever came last).
    A denied call (its tool result an error) delivered nothing."""
    delivered, pending, text = None, {}, ""
    try:
        lines = Path(transcript).read_text(errors="replace").splitlines() if transcript else []
    except OSError:
        return None, ""
    for line in lines:
        try:
            entry = json.loads(line)
        except (ValueError, AttributeError, RecursionError):
            continue
        if not isinstance(entry, dict) or entry.get("type") not in ("assistant", "user", "tool_result"):
            continue
        for block in blocks_of(entry):
            if block.get("type") == "tool_result":
                if block.get("tool_use_id") in pending:
                    message = pending.pop(block.get("tool_use_id"))
                    if block.get("is_error"):
                        text = message
                    else:
                        delivered = message
            elif entry.get("type") != "assistant":
                continue
            elif block.get("type") == "tool_use" and block.get("name") == "SubagentHandback":
                pending[block.get("id")] = str((block.get("input") or {}).get("message") or "")
            elif block.get("type") == "text" and str(block.get("text", "")).strip():
                text = str(block["text"])
    for message in pending.values():  # a call with no result yet, as at its SubagentStop: delivered
        delivered = message
    return delivered, text


def to_check(event: dict, transcript) -> str | None:
    """The report a refusal can still change, or None: the message of a SubagentHandback call
    about to run (PreToolUse), or at SubagentStop the subagent's last text when it handed
    nothing back (an event's `last_assistant_message` first, which 2.1.314 doesn't send)."""
    name = event.get("hook_event_name")
    if name == "PreToolUse":
        if event.get("tool_name") != "SubagentHandback":
            return None
        return str((event.get("tool_input") or {}).get("message") or "")
    if name != "SubagentStop":
        return None
    handed, text = last(transcript)
    if handed is not None:
        return None  # delivered already, and checked at its PreToolUse; a denied one doesn't count
    return str(event.get("last_assistant_message") or text)


def refusal(event: dict, reason: str) -> dict:
    """The hook's answer that refuses: a deny of the call at PreToolUse, a block at SubagentStop."""
    if event.get("hook_event_name") == "PreToolUse":
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": reason}}
    return {"decision": "block", "reason": reason}
