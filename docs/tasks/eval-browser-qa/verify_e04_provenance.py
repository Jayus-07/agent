"""Read-only source/BUILD_ID check; does not attest runtime or build provenance."""

import argparse
import hashlib
import json
import re
from pathlib import Path, PurePosixPath


def verify(root: Path, pins: dict[str, str]) -> list[str]:
    root = root.resolve(strict=True)
    errors = []
    if not pins:
        return ["no file fingerprints"]
    for name, expected in pins.items():
        rel = PurePosixPath(name)
        if (not re.fullmatch(r"[A-Za-z0-9._/-]+", name) or rel.is_absolute()
                or ".." in rel.parts or name != rel.as_posix()
                or not re.fullmatch(r"[0-9a-f]{64}", expected)):
            errors.append(f"invalid fingerprint entry: {name}")
            continue
        try:
            path = (root / name).resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_file():
                errors.append(f"not a contained regular file: {name}")
                continue
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
            actual = digest.hexdigest()
        except OSError:
            errors.append(f"missing/unreadable file: {name}")
            continue
        if actual != expected:
            errors.append(f"SHA-256 mismatch: {name}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    manifest_path = Path(__file__).with_name("E04-PROVENANCE-20261207.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors = verify(args.root, manifest["file_sha256"])
    if errors:
        print("\n".join(errors))
        return 1
    print(f"LOCAL_FINGERPRINTS_MATCH ({len(manifest['file_sha256'])} files)")
    print("E04_RUNTIME_BLOCKED: " + "; ".join(manifest["runtime_gaps"]))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
