"""Download and SHA-256-verify the official Twiggy Genie v1 dataset."""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

DEFAULT_URL = "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip"
DEFAULT_SHA256 = "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f"
REQUIRED_FILES = ("restaurants.json", "dishes.json", "intents.json")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_dataset(
    raw_dir: Path | None = None,
    extracted_dir: Path | None = None,
    url: str | None = None,
    expected_sha256: str | None = None,
) -> Path:
    root = Path(__file__).resolve().parent.parent
    raw_dir = raw_dir or root / "data" / "raw"
    extracted_dir = extracted_dir or Path(os.getenv("DATASET_DIR", str(root / "data" / "extracted")))
    url = url or os.getenv("DATASET_ZIP_URL", DEFAULT_URL)
    expected_sha256 = (expected_sha256 or os.getenv("DATASET_SHA256", DEFAULT_SHA256)).strip().lower()

    if all((extracted_dir / name).is_file() for name in REQUIRED_FILES):
        return extracted_dir

    raw_dir.mkdir(parents=True, exist_ok=True)
    extracted_dir.mkdir(parents=True, exist_ok=True)
    zip_path = raw_dir / "twiggy_genie_v1.zip"

    if not zip_path.is_file() or (expected_sha256 and sha256_file(zip_path) != expected_sha256):
        req = urllib.request.Request(url, headers={"User-Agent": "twiggy-genie-dataset-fetcher/1.0"})
        tmp_path = zip_path.with_suffix(".zip.part")
        with urllib.request.urlopen(req, timeout=60) as resp, tmp_path.open("wb") as out:
            out.write(resp.read())
        actual = sha256_file(tmp_path)
        if expected_sha256 and actual != expected_sha256:
            tmp_path.unlink(missing_ok=True)
            raise RuntimeError(
                f"Dataset SHA-256 mismatch: expected {expected_sha256}, got {actual}"
            )
        tmp_path.replace(zip_path)

    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.namelist():
            filename = Path(member).name
            if not filename or member.endswith("/"):
                continue
            target = extracted_dir / filename
            with zf.open(member) as src, target.open("wb") as dst:
                dst.write(src.read())

    missing = [name for name in REQUIRED_FILES if not (extracted_dir / name).is_file()]
    if missing:
        raise RuntimeError(f"Dataset extraction missing required files: {missing}")

    return extracted_dir


def main() -> int:
    out_dir = ensure_dataset()
    print(f"Dataset ready at {out_dir}")
    for name in REQUIRED_FILES:
        print(f"  - {name} ({(out_dir / name).stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
