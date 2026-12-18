import datetime
import json
import shutil
import tempfile
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import logging
import pytz

from django.conf import settings
from django.db import connections
from core.models import CoreSettings

logger = logging.getLogger(__name__)


def get_backup_dir() -> Path:
    """Get the backup directory, creating it if necessary."""
    backup_dir = Path(settings.BACKUP_ROOT)
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def _dump_sqlite(output_file: Path) -> None:
    import sqlite3 as _sqlite3
    logger.info("Dumping SQLite database...")
    db_path = Path(settings.DATABASES["default"]["NAME"])

    if not db_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {db_path}")

    src = _sqlite3.connect(str(db_path))
    dst = _sqlite3.connect(str(output_file))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    if not output_file.exists():
        raise RuntimeError("SQLite backup failed: output file not created")

    logger.info(f"SQLite backup completed successfully: {output_file}")


def _restore_sqlite(dump_file: Path) -> None:
    """Restore SQLite database safely using SQLite's online backup API."""
    import sqlite3 as _sqlite3
    logger.info("Restoring SQLite database...")
    db_path = Path(settings.DATABASES["default"]["NAME"])
    backup_current = None

    connections.close_all()

    # Backup current database before overwriting
    if db_path.exists():
        backup_current = db_path.with_suffix(".db.bak")
        src_cur = _sqlite3.connect(str(db_path))
        dst_cur = _sqlite3.connect(str(backup_current))
        try:
            src_cur.backup(dst_cur)
        finally:
            dst_cur.close()
            src_cur.close()
        logger.info(f"Backed up current database to {backup_current}")

    # Ensure parent directory exists
    db_path.parent.mkdir(parents=True, exist_ok=True)

    # Restore via sqlite3.backup() so WAL/SHM state stays consistent
    src = _sqlite3.connect(str(dump_file))
    dst = _sqlite3.connect(str(db_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    # Verify the restore worked by checking if the file is a readable SQLite database
    try:
        conn = _sqlite3.connect(str(db_path))
        conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        conn.close()
    except _sqlite3.DatabaseError as exc:
        logger.error(f"SQLite verification failed: {exc}")
        if backup_current and backup_current.exists():
            connections.close_all()
            for suffix in ("-wal", "-shm"):
                wal_path = Path(f"{db_path}{suffix}")
                if wal_path.exists():
                    wal_path.unlink()
            shutil.copy2(backup_current, db_path)
            logger.info("Restored original database from backup")
        raise RuntimeError(f"SQLite restore verification failed: {exc}") from exc
    finally:
        connections.close_all()

    logger.info("SQLite restore completed successfully")


def create_backup() -> Path:
    """
    Create a backup archive containing database dump and data directories.
    Returns the path to the created backup file.
    """
    backup_dir = get_backup_dir()

    # Use system timezone for filename (user-friendly), but keep internal timestamps as UTC
    system_tz_name = CoreSettings.get_system_time_zone()
    try:
        system_tz = pytz.timezone(system_tz_name)
        now_local = datetime.datetime.now(datetime.UTC).astimezone(system_tz)
        timestamp = now_local.strftime("%Y.%m.%d.%H.%M.%S")
    except Exception as e:
        logger.warning(f"Failed to use system timezone {system_tz_name}: {e}, falling back to UTC")
        timestamp = datetime.datetime.now(datetime.UTC).strftime("%Y.%m.%d.%H.%M.%S")

    backup_name = f"dispatcharr-backup-{timestamp}.zip"
    backup_file = backup_dir / backup_name

    logger.info(f"Creating backup: {backup_name}")

    with tempfile.TemporaryDirectory(prefix="dispatcharr-backup-") as temp_dir:
        temp_path = Path(temp_dir)

        db_dump_file = temp_path / "database.sqlite3"
        _dump_sqlite(db_dump_file)
        db_type = "sqlite"

        # Create ZIP archive with compression and ZIP64 support for large files
        with ZipFile(backup_file, "w", compression=ZIP_DEFLATED, allowZip64=True) as zip_file:
            # Add database dump
            zip_file.write(db_dump_file, db_dump_file.name)

            # Add metadata
            metadata = {
                "format": "dispatcharr-backup",
                "version": 2,
                "database_type": db_type,
                "database_file": db_dump_file.name,
                "created_at": datetime.datetime.now(datetime.UTC).isoformat(),
            }
            zip_file.writestr("metadata.json", json.dumps(metadata, indent=2))

    logger.info(f"Backup created successfully: {backup_file}")
    return backup_file


def restore_backup(backup_file: Path) -> None:
    """
    Restore from a backup archive.
    WARNING: This will overwrite the database!
    """
    if not backup_file.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_file}")

    logger.info(f"Restoring from backup: {backup_file}")

    with tempfile.TemporaryDirectory(prefix="dispatcharr-restore-") as temp_dir:
        temp_path = Path(temp_dir)

        # Extract backup
        logger.debug("Extracting backup archive...")
        with ZipFile(backup_file, "r") as zip_file:
            zip_file.extractall(temp_path)

        # Read metadata
        metadata_file = temp_path / "metadata.json"
        if not metadata_file.exists():
            raise ValueError("Invalid backup: missing metadata.json")

        with open(metadata_file) as f:
            metadata = json.load(f)

        # Restore database
        _restore_database(temp_path, metadata)

    logger.info("Restore completed successfully")


def _restore_database(temp_path: Path, metadata: dict) -> None:
    """Restore database from backup."""
    db_type = metadata.get("database_type", "sqlite")
    db_file = metadata.get("database_file", "database.sqlite3")
    dump_file = (temp_path / db_file).resolve()

    if not dump_file.is_relative_to(temp_path.resolve()):
        raise ValueError(f"Invalid backup: unsafe database_file path {db_file}")

    if not dump_file.exists():
        raise ValueError(f"Invalid backup: missing {db_file}")

    if db_type != "sqlite":
        raise ValueError(
            f"Database type mismatch: backup is {db_type}, "
            f"but current database is sqlite"
        )

    _restore_sqlite(dump_file)


def list_backups() -> list[dict]:
    """List all available backup files with metadata."""
    backup_dir = get_backup_dir()
    backups = []

    for backup_file in sorted(backup_dir.glob("dispatcharr-backup-*.zip"), reverse=True):
        # Use UTC timezone so frontend can convert to user's local time
        created_time = datetime.datetime.fromtimestamp(backup_file.stat().st_mtime, datetime.UTC)
        backups.append({
            "name": backup_file.name,
            "size": backup_file.stat().st_size,
            "created": created_time.isoformat(),
        })

    return backups


def delete_backup(filename: str) -> None:
    """Delete a backup file."""
    backup_dir = get_backup_dir()
    backup_file = backup_dir / filename

    if not backup_file.exists():
        raise FileNotFoundError(f"Backup file not found: {filename}")

    if not backup_file.is_file():
        raise ValueError(f"Invalid backup file: {filename}")

    backup_file.unlink()
    logger.info(f"Deleted backup: {filename}")
