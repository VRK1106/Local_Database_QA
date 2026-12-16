"""Backups of everything the app stores: auth.db, documents/, the vector index and records DB.

A backup is one zip in BACKUP_DIR named YYYY-MM-DD_HHMM_<reason>.zip with a manifest.json
inside (every file with its SHA-256, created_at, who, reason) and a <zip>.sha256 file beside it.
SQLite files are copied with the sqlite3 backup API, so a copy taken while the app runs is
consistent. Secrets (instance/secrets.json, .env) are never included. The newest KEEP backups
are kept; older ones are pruned.

restore() checks every hash first and refuses a backup that does not match, takes a fresh
backup of the current state, then swaps the data in.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from pathlib import Path

from src import config

KEEP = 10
MANIFEST = "manifest.json"
SQLITE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
# Never copied: secrets, and SQLite side files (the backup API copy already holds their content).
_EXCLUDED_NAMES = {"secrets.json", ".env"}
_EXCLUDED_SUFFIXES = {".tmp", "-journal", "-wal", "-shm"}

_lock = threading.Lock()  # one backup or restore at a time


class BackupError(RuntimeError):
    """A backup could not be made, or a restore was refused."""


def default_targets() -> dict[str, Path]:
    """{name in the zip: live path} for the data this app keeps."""
    targets = {
        "auth.db": Path(config.AUTH_DB_PATH),
        "documents": Path(config.DOCUMENTS_DIR),
        "vector_db": Path(config.VECTOR_DB_DIR),
    }
    records = Path(config.RECORDS_DB_PATH)
    if records.resolve().parent != Path(config.VECTOR_DB_DIR).resolve():
        targets["records.db"] = records  # kept outside vector_db by RECORDS_DB_PATH
    return targets


def backup_dir() -> Path:
    return Path(os.environ.get("BACKUP_DIR") or config.BASE_DIR / "backups")


# -------------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _slug(reason: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (reason or "manual").lower()).strip("-")
    return slug[:40] or "manual"


def _excluded(path: Path) -> bool:
    name = path.name.lower()
    return name in _EXCLUDED_NAMES or name.startswith(".env") or any(name.endswith(s) for s in _EXCLUDED_SUFFIXES)


def _is_sqlite(path: Path) -> bool:
    if path.suffix.lower() not in SQLITE_SUFFIXES:
        return False
    with open(path, "rb") as f:
        return f.read(16) == b"SQLite format 3\x00"


def _copy_sqlite(src: Path, dst: Path) -> None:
    """Consistent copy of a live SQLite database."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    target = sqlite3.connect(str(dst))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def _copy_file(src: Path, dst: Path) -> None:
    if _is_sqlite(src):
        _copy_sqlite(src, dst)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def _stage(targets: dict[str, Path], staging: Path) -> None:
    for arc, live in targets.items():
        if live.is_file():
            if not _excluded(live):
                _copy_file(live, staging / arc)
        elif live.is_dir():
            for path in sorted(live.rglob("*")):
                if path.is_file() and not _excluded(path):
                    _copy_file(path, staging / arc / path.relative_to(live))


def _sidecar(zip_path: Path) -> Path:
    return zip_path.with_name(zip_path.name + ".sha256")


# -------------------------------------------------------------------------
# Create, list, verify, prune
# -------------------------------------------------------------------------

def create_backup(reason: str, who: str, *, targets: dict[str, Path] | None = None,
                  directory: Path | None = None, keep: int = KEEP, now: dt.datetime | None = None) -> dict:
    """Zip the data with a manifest; return the backup's info. Raises BackupError on failure."""
    targets = targets or default_targets()
    directory = Path(directory or backup_dir())
    now = now or dt.datetime.now()
    with _lock:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            base = f"{now:%Y-%m-%d_%H%M}_{_slug(reason)}"
            zip_path, n = directory / f"{base}.zip", 1
            while zip_path.exists():
                n += 1
                zip_path = directory / f"{base}_{n}.zip"

            with tempfile.TemporaryDirectory(prefix="ldqa-backup-") as tmp:
                staging = Path(tmp) / "data"
                staging.mkdir()
                _stage(targets, staging)
                files = sorted(p for p in staging.rglob("*") if p.is_file())
                manifest = {
                    "created_at": now.isoformat(timespec="seconds"),
                    "who": who,
                    "reason": reason,
                    "roots": sorted(targets),
                    "files": [{"path": p.relative_to(staging).as_posix(), "size": p.stat().st_size,
                               "sha256": sha256_file(p)} for p in files],
                }
                partial = Path(tmp) / "backup.zip"
                with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr(MANIFEST, json.dumps(manifest, indent=2))
                    for p in files:
                        zf.write(p, p.relative_to(staging).as_posix())
                digest = sha256_file(partial)
                shutil.move(str(partial), zip_path)
            _sidecar(zip_path).write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")
        except BackupError:
            raise
        except Exception as e:
            raise BackupError(f"Backup failed: {type(e).__name__}: {e}") from e
        prune(directory, keep)
    return {"name": zip_path.name, "path": zip_path, "sha256": digest, "files": len(manifest["files"]),
            "size": zip_path.stat().st_size, **{k: manifest[k] for k in ("created_at", "who", "reason")}}


def _all_zips(directory: Path) -> list[Path]:
    """Backups oldest first: by the time in the name, then by write time."""
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.zip"), key=lambda p: (p.name[:15], p.stat().st_mtime_ns, p.name))


def prune(directory: Path | None = None, keep: int = KEEP) -> list[str]:
    """Delete all but the newest `keep` backups. Returns the names deleted."""
    zips = _all_zips(Path(directory or backup_dir()))
    removed = []
    for old in zips[:max(0, len(zips) - keep)]:
        old.unlink(missing_ok=True)
        _sidecar(old).unlink(missing_ok=True)
        removed.append(old.name)
    return removed


def verify_backup(zip_path: Path) -> tuple[bool, list[str]]:
    """Check the zip's SHA-256 against its .sha256 file and every file against the manifest."""
    zip_path = Path(zip_path)
    problems = []
    side = _sidecar(zip_path)
    if not side.exists():
        problems.append("missing .sha256 file")
    elif side.read_text(encoding="utf-8").split()[0] != sha256_file(zip_path):
        problems.append("zip SHA-256 does not match")
    try:
        with zipfile.ZipFile(zip_path) as zf:
            manifest = json.loads(zf.read(MANIFEST))
            listed = {f["path"]: f["sha256"] for f in manifest["files"]}
            present = set(zf.namelist()) - {MANIFEST}
            if present != set(listed):
                problems.append("files differ from the manifest")
            for name in sorted(present & set(listed)):
                if hashlib.sha256(zf.read(name)).hexdigest() != listed[name]:
                    problems.append(f"hash mismatch: {name}")
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        problems.append(f"unreadable: {type(e).__name__}")
    return not problems, problems


def read_manifest(zip_path: Path) -> dict | None:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            return json.loads(zf.read(MANIFEST))
    except Exception:
        return None


def list_backups(directory: Path | None = None) -> list[dict]:
    """Newest first: name, size, created_at, who, reason, hash_ok."""
    out = []
    for z in reversed(_all_zips(Path(directory or backup_dir()))):
        manifest = read_manifest(z) or {}
        ok, problems = verify_backup(z)
        out.append({"name": z.name, "size": z.stat().st_size, "created_at": manifest.get("created_at"),
                    "who": manifest.get("who"), "reason": manifest.get("reason"), "hash_ok": ok,
                    "problems": problems})
    return out


def find_backup(name: str, directory: Path | None = None) -> Path:
    """The backup with this exact file name; never a path outside the backup folder."""
    directory = Path(directory or backup_dir())
    if not name or Path(name).name != name or not name.endswith(".zip"):
        raise BackupError("Unknown backup.")
    path = directory / name
    if not path.is_file():
        raise BackupError("Unknown backup.")
    return path


# -------------------------------------------------------------------------
# Restore
# -------------------------------------------------------------------------

def _release_index() -> None:
    """Close the Chroma client so Windows lets the index files be replaced."""
    try:
        from src import vectorstore
        vectorstore.close_client()
    except Exception:
        pass


def _swap_dir(live: Path, staged: Path | None) -> None:
    """Replace live's contents with staged's. The old contents are moved aside first and put
    back if the copy fails; the folder itself stays (it may be a Docker volume mount)."""
    live.mkdir(parents=True, exist_ok=True)
    aside = Path(tempfile.mkdtemp(prefix=f".{live.name}-old-", dir=live.parent))
    moved = []
    try:
        for entry in list(live.iterdir()):
            shutil.move(str(entry), aside / entry.name)
            moved.append(entry.name)
        if staged and staged.is_dir():
            for entry in staged.iterdir():
                dest = live / entry.name
                shutil.copytree(entry, dest) if entry.is_dir() else shutil.copy2(entry, dest)
    except Exception:
        for entry in list(live.iterdir()):
            shutil.rmtree(entry, ignore_errors=True) if entry.is_dir() else entry.unlink(missing_ok=True)
        for name in moved:
            shutil.move(str(aside / name), live / name)
        shutil.rmtree(aside, ignore_errors=True)
        raise
    shutil.rmtree(aside, ignore_errors=True)


def _restore_sqlite(staged: Path, live: Path) -> None:
    """Write the staged database into the live file through the backup API."""
    live.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(str(staged))
    target = sqlite3.connect(str(live))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def restore(zip_path: Path, who: str, reason: str, *, targets: dict[str, Path] | None = None,
            directory: Path | None = None) -> dict:
    """Verify, back up the current state, then replace the data with the backup's.

    Returns {"restored": name, "safety_backup": name}. Raises BackupError when a hash does not
    match (nothing is touched) or when the safety backup fails (nothing is touched).
    """
    zip_path = Path(zip_path)
    targets = targets or default_targets()
    ok, problems = verify_backup(zip_path)
    if not ok:
        raise BackupError("Backup failed verification: " + "; ".join(problems))
    safety = create_backup(f"pre-restore {reason}", who, targets=targets, directory=directory)

    with _lock, tempfile.TemporaryDirectory(prefix="ldqa-restore-") as tmp:
        staging = Path(tmp)
        with zipfile.ZipFile(zip_path) as zf:
            for name in zf.namelist():
                if name.startswith(("/", "\\")) or ".." in Path(name).parts or ":" in name:
                    raise BackupError(f"Unsafe path in backup: {name}")
            zf.extractall(staging)
        # The index goes first: it is the part most likely to be held open (Windows), and if it
        # fails nothing else has changed yet. Each folder swap puts its own files back on failure.
        try:
            for arc, live in sorted(targets.items(), key=lambda t: t[0] != "vector_db"):
                staged = staging / arc
                if live.suffix.lower() in SQLITE_SUFFIXES and not live.is_dir():
                    if staged.is_file():
                        _restore_sqlite(staged, live)
                elif arc == "vector_db":
                    from src import vectorstore
                    with vectorstore._chroma_lock:
                        _release_index()
                        _swap_dir(live, staged)
                        vectorstore.invalidate_stats_cache()
                else:
                    _swap_dir(live, staged)
        except Exception as e:
            raise BackupError(f"Restore stopped at '{arc}' ({type(e).__name__}: {e}). The state before the "
                              f"restore is saved as {safety['name']}; restore that backup to undo.") from e
    return {"restored": zip_path.name, "safety_backup": safety["name"]}


# -------------------------------------------------------------------------
# Daily backup on start
# -------------------------------------------------------------------------

def daily_backup(directory: Path | None = None, today: dt.date | None = None, **kw) -> dict | None:
    """One backup per day: skipped when a backup made today already exists."""
    directory = Path(directory or backup_dir())
    today = today or dt.date.today()
    if any(z.name.startswith(f"{today:%Y-%m-%d}_") for z in _all_zips(directory)):
        return None
    return create_backup("daily", "system", directory=directory, **kw)
