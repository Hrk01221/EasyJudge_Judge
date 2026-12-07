"""Test data storage: content-addressed folders under DATA_DIR/tests/<sha256>/.

The same tests always get the same hash, and a re-upload with any change
gets a new folder. Judges in progress keep reading the old folder, so
replacing tests never breaks a running submission.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from . import config

TEST_NAME = re.compile(r"^(\d{1,4})\.(in|ans)$")


class TestsetError(ValueError):
    pass


def tests_dir(testset_hash: str) -> Path:
    return config.DATA_DIR / "tests" / testset_hash


def _hash_files(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for name in sorted(files, key=lambda n: (int(TEST_NAME.match(n).group(1)), n)):
        h.update(name.encode() + b"\0" + str(len(files[name])).encode() + b"\0")
        h.update(files[name])
    return h.hexdigest()


def store(files: dict[str, bytes]) -> tuple[str, int]:
    """Validate N.in/N.ans pairs, write them, return (hash, test_count)."""
    numbers = {int(TEST_NAME.match(n).group(1)) for n in files}
    if not numbers:
        raise TestsetError("no tests found: expected files named 1.in, 1.ans, 2.in, 2.ans, ...")
    for n in sorted(numbers):
        if f"{n}.in" not in files or f"{n}.ans" not in files:
            raise TestsetError(f"test {n} needs both {n}.in and {n}.ans")
    if sorted(numbers) != list(range(1, len(numbers) + 1)):
        raise TestsetError(f"tests must be numbered 1..{len(numbers)} with no gaps")

    digest = _hash_files(files)
    final = tests_dir(digest)
    if final.is_dir():                      # identical tests already stored
        return digest, len(numbers)

    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".upload-", dir=final.parent))
    try:
        for name, data in files.items():
            (tmp / name).write_bytes(data)
            os.chmod(tmp / name, 0o644)
        os.chmod(tmp, 0o755)
        os.rename(tmp, final)               # atomic: never a half-written folder
    except FileExistsError:                 # someone stored the same tests meanwhile
        shutil.rmtree(tmp, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return digest, len(numbers)


def store_zip(data: bytes) -> tuple[str, int]:
    """Accept a zip of N.in / N.ans files (at the top level or in one folder)."""
    if len(data) > config.MAX_TESTS_ZIP_BYTES:
        raise TestsetError(f"zip is larger than {config.MAX_TESTS_ZIP_BYTES // 2**20} MB")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise TestsetError("not a valid zip file")

    files: dict[str, bytes] = {}
    total = 0
    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = Path(info.filename).name     # ignore folders inside the zip
            if name.startswith(".") or info.filename.startswith("__MACOSX"):
                continue
            if not TEST_NAME.match(name):
                raise TestsetError(f"unexpected file '{info.filename}': only N.in and N.ans allowed")
            if name in files:
                raise TestsetError(f"'{name}' appears twice in the zip")
            total += info.file_size
            if total > config.MAX_TESTS_TOTAL_BYTES:
                raise TestsetError(f"tests unpack to more than {config.MAX_TESTS_TOTAL_BYTES // 2**20} MB")
            files[name] = zf.read(info)
    return store(files)


def store_folder(folder: Path) -> tuple[str, int]:
    files = {p.name: p.read_bytes() for p in folder.iterdir()
             if p.is_file() and TEST_NAME.match(p.name)}
    return store(files)


def read_samples(testset_hash: str | None, count: int, limit: int = 4096) -> list[dict]:
    if not testset_hash or count <= 0:
        return []
    d = tests_dir(testset_hash)
    out = []
    for n in range(1, count + 1):
        inp, ans = d / f"{n}.in", d / f"{n}.ans"
        if not inp.exists():
            break
        out.append({"input": inp.read_bytes()[:limit].decode("utf-8", "replace"),
                    "output": ans.read_bytes()[:limit].decode("utf-8", "replace")})
    return out
