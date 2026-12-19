"""A keyring backend for the creds tests: one file for each entry in FAKE_KEYRING_DIR, never the OS credential store.
The tests load it with PYTHON_KEYRING_BACKEND=fake_keyring.FileKeyring and this folder on PYTHONPATH."""
import os
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class FileKeyring(KeyringBackend):
    priority = 1

    def _path(self, service, username):
        return Path(os.environ["FAKE_KEYRING_DIR"]) / f"{service}--{username}"

    def get_password(self, service, username):
        path = self._path(service, username)
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def set_password(self, service, username, password):
        path = self._path(service, username)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(password, encoding="utf-8")

    def delete_password(self, service, username):
        path = self._path(service, username)
        if not path.is_file():
            raise PasswordDeleteError("no entry")
        path.unlink()
