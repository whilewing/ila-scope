"""Offline-only canonical Profile v2 serialization and atomic file writes."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import tempfile
from typing import Any
from uuid import uuid4

import yaml

from .profile import (
    MAX_PROFILE_BYTES, load_profile, normalize_profile, parse_profile_text, validate_profile,
)


def _public_fields(value: Any, memo: dict[int, Any] | None = None) -> Any:
    if memo is None:
        memo = {}
    identity = id(value)
    if identity in memo:
        return memo[identity]
    if isinstance(value, dict):
        public = {}
        memo[identity] = public
        for key, item in value.items():
            if not (isinstance(key, str) and key.startswith("_")):
                public[key] = _public_fields(item, memo)
        return public
    if isinstance(value, (list, tuple)):
        public_list = []
        memo[identity] = public_list
        public_list.extend(_public_fields(item, memo) for item in value)
        return public_list
    return value


def clean_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Deep-copy into v2 and exclude private/transient keys at every level."""
    return _public_fields(normalize_profile(profile))


def profile_to_yaml(profile: dict[str, Any]) -> str:
    """Validate and serialize a canonical UTF-8-compatible v2 YAML mapping."""
    errors = validate_profile(profile)
    if errors:
        raise ValueError("invalid profile: " + "; ".join(errors))
    try:
        text = yaml.safe_dump(clean_profile(profile), allow_unicode=True, sort_keys=False)
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError(f"profile cannot be serialized as safe YAML: {exc}") from exc
    if len(text.encode("utf-8")) > MAX_PROFILE_BYTES:
        raise ValueError("profile size exceeds 1 MiB")
    errors = validate_profile(yaml.safe_load(text))
    if errors:
        raise ValueError("invalid serialized profile: " + "; ".join(errors))
    return text


def _backup_original(target: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = target.with_name(f"{target.name}.bak.{stamp}.{uuid4().hex}")
    created = False
    try:
        with target.open("rb") as source, backup.open("xb") as destination:
            created = True
            shutil.copyfileobj(source, destination)
            destination.flush()
            os.fsync(destination.fileno())
    except BaseException:
        if created:
            backup.unlink(missing_ok=True)
        raise
    return backup


@contextmanager
def _staged_text(target: Path, text: str) -> Iterator[Path]:
    """Stage/fsync beside the destination; always remove an uncommitted temp."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent,
            prefix=f".{target.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        yield temporary_path
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def save_profile_file(
    profile: dict[str, Any], path: str | Path, overwrite: bool = False
) -> str:
    """Atomically save v2 YAML; explicit overwrites first get a unique backup."""
    if type(overwrite) is not bool:
        raise ValueError("overwrite permission must be an explicit boolean")
    target = Path(path).expanduser().absolute()
    if target.suffix.lower() not in (".yaml", ".yml"):
        raise ValueError("profile path must end with .yaml or .yml")
    text = profile_to_yaml(profile)
    if target.is_symlink():
        raise ValueError("profile destination must not be a symlink")
    if target.exists() and not overwrite:
        raise FileExistsError(target)
    with _staged_text(target, text) as temporary_path:
        if overwrite and target.exists():
            _backup_original(target)
            os.replace(temporary_path, target)
        else:
            # link is atomic and fails rather than clobbering a concurrent creator.
            os.link(temporary_path, target)
    return str(target)


def import_profile_text(
    text: str, filename: str, profiles_dir: str | Path, overwrite: bool = False
) -> tuple[dict[str, Any], str]:
    """Validate an uploaded basename + UTF-8 YAML before creating any files.

    The returned profile retains a legacy migration warning for the UI. Its
    persisted v2 YAML contains only public fields, like an explicit save.
    """
    if (
        not isinstance(filename, str) or not filename
        or any(char in filename for char in '/\\:<>"|?*')
        or any(ord(char) < 32 for char in filename)
        or PureWindowsPath(filename).is_reserved()
        or Path(filename).name != filename
        or Path(filename).suffix.lower() not in (".yaml", ".yml")
    ):
        raise ValueError("import filename must be a .yaml or .yml basename")
    profile = parse_profile_text(text)
    saved = save_profile_file(profile, Path(profiles_dir) / filename, overwrite=overwrite)
    return profile, saved


def remember_profile(path: str | Path, remember_file: str | Path) -> None:
    """Atomically remember a successfully loaded/validated profile as UTF-8 JSON."""
    profile_path = Path(path).expanduser().resolve()
    if profile_path.suffix.lower() not in (".yaml", ".yml"):
        raise ValueError("profile path must end with .yaml or .yml")
    errors = validate_profile(load_profile(profile_path))
    if errors:
        raise ValueError("invalid remembered profile: " + "; ".join(errors))
    target = Path(remember_file).expanduser().absolute()
    if target.resolve() == profile_path:
        raise ValueError("remember_file must not replace the profile itself")
    text = json.dumps({"profile_path": str(profile_path)}, ensure_ascii=False) + "\n"
    with _staged_text(target, text) as temporary_path:
        os.replace(temporary_path, target)


def load_remembered_profile(remember_file: str | Path, fallback_path: str | Path) -> Path:
    """Return a valid remembered profile or the absolute fallback, without writes."""
    fallback = Path(fallback_path).expanduser().resolve()
    try:
        with Path(remember_file).expanduser().open("rb") as stream:
            raw = stream.read(MAX_PROFILE_BYTES + 1)
        if len(raw) > MAX_PROFILE_BYTES:
            return fallback
        data = json.loads(raw.decode("utf-8"))
        remembered = data.get("profile_path") if isinstance(data, dict) else None
        if not isinstance(remembered, str) or not remembered.strip():
            return fallback
        path = Path(remembered).expanduser()
        if not path.is_absolute():
            return fallback
        path = path.resolve()
        if path.suffix.lower() not in (".yaml", ".yml") or validate_profile(load_profile(path)):
            return fallback
        return path
    except (OSError, ValueError, yaml.YAMLError):
        return fallback
