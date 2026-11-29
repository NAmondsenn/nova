"""
Plan Writing Module.

The one request which turns a conversation, and the note written from it so far, into the
note's title and body - see docs/superpowers/specs/2026-11-28-plans-into-the-vault-design.md.
It only asks and reads the answer: where the note goes, and when to ask again, are for the
writer thread which calls it.
"""

import json
import logging
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

INSTRUCTIONS = """You turn a conversation between a man and his voice assistant, Nova, into a plan note for his notes.

Write a plan, not a transcript: what he wants, what was decided and why, and what is left to do. You are given the whole conversation and the note as it stands, and you write the whole note again, so changed decisions stay tidy and nothing is left that no longer holds.

The body uses these sections, in this order, and leaves out any with nothing in it:
## Goal
One or two lines.
## Decided
- what was decided, and why
## Steps
- [ ] each thing still to do
## Open
- questions left

Do not write the title as a heading in the body, and do not write a date in the title. The title is a few words naming the plan.

Style: British spelling, no em dashes, no emojis. Terse, in short lines, but keep the why behind each decision. Never put anything in quote marks as if he said it; put it in your own words.

What goes in: whatever he asked to be written up, whatever it is about, personal things included. What stays out: secrets, such as passwords, keys, codes and account numbers, which are never written even if they were said aloud; and the conversation's own chit-chat and commands, such as timers, music and lights.

Answer with the title and the body only."""

SCHEMA = {"type": "object",
          "properties": {"title": {"type": "string"}, "body": {"type": "string"}},
          "required": ["title", "body"], "additionalProperties": False}

# Room for a long plan; the answer is cut short only if it overruns, and then it is not used.
MAX_TOKENS = 8000


def write_up(client, model: str, exchanges: List[Dict], previous: Optional[str],
             record: Callable[[object, str], None]) -> Optional[Tuple[str, str]]:
    """
    Asks the model for the whole note again, from the whole conversation. Never raises.

    Args:
        client: The Anthropic client.
        model: The model to ask.
        exchanges: What was said, oldest first, as OpenConversation keeps it: dicts with
            "user" and "assistant".
        previous: The note as it stands, or None before the first write.
        record: Called with the response and the model, so the usage is logged.

    Returns:
        The title and the body, or None if the request failed, was refused or cut short, or
        the answer was not a title and a body.
    """
    # One block per exchange, the last marked: a cache hit needs the request to match up to a block's end.
    blocks = []
    for exchange in exchanges:
        text = f"He said: {exchange.get('user', '')}"
        if exchange.get("assistant"):
            text += f"\nNova said: {exchange['assistant']}"
        blocks.append({"type": "text", "text": text})
    if blocks:
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
    note = previous if previous else "There is no note yet."
    blocks.append({"type": "text", "text": f"The note so far:\n{note}\n\nWrite the whole note again."})
    messages = [{"role": "user", "content": blocks}]
    try:
        response = client.messages.create(
            model=model, max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": INSTRUCTIONS, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}})
    except Exception as e:  # APIError and anything else: a failed write-up must never raise
        logger.warning(f"The plan write-up request failed: {type(e).__name__}")
        return None
    try:
        record(response, model)
    except Exception as e:
        logger.warning(f"Recording the plan write-up's usage failed: {type(e).__name__}")
    if response.stop_reason in ("max_tokens", "refusal"):
        logger.warning(f"The plan write-up was not used: {response.stop_reason}")
        return None
    try:
        text = "".join(block.text for block in response.content if block.type == "text")
        answer = json.loads(text)
        title, body = answer["title"].strip(), answer["body"].strip()
    except Exception as e:
        logger.warning(f"The plan write-up's answer could not be read: {type(e).__name__}")
        return None
    if not title or not body:
        logger.warning("The plan write-up's answer had no title or no body")
        return None
    return title, body
