"""
Track chat messages that belong to an in-chat /setup flow.

Once setup completes, every prompt and reply exchanged during the flow is
deleted, leaving only the final "Setup complete" summary.  Kept dependency-free
so both backend.api and messaging platforms can import it without cycles.
"""

from typing import Dict, List, Tuple

Key = Tuple[str, str]

_MAX_TRACKED = 100

_messages: Dict[Key, List[int]] = {}
_reply_expected: Dict[Key, bool] = {}


def _key(platform: str, conversation_id: str) -> Key:
    return (str(platform or ""), str(conversation_id or ""))


def track_message(platform: str, conversation_id: str, message_id) -> None:
    """Remember a message id that should be deleted when setup finishes."""
    if message_id is None:
        return
    key = _key(platform, conversation_id)
    ids = _messages.setdefault(key, [])
    if message_id in ids:
        return
    ids.append(message_id)
    if len(ids) > _MAX_TRACKED:
        del ids[: len(ids) - _MAX_TRACKED]


def discard_message(platform: str, conversation_id: str, message_id) -> None:
    """Forget a message id (e.g. it was already deleted)."""
    if message_id is None:
        return
    ids = _messages.get(_key(platform, conversation_id))
    if not ids:
        return
    try:
        ids.remove(message_id)
    except ValueError:
        pass


def expect_reply(platform: str, conversation_id: str) -> None:
    """Mark that the next outgoing reply belongs to the setup flow."""
    _reply_expected[_key(platform, conversation_id)] = True


def take_expected_reply(platform: str, conversation_id: str) -> bool:
    """Return True once if the last outgoing reply still needs tracking."""
    return _reply_expected.pop(_key(platform, conversation_id), False)


def pop_all(platform: str, conversation_id: str) -> List[int]:
    """Return every tracked id and reset this conversation's state."""
    key = _key(platform, conversation_id)
    _reply_expected.pop(key, None)
    return _messages.pop(key, [])


def pending_count(platform: str, conversation_id: str) -> int:
    return len(_messages.get(_key(platform, conversation_id), []))
