"""Publish only Connect provider files on a dedicated, group-readable POSIX volume."""

import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from uuid import uuid4

from backend.metadata.capture.runtime_store import RuntimeBlocked


VOLUME = Path("/var/lib/refraq/connect-credentials")


def credential_volume():
    return Path(os.environ.get("REFRAQ_CONNECT_CREDENTIALS_DIR") or VOLUME)


BUNDLE = re.compile(r"refraq_[a-f0-9]{24}_[a-f0-9]{32}")

PROVIDER_FILES = frozenset(
    {
        "login.properties",
        "source.ca",
        "source.properties",
        "source.p12",
        "identity.p12",
        "history.properties",
        "history.p12",
    }
)


def sync_directory(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _verify(path, gid, *, directory):
    info = path.lstat()
    if (
        info.st_uid != os.geteuid()
        or info.st_gid != gid
        or (directory and (not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o2750))
        or (
            not directory
            and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o640)
        )
    ):
        raise RuntimeBlocked("credential_store")


class CredentialStore:
    def __init__(self, volume, gid):
        self.volume = Path(volume)
        self.root = self.volume / "published"
        self.gid = gid
        if self.gid <= 0:
            raise RuntimeBlocked("credential_store")

    def prepare(self):
        info = self.volume.lstat()
        traverse = stat.S_IXGRP if info.st_gid == self.gid else stat.S_IXOTH
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
            or not info.st_mode & traverse
        ):
            raise RuntimeBlocked("credential_store")
        if not self.root.exists():
            self.root.mkdir(mode=0o700)
            try:
                self._grant(self.root, directory=True)
                sync_directory(self.volume)
            except (OSError, RuntimeBlocked):
                self.root.rmdir()
                raise
        _verify(self.root, self.gid, directory=True)

    def _grant(self, path, *, directory):
        os.chown(path, -1, self.gid, follow_symlinks=False)
        path.chmod(0o2750 if directory else 0o640)
        _verify(path, self.gid, directory=directory)

    def _publish(self, name, files):
        # A private temporary parent prevents readers seeing a partial revision.
        with tempfile.TemporaryDirectory(dir=self.root) as temporary:
            pending = Path(temporary) / "bundle"
            pending.mkdir(mode=0o700)
            for key, data in files.items():
                path = pending / key
                with path.open("xb") as stream:
                    stream.write(data)
                    stream.flush()
                    self._grant(path, directory=False)
                    os.fsync(stream.fileno())
            self._grant(pending, directory=True)
            sync_directory(pending)
            pending.rename(self.root / name)
            sync_directory(self.root)

    def probe(self, verify):
        try:
            self.prepare()
            name = ".probe-" + uuid4().hex
            try:
                content = b"valid=true\ninvalid=invalid\n"
                self._publish(name, {"probe.properties": content})
                if (self.root / name / "probe.properties").read_bytes() != content:
                    raise OSError("probe mismatch")
                verify(name)
            finally:
                if (self.root / name).exists():
                    shutil.rmtree(self.root / name)
            return "pass"
        except (OSError, RuntimeBlocked):
            return "fail"

    def inspect(self, name):
        self.prepare()
        dest = self.root / name
        if not dest.exists():
            return None
        _verify(dest, self.gid, directory=True)
        files = {}
        for path in dest.iterdir():
            _verify(path, self.gid, directory=False)
            if path.name not in PROVIDER_FILES or path.stat().st_size > 1048576:
                raise RuntimeBlocked("credential_store")
            files[path.name] = path.read_bytes()
        return files

    def install(self, name, files, *, repair=False):
        current = self.inspect(name)
        if repair and current is not None and current.items() < files.items():
            self.remove(name)
            current = None
        if current is None:
            self._publish(name, files)
        if self.inspect(name) != files:
            raise RuntimeBlocked("credential_revision_conflict")

    def remove(self, name):
        present = self.inspect(name) is not None
        # Retries can finish an interrupted removal before returning a receipt.
        private = self.volume / (".retiring-" + name)
        if present:
            (self.root / name).rename(private)
            sync_directory(self.root)
            sync_directory(self.volume)
        if private.exists():
            shutil.rmtree(private)
            sync_directory(self.volume)
