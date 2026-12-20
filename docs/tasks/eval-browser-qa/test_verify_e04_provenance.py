"""Synthetic fixtures only; no repository or runtime changes are required."""

import hashlib
from pathlib import Path
import tempfile
import unittest

from verify_e04_provenance import verify


class ProvenanceTests(unittest.TestCase):
    def test_matching_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "fixture").write_bytes(b"baseline")
            self.assertEqual(verify(root, {"fixture": hashlib.sha256(b"baseline").hexdigest()}), [])

    def test_changed_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "fixture").write_bytes(b"changed")
            self.assertEqual(
                verify(root, {"fixture": hashlib.sha256(b"baseline").hexdigest()}),
                ["SHA-256 mismatch: fixture"],
            )

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(
                verify(Path(directory), {"fixture": "0" * 64}),
                ["missing/unreadable file: fixture"],
            )

    def test_parent_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(
                verify(Path(directory), {"../outside": "0" * 64}),
                ["invalid fingerprint entry: ../outside"],
            )


if __name__ == "__main__":
    unittest.main()
