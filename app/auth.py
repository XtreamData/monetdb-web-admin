"""Passwords, sessions and roles."""
import base64
import collections
import hashlib
import hmac
import logging
import secrets
import threading
import time

import collector as c
import store

log = logging.getLogger("webadmin.auth")

ROLES = {"viewer": 1, "admin": 2}
MIN_PASSWORD, MAX_PASSWORD = 12, 200
IDLE_SECONDS = 2 * 3600                       # without use
LIFE_SECONDS = 12 * 3600                      # in any case
TRIES_PER_PERSON, TRIES_PER_ADDRESS, TRY_WINDOW = 5, 20, 600
_N, _R, _P = 2 ** 15, 8, 1
_hashing = threading.Semaphore(2)             # each hash takes 32 MB


def _scrypt(password, salt, n=_N, r=_R, p=_P):
    with _hashing:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=2 ** 27, dklen=32)


def hash_password(password):
    salt = secrets.token_bytes(16)
    b = base64.b64encode
    return f"scrypt${_N}${_R}${_P}${b(salt).decode()}${b(_scrypt(password, salt)).decode()}"


def check_password(password, stored):
    _, n, r, p, salt, digest = stored.split("$")
    got = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
    return hmac.compare_digest(got, base64.b64decode(digest))


def password_problem(password, user_name=""):
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if len(password) > MAX_PASSWORD:
        return f"Use at most {MAX_PASSWORD} characters."
    if len(set(password)) < 5 or (user_name and user_name.lower() in password.lower()):
        return "Choose a password that is harder to guess."
    return None


def temporary_password():
    letters = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(letters) for _ in range(5)) for _ in range(4))


class Auth:
    def __init__(self):
        self.lock = threading.RLock()
        self.sessions = {}                    # hash of the cookie -> session
        self.users = {}                       # kept in memory, so sign-in works while MonetDB is down
        self.loaded = False
        self.failures = collections.defaultdict(collections.deque)
        self.unsaved = collections.deque(maxlen=5000)
        self._nobody = hash_password(secrets.token_hex(16))

    def load(self):
        found = {u["user_id"]: u for u in store.users()}
        with self.lock:
            self.users, self.loaded = found, True

    def note(self, entry):
        """Writes to the audit log, or keeps the entry until MonetDB is back."""
        log.info("audit %s %s %s", entry["user"], entry["action"], entry["outcome"])
        self.unsaved.append(entry)
        self.save_notes()

    def save_notes(self):
        with self.lock:
            batch = list(self.unsaved)
            if not batch:
                return
            try:
                store.add_audit(batch)
            except Exception as e:
                log.warning("audit log not reachable, keeping %d entries: %s", len(batch), e)
                return
            for _ in batch:
                self.unsaved.popleft()

    # wrong attempts
    def _recent(self, key, now):
        q = self.failures[key]
        while q and q[0] < now - TRY_WINDOW:
            q.popleft()
        if not q:
            self.failures.pop(key, None)
        return len(q)

    def blocked(self, name, address):
        now = time.monotonic()
        with self.lock:
            return (self._recent((name, address), now) >= TRIES_PER_PERSON
                    or self._recent(address, now) >= TRIES_PER_ADDRESS)

    def sign_in(self, name, password, address):
        """Returns (cookie, user), or (None, None) if the name or password is wrong."""
        name = name.strip().lower()
        with self.lock:                       # counted before checking, so parallel guesses count too
            for key in ((name, address), address):
                self.failures[key].append(time.monotonic())
            user = next((u for u in self.users.values() if u["user_name"] == name), None)
        good = check_password(password[:MAX_PASSWORD], user["password_hash"] if user else self._nobody)
        if not (good and user and user["is_enabled"]):
            return None, None
        with self.lock:
            self.failures.pop((name, address), None)
            if self.failures.get(address):
                self.failures[address].pop()
        return self.start_session(user["user_id"]), user

    def start_session(self, user_id):
        cookie, now = secrets.token_urlsafe(32), time.monotonic()
        with self.lock:
            self.sessions = {k: s for k, s in self.sessions.items() if self._alive(s, now)}
            self.sessions[self._key(cookie)] = {"user_id": user_id, "started": now, "used": now}
        return cookie

    @staticmethod
    def _key(cookie):
        return hashlib.sha256(cookie.encode()).hexdigest()

    @staticmethod
    def _alive(s, now):
        return now - s["used"] < IDLE_SECONDS and now - s["started"] < LIFE_SECONDS

    def user_for(self, cookie, in_use):
        if not cookie:
            return None
        now = time.monotonic()
        with self.lock:
            s = self.sessions.get(self._key(cookie))
            if s is None or not self._alive(s, now):
                self.sessions.pop(self._key(cookie), None)
                return None
            user = self.users.get(s["user_id"])   # role and access are looked up every time
            if user is None or not user["is_enabled"]:
                return None
            if in_use:
                s["used"] = now
            return user

    def end_session(self, cookie):
        with self.lock:
            self.sessions.pop(self._key(cookie or ""), None)

    def end_sessions_of(self, user_id):
        with self.lock:
            self.sessions = {k: s for k, s in self.sessions.items() if s["user_id"] != user_id}

    def other_admins(self, user_id):
        with self.lock:
            return sum(u["user_role"] == "admin" and u["is_enabled"] and u["user_id"] != user_id
                       for u in self.users.values())


def entry(user, action, outcome="succeeded", detail=None, error=None, address=None):
    return {"at": c.utcnow(), "user": user[:255], "action": action, "outcome": outcome, "detail": detail,
            "error": error, "address": address}
