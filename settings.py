import argparse
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


SESSION_AGE = 8 * 60 * 60


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=1,
                          maxmem=64 * 1024 * 1024).hex()


class Settings:
    def __init__(self):
        self.state = Path(os.getenv("VIDEO_SETTINGS_FILE", "/data/emby.json"))
        self.path = self.state.with_name(self.state.name + ".setup.json")
        legacy_admin = os.getenv("VIDEO_SETUP_TOKEN", "").strip()
        self.token = os.getenv("VIDEO_MCP_TOKEN", "").strip()
        self.public_url = os.getenv("VIDEO_PUBLIC_MCP_URL", "").strip()
        mode = os.getenv("VIDEO_SETUP_MODE", "auto")
        if mode not in {"auto", "enabled", "disabled"}:
            raise RuntimeError("Invalid VIDEO_SETUP_MODE")
        self.enabled = mode == "enabled" or (
            mode == "auto" and (legacy_admin or not self.token or self.path.is_file())
        )
        if self.enabled:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with self.lock():
                data = self.read()
                previous = data.copy()
                if not self.token and not data.get("mcp_token"):
                    data["mcp_token"] = secrets.token_urlsafe(32)
                self.token = self.token or data["mcp_token"]
                old_code = data.pop("admin", None) or legacy_admin
                if not data.get("password") and not data.get("claim_code"):
                    data["claim_code"] = old_code if old_code and old_code != self.token else secrets.token_urlsafe(32)
                if data != previous:
                    self.write(data)
        elif not self.token:
            raise RuntimeError("Set VIDEO_MCP_TOKEN when setup is disabled")

    @contextmanager
    def lock(self):
        fd = os.open(str(self.path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def read(self):
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}

    def write(self, data):
        fd, temporary = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "w") as output:
                json.dump(data, output)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def update(self, name, value):
        with self.lock():
            data = self.read()
            data[name] = value
            self.write(data)

    def claim(self, code, password):
        data = self.read()
        expected = data.get("claim_code")
        if not expected or not hmac.compare_digest(digest(code), digest(expected)):
            return None
        salt = secrets.token_hex(16)
        hashed = password_hash(password, salt)
        with self.lock():
            data = self.read()
            if data.get("claim_code") != expected:
                return None
            data.pop("claim_code")
            data.pop("claim_code_in_logs", None)
            data["password"] = {"salt": salt, "hash": hashed}
            return self.new_session(data)

    def login(self, password):
        credentials = self.read().get("password")
        if not credentials or not hmac.compare_digest(
            password_hash(password, credentials["salt"]), credentials["hash"]
        ):
            return None
        with self.lock():
            data = self.read()
            if data.get("password") != credentials:
                return None
            return self.new_session(data)

    def new_session(self, data):
        token = secrets.token_urlsafe(32)
        now = time.time()
        sessions = {key: expiry for key, expiry in data.get("sessions", {}).items() if expiry > now}
        data["sessions"] = dict(list(sessions.items())[-15:])
        data["sessions"][digest(token)] = now + SESSION_AGE
        self.write(data)
        return token

    def authorized(self, token):
        return bool(token and self.read().get("sessions", {}).get(digest(token), 0) > time.time())

    def logout(self, token):
        with self.lock():
            data = self.read()
            data.get("sessions", {}).pop(digest(token), None)
            self.write(data)

    def take_startup_code(self):
        with self.lock():
            data = self.read()
            code = data.get("claim_code")
            if not code or data.get("startup_code_shown"):
                return None
            data["startup_code_shown"] = True
            data["claim_code_in_logs"] = True
            self.write(data)
            return code

    def reset_admin(self):
        with self.lock():
            data = self.read()
            data.pop("password", None)
            data.pop("sessions", None)
            data.pop("claim_code_in_logs", None)
            data["startup_code_shown"] = True
            data["claim_code"] = secrets.token_urlsafe(32)
            self.write(data)
            return data["claim_code"]

    def connection(self, name):
        if self.enabled:
            stored = self.read().get(name)
            if stored:
                return stored
            if name == "emby" and self.state.is_file():
                return json.loads(self.state.read_text())
        if name == "emby":
            return {
                "url": os.getenv("EMBY_BASE_URL", "").strip(),
                "user": os.getenv("EMBY_USER_ID", "").strip(),
                "token": os.getenv("EMBY_TOKEN", "").strip(),
            }
        return {
            "url": os.getenv("MOVIEPILOT_MCP_URL", "").strip(),
            "token": os.getenv("MOVIEPILOT_API_KEY", "").strip(),
        }


if __name__ == "__main__":
    settings = Settings()
    if not settings.enabled:
        raise SystemExit("Web setup is disabled")
    parser = argparse.ArgumentParser()
    parser.add_argument("action", nargs="?", default="claim-code", choices=("claim-code", "reset-admin"))
    args = parser.parse_args()
    if args.action == "reset-admin":
        print(settings.reset_admin())
    else:
        code = settings.read().get("claim_code")
        if not code:
            raise SystemExit("Administrator already initialized. Use reset-admin to recover access.")
        print(code)
