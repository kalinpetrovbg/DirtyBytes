"""Per-scan index. Only read file content when two sizes match."""
from hashlib import sha256


def fingerprint(path, snapshot, signature, stop):
    if signature(path) != snapshot:
        return None
    digest = sha256()
    with path.open("rb") as handle:
        while not stop.is_set():
            chunk = handle.read(4 * 1024 * 1024)
            if not chunk:
                return digest.digest() if signature(path) == snapshot else None
            digest.update(chunk)
    return None


class DuplicateIndex:
    def __init__(self, signature, stop):
        self.signature = signature
        self.stop = stop
        self.first = {}
        self.matches = {}

    def lookup(self, path, snapshot, kind):
        bucket = (kind, snapshot[0])
        if bucket not in self.first:
            return None, None
        first = self.first[bucket]
        if first is not None:
            original, info, record = first
            self.first[bucket] = None
            try:
                digest = fingerprint(original, info, self.signature, self.stop)
            except OSError:
                digest = None
            if digest is not None:
                self.matches[bucket, digest] = record
        digest = fingerprint(path, snapshot, self.signature, self.stop)
        if digest is None:
            return None, None
        return digest, self.matches.get((bucket, digest))

    def remember(self, path, snapshot, kind, digest, record):
        bucket = (kind, snapshot[0])
        if digest is None:
            self.first.setdefault(bucket, (path, snapshot, record))
        else:
            self.matches.setdefault((bucket, digest), record)
