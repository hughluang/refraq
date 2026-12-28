"""Publish only Connect provider files on a dedicated, group-readable POSIX volume."""

import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from uuid import uuid4

from backend.metadata.capture.runtime_store import RuntimeBlocked, protected_read
from backend.metadata.mirrors.standard_target import configured_directory

VOLUME = Path("/var/lib/refraq/connect-credentials")


def credential_volume():
    return configured_directory("REFRAQ_CONNECT_CREDENTIALS_DIR", VOLUME)


BUNDLE = re.compile(r"refraq_[a-f0-9]{24}_[a-f0-9]{32}")

PROVIDER_FILES = frozenset({
    "login.properties", "source.ca", "source.properties", "source.p12",
    "identity.p12", "history.properties", "history.p12",
})


def _sync(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _verify(path, gid, *, directory):
    info = path.lstat()
    if (info.st_uid != os.geteuid() or info.st_gid != gid
            or (directory and (not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o2750))
            or (not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                                   or stat.S_IMODE(info.st_mode) != 0o640))):
        raise RuntimeBlocked("credential_store")


class CredentialStore:
    def __init__(self, volume, gid):
        self.volume = Path(volume)
        self.root = self.volume / "published"
        self.gid = gid
        if self.gid <= 0:
            raise RuntimeBlocked("credential_store")

    def _prepare(self):
        info = self.volume.lstat()
        traverse = stat.S_IXGRP if info.st_gid == self.gid else stat.S_IXOTH
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022 or not info.st_mode & traverse):
            raise RuntimeBlocked("credential_store")
        if not self.root.exists():
            self.root.mkdir(mode=0o700)
            try:
                self._grant(self.root, directory=True)
                _sync(self.volume)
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
            _sync(pending)
            pending.rename(self.root / name)
            _sync(self.root)

    def probe(self):
        try:
            self._prepare()
            name = ".probe-" + uuid4().hex
            try:
                self._publish(name, {"test": b"probe"})
                if (self.root / name / "test").read_bytes() != b"probe":
                    raise OSError("probe mismatch")
            finally:
                if (self.root / name).exists():
                    shutil.rmtree(self.root / name)
            return "pass"
        except (OSError, RuntimeBlocked):
            return "fail"

    def publish(self, bundle):
        try:
            self._prepare()
            if not BUNDLE.fullmatch(bundle.name):
                raise RuntimeBlocked("credential_store")
            files = {path.name: protected_read(path) for path in bundle.iterdir()
                     if path.name in PROVIDER_FILES}
            if not {"login.properties", "source.ca"} <= files.keys():
                raise RuntimeBlocked("credential_store")
            dest = self.root / bundle.name
            if not dest.exists():
                self._publish(bundle.name, files)
            _verify(dest, self.gid, directory=True)
            if set(files) != {path.name for path in dest.iterdir()}:
                raise RuntimeBlocked("credential_store")
            for key, data in files.items():
                path = dest / key
                _verify(path, self.gid, directory=False)
                if path.stat().st_size != len(data) or path.read_bytes() != data:
                    raise RuntimeBlocked("credential_store")
        except OSError:
            raise RuntimeBlocked("credential_store") from None

    def retire(self, work, connector, *, keep=None):
        """Only remove completed revisions belonging to this locked Source."""
        try:
            self._prepare()
            for root in (self.root, work):
                for path in root.iterdir():
                    if (BUNDLE.fullmatch(path.name) and path.name.startswith(connector + "_")
                            and path.name != keep):
                        if root == self.root:
                            _verify(path, self.gid, directory=True)
                        shutil.rmtree(path)
                        _sync(root)
        except OSError:
            raise RuntimeBlocked("credential_store") from None
