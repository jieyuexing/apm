"""Deploy a project's own translation of a skill in place of the original text.

Opt in from the root ``apm.yml`` (an ``x-`` key, so upstream APM accepts the same
manifest and simply deploys the originals)::

    x-i18n:
      locale: zh-CN
      path: skills/i18n

``<path>/<locale>/<skill>.json`` maps each translated file to the SHA-256 of the
original it was made from; the translations sit in ``<path>/<locale>/<skill>/``.
A skill is translated as a whole or not at all: when any original changed, every
file of that skill deploys in its original language and the install says so.
Only text files the package already ships can be replaced.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath
from typing import Any

from apm_cli.integration.write_seam import write_text_lf

_TEXT_SUFFIXES = frozenset({".md", ".yaml", ".yml"})


def _locale_root() -> Path | None:
    """The configured ``<path>/<locale>`` directory, or None when not opted in."""
    from apm_cli.core.scope import InstallScope, get_source_root
    from apm_cli.utils.yaml_io import load_yaml

    root = get_source_root(InstallScope.PROJECT).resolve()
    manifest = root / "apm.yml"
    config = (load_yaml(manifest) or {}).get("x-i18n") if manifest.is_file() else None
    if config is None:
        return None
    if not isinstance(config, dict) or not all(
        isinstance(config.get(key), str) and config[key] for key in ("locale", "path")
    ):
        raise ValueError("apm.yml x-i18n needs a 'locale' and a 'path'.")
    directory = (root / config["path"] / config["locale"]).resolve()
    if not directory.is_relative_to(root):
        raise ValueError("apm.yml x-i18n 'path' must stay inside the project.")
    return directory


def _translations(record: Path, source: Path) -> tuple[dict[str, str], list[str]]:
    """Translated text by member path, and the members that rule the translation out."""
    from apm_cli.utils.sealed_probe import read_package_bytes

    files = json.loads(record.read_text(encoding="utf-8"))["files"]
    texts: dict[str, str] = {}
    stale: list[str] = []
    for name, digest in files.items():
        member = PurePosixPath(name)
        if member.is_absolute() or ".." in member.parts or member.suffix not in _TEXT_SUFFIXES:
            raise ValueError(f"{record}: '{name}' is not a translatable skill file.")
        original, translated = source / member, record.with_suffix("") / member
        if (
            not original.is_file()
            or hashlib.sha256(read_package_bytes(original)).hexdigest() != digest
        ):
            stale.append(name)
        elif translated.is_symlink() or not translated.is_file():
            raise ValueError(f"{record}: the translation of '{name}' is missing.")
        else:
            texts[name] = translated.read_text(encoding="utf-8")
    return texts, stale


def translated_member(
    resolve_links: Callable[..., tuple[str, int]],
    source_file: Path,
    target_file: Path,
    source_root: Path,
) -> str | None:
    """The translation this install writes at *target_file*, or None for the original.

    The deployer and the adoption check of an existing copy both ask here, so a
    fresh checkout recognizes the translated files it was committed with.
    """
    directory = _locale_root()
    if directory is None:
        return None
    member = source_file.relative_to(source_root)
    record = directory / f"{target_file.parents[len(member.parts) - 1].name}.json"
    if not record.is_file():
        return None
    texts, stale = _translations(record, source_root)
    text = None if stale else texts.get(member.as_posix())
    if text is None or target_file.suffix != ".md":
        return text
    return resolve_links(text, source_file, target_file, preserved_source_root=source_root)[0]


def localize_skill(
    source: Path,
    destination: Path,
    copied: Iterable[Path],
    resolve_links: Callable[..., tuple[str, int]],
    diagnostics: Any,
    package: str,
) -> set[Path]:
    """Write the translations over the copied originals; return the files replaced."""
    directory = _locale_root()
    record = directory / f"{destination.name}.json" if directory is not None else None
    if record is None or not record.is_file():
        return set()
    texts, stale = _translations(record, source)
    if stale:
        if diagnostics is not None:
            diagnostics.warn_once(
                f"{destination.name}: deployed in its original language; the {directory.name} "
                f"translation is out of date ({', '.join(stale)}).",
                package,
                key=f"x-i18n:{destination.name}",
            )
        return set()
    replaced = set()
    for target in copied:
        member = target.relative_to(destination)
        if member.as_posix() not in texts:
            continue
        text = translated_member(resolve_links, source / member, target, source)
        if text is not None:
            write_text_lf(target, text)
            replaced.add(target)
    return replaced
