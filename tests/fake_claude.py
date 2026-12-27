"""A stand-in for Claude that gives set replies and keeps a copy of what it was sent."""

import copy
from types import SimpleNamespace

from anthropic.types import Message

USAGE = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100}


def says(*text, stop_reason="end_turn"):
    return stop_reason, [{"type": "text", "text": t} for t in text]


def looks_up(*calls):
    """Each call is a tool name and its inputs. Claude thinks first, like the real one."""
    content = [{"type": "thinking", "thinking": "", "signature": "signed"}]
    for number, (name, inputs) in enumerate(calls):
        content.append({"type": "tool_use", "id": f"{name}-{number}", "name": name})
        content[-1]["input"] = inputs
    return "tool_use", content


class FakeClaude:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []
        self.messages = SimpleNamespace(create=self.create)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *error):
        return None

    async def create(self, **request):
        self.sent.append(copy.deepcopy(request))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        stop_reason, content = reply
        return Message.model_validate(
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": request["model"],
                "content": content,
                "stop_reason": stop_reason,
                "usage": USAGE,
            }
        )
