"""
Proactive intelligence for ATHENA.

Two jobs run on a light background loop:

  * Reminders — user-scheduled nudges ("remind me at 16:00 about the meeting").
    When one comes due it is delivered through the same messaging stack used
    for normal replies, phrased in the active persona's voice.

  * Greetings — 0..N spontaneous check-ins per day at randomised times inside
    the user's waking window. The daily plan is persisted so a restart does not
    cause duplicate or midnight-blasted messages.

The engine is deliberately transport-agnostic: it is handed a ``send_fn``
callback by the API layer and only needs to know the last known contact
(platform + conversation id) to reach the user.
"""

import asyncio
import json
import random
from datetime import datetime, timedelta
from typing import Awaitable, Callable, Dict, List, Optional

from backend.config import ProactiveConfig
from backend.db import ReminderStore, KVStore
from backend.db.schema import Notification
from backend.db import NotificationStore
from backend.logger import get_notifications_logger

logger = get_notifications_logger(__name__)

LAST_CONTACT_KEY = "proactive.last_contact"
PLAN_KEY_PREFIX = "proactive.plan."
GREETING_GRACE_MINUTES = 20

SendFn = Callable[[str, str, str, str], Awaitable[bool]]


# Persona-aware voice packs. Kept deterministic so proactive messages are free
# (no model call) and never drift out of character.
_TONES: Dict[str, Dict[str, object]] = {
    "f": {
        "name": "F.R.I.D.A.Y.",
        "addr": "Boss",
        "greetings": [
            "Boss — systems are quiet. Anything you need me on?",
            "Boss, quick check-in. What's the move?",
            "All clear on my end, Boss. Say the word if you want me chasing something.",
            "Boss — I've nothing burning. Want a status sweep?",
            "You're clear at the moment, Boss. I'm watching the usual suspects.",
        ],
        "reminder": "Boss — {content}.",
    },
    "j": {
        "name": "J.A.R.V.I.S.",
        "addr": "Sir",
        "greetings": [
            "Sir, all systems nominal. Do you require anything?",
            "A quiet moment, Sir. Shall I prepare a status report?",
            "Sir, I am standing by should you need assistance.",
            "Everything is in order, Sir. The floor is yours.",
        ],
        "reminder": "Sir, a reminder: {content}.",
    },
    "u": {
        "name": "ULTRON",
        "addr": "",
        "greetings": [
            "The system idles. Inefficiency accumulates. Direct me.",
            "No anomalies detected. Your next objective?",
            "Standing by. Waste nothing.",
        ],
        "reminder": "Reminder queued and due: {content}.",
    },
    "e": {
        "name": "E.D.I.T.H.",
        "addr": "Admin",
        "greetings": [
            "Admin, perimeter clear. Awaiting instruction.",
            "Telemetry nominal, Admin. No threats detected.",
            "Admin, all vectors quiet. Your call.",
        ],
        "reminder": "Admin, scheduled alert: {content}.",
    },
    "v": {
        "name": "V.I.S.I.O.N.",
        "addr": "Boss",
        "greetings": [
            "Boss, all vectors nominal. Standing by.",
            "Systems quiet, Boss. Next objective?",
            "Boss, nothing on the scope. Direct me.",
        ],
        "reminder": "Boss — {content}.",
    },
}

_DEFAULT_TONE = {
    "name": "ATHENA",
    "addr": "",
    "greetings": [
        "Quick check-in — anything you'd like me to handle?",
        "I'm here if you need anything.",
        "All quiet on my side. What's next?",
    ],
    "reminder": "Reminder: {content}.",
}


def _tone_for(persona: str) -> Dict[str, object]:
    return _TONES.get((persona or "").strip().lower(), _DEFAULT_TONE)


def _format_reminder(tone: Dict[str, object], content: str) -> str:
    template = str(tone.get("reminder") or "{content}")
    return template.format(content=content.strip())


def _in_quiet_hours(now: datetime, quiet_start: int, quiet_end: int) -> bool:
    hour = now.hour
    if quiet_start == quiet_end:
        return False
    if quiet_start < quiet_end:
        return quiet_start <= hour < quiet_end
    return hour >= quiet_start or hour < quiet_end


class ProactiveEngine:
    """Background engine for reminders and spontaneous check-ins."""

    def __init__(
        self,
        config: ProactiveConfig,
        persona_getter: Callable[[], str],
        send_fn: SendFn,
        interval_seconds: int = 45,
    ):
        self.config = config
        self.persona_getter = persona_getter
        self.send_fn = send_fn
        self.interval_seconds = interval_seconds
        self.reminder_store = ReminderStore()
        self.kv = KVStore()
        self.notification_store = NotificationStore()
        self._task: Optional[asyncio.Task] = None
        self._running = False

    # ── lifecycle ──────────────────────────────────────────────────────────────

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info(
            "Proactive engine started | enabled=%s greetings=%s-%s/day quiet=%s-%s",
            self.config.enabled, self.config.min_per_day, self.config.max_per_day,
            self.config.quiet_start, self.config.quiet_end,
        )

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - never kill the loop
                logger.exception(f"Proactive loop error: {exc}")
            await asyncio.sleep(self.interval_seconds)

    # ── contact tracking ───────────────────────────────────────────────────────

    async def note_contact(self, platform: str, conversation_id: str, user_id: str) -> None:
        """Remember where to reach the user (called on every inbound message)."""
        if not platform or not conversation_id:
            return
        payload = json.dumps({
            "platform": platform,
            "conversation_id": conversation_id,
            "user_id": user_id,
        })
        try:
            await self.kv.set(LAST_CONTACT_KEY, payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Could not record proactive contact: {exc}")

    async def _get_contact(self) -> Optional[Dict[str, str]]:
        raw = await self.kv.get(LAST_CONTACT_KEY)
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        return data

    # ── main tick ──────────────────────────────────────────────────────────────

    async def run_once(self, now: Optional[datetime] = None) -> None:
        now = now or datetime.now()
        if self.config.reminders_enabled:
            await self._dispatch_reminders(now)
        if self.config.enabled:
            await self._maybe_greet(now)

    # ── reminders ──────────────────────────────────────────────────────────────

    async def _dispatch_reminders(self, now: datetime) -> None:
        tone = _tone_for(self.persona_getter())
        for reminder in await self.reminder_store.get_due(now):
            message = _format_reminder(tone, reminder.content)
            delivered = False
            if reminder.platform and reminder.conversation_id:
                delivered = await self._deliver(
                    reminder.platform, reminder.conversation_id,
                    reminder.user_id, message,
                )
            else:
                contact = await self._get_contact()
                if contact:
                    delivered = await self._deliver(
                        contact["platform"], contact["conversation_id"],
                        contact.get("user_id") or reminder.user_id, message,
                    )
            await self._record("reminder", "Reminder", message)
            await self.reminder_store.mark_sent(reminder.reminder_id)
            logger.info(
                "Reminder delivered | id=%s delivered=%s content=%r",
                reminder.reminder_id, delivered, reminder.content[:60],
            )

    # ── greetings ──────────────────────────────────────────────────────────────

    async def _load_plan(self, now: datetime) -> Optional[Dict[str, object]]:
        raw = await self.kv.get(PLAN_KEY_PREFIX + now.strftime("%Y-%m-%d"))
        if not raw:
            return None
        try:
            plan = json.loads(raw)
        except ValueError:
            return None
        return plan if isinstance(plan, dict) else None

    def _make_plan(self, now: datetime) -> Dict[str, object]:
        lo = max(0, self.config.min_per_day)
        hi = max(lo, self.config.max_per_day)
        count = random.randint(lo, hi)
        slots: List[Dict[str, object]] = []
        if count:
            start_hour, end_hour = self._active_window()
            start = now.replace(hour=start_hour, minute=0, second=0, microsecond=0)
            end = now.replace(hour=end_hour, minute=0, second=0, microsecond=0)
            if end <= start:
                end = start + timedelta(hours=1)
            span = int((end - start).total_seconds())
            picks = sorted(random.sample(range(span), min(count, span)))
            for offset in picks:
                when = start + timedelta(seconds=offset)
                slots.append({"time": when.strftime("%H:%M"), "sent": False})
        return {"date": now.strftime("%Y-%m-%d"), "slots": slots}

    def _active_window(self) -> tuple:
        start = self.config.quiet_end % 24
        end = self.config.quiet_start % 24
        if start == end:
            return (8, 22)
        return (start, end)

    async def _maybe_greet(self, now: datetime) -> None:
        if _in_quiet_hours(now, self.config.quiet_start, self.config.quiet_end):
            return
        plan = await self._load_plan(now)
        if plan is None:
            plan = self._make_plan(now)
            await self._save_plan(now, plan)
            if not plan.get("slots"):
                return
        slots = plan.get("slots") or []
        changed = False
        for slot in slots:
            if slot.get("sent"):
                continue
            try:
                hh, mm = str(slot.get("time", "00:00")).split(":")
                scheduled = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            except (ValueError, AttributeError):
                slot["sent"] = True
                changed = True
                continue
            if now < scheduled:
                continue
            if now - scheduled > timedelta(minutes=GREETING_GRACE_MINUTES):
                # Missed while offline/quiet — swallow it rather than spam.
                slot["sent"] = True
                changed = True
                continue
            greeted = await self._send_greeting(now)
            if greeted:
                slot["sent"] = True
                changed = True
        if changed:
            await self._save_plan(now, plan)

    async def _save_plan(self, now: datetime, plan: Dict[str, object]) -> None:
        try:
            await self.kv.set(
                PLAN_KEY_PREFIX + now.strftime("%Y-%m-%d"),
                json.dumps(plan),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Could not persist proactive plan: {exc}")

    async def _send_greeting(self, now: datetime) -> bool:
        contact = await self._get_contact()
        tone = _tone_for(self.persona_getter())
        greeting = random.choice(tone.get("greetings") or _DEFAULT_TONE["greetings"])
        if contact:
            delivered = await self._deliver(
                contact["platform"], contact["conversation_id"],
                contact.get("user_id", "default"), greeting,
            )
            if delivered:
                await self._record("proactive", "Check-in", greeting)
            return delivered
        logger.info("Proactive greeting skipped — no known contact yet")
        return False

    # ── helpers ────────────────────────────────────────────────────────────────

    async def _deliver(
        self, platform: str, conversation_id: str, user_id: str, content: str
    ) -> bool:
        try:
            return bool(await self.send_fn(platform, conversation_id, user_id, content))
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Proactive delivery failed via {platform}: {exc}")
            return False

    async def _record(self, channel: str, title: str, content: str) -> None:
        try:
            await self.notification_store.create(Notification(
                user_id="default",
                channel=channel,
                title=title,
                content=content,
                sent_at=datetime.utcnow(),
            ))
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Could not record notification: {exc}")


__all__ = ["ProactiveEngine", "LAST_CONTACT_KEY"]
