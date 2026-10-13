"""Persistent daily jitter; slot IDs retain the existing deduplication key."""
from datetime import datetime, timedelta, time
import hashlib
import hmac
import secrets
from zoneinfo import ZoneInfo

from .model import Blocked, require
from .storage import lock, private_dir, read_json, save_json

ZONE = ZoneInfo('Pacific/Auckland')
HOURS = (8, 14, 20)
JITTER_SECONDS = 15 * 60
ADMISSION_SECONDS = 5 * 60


class Schedule:
    def __init__(self, seed):
        require(isinstance(seed, bytes) and len(seed) == 32, 'invalid_schedule_seed')
        self.seed = seed

    @classmethod
    def load(cls, state):
        state = private_dir(state)
        path = state / 'schedule.json'
        with lock(state / 'schedule.lock'):
            require(not path.is_symlink(), 'invalid_schedule_state')
            if not path.exists():
                save_json(path, {'schema': 1, 'seed': secrets.token_hex(32)})
            value = read_json(path)
            require(isinstance(value, dict) and set(value) == {'schema', 'seed'}
                    and type(value['schema']) is int and value['schema'] == 1
                    and isinstance(value['seed'], str) and len(value['seed']) == 64,
                    'invalid_schedule_state')
            try:
                seed = bytes.fromhex(value['seed'])
            except ValueError:
                raise Blocked('invalid_schedule_state') from None
            return cls(seed)

    def _offset(self, slot):
        # Persisted randomness gives each date/hour its own offset, without
        # rerolling a pending slot on polls, crashes or restarts.
        digest = hmac.new(self.seed, slot.encode('ascii'), hashlib.sha256).digest()
        return int.from_bytes(digest, 'big') % (2 * JITTER_SECONDS) - JITTER_SECONDS

    def _slots(self, now):
        local = datetime.fromtimestamp(now, ZONE)
        for days in (0, 1):
            day = local.date() + timedelta(days=days)
            for hour in HOURS:
                slot = f'{day.isoformat()}:{hour:02d}'
                nominal = datetime.combine(day, time(hour), ZONE).timestamp()
                planned = nominal + self._offset(slot)
                # Grace is capped at the +15-minute edge. A late restart must
                # never turn a missed check into overnight catch-up.
                end = min(planned + ADMISSION_SECONDS, nominal + JITTER_SECONDS)
                yield slot, planned, end

    def next_check(self, now):
        for _, planned, _ in self._slots(now):
            if planned > now:
                return planned

    def due_slot(self, now):
        for slot, planned, end in self._slots(now):
            if planned <= now < end:
                return slot
        return None
