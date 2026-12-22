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
Only text files the package already ships can be replaced. ``<skill>`` is the name of
the deployed folder. Native plugin folders and ``apm pack`` bundles are copied as they
are, and so is every user-scope (``-g``) install.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath
from typing import Any

from apm_cli.integration.write_seam import write_text_lf

TRANSLATABLE_SUFFIXES = frozenset({".md", ".yaml", ".yml"})


def opted_in() -> bool:
    """Whether the project may translate skills: a cheap read, without parsing YAML."""
    from apm_cli.core.scope import InstallScope, get_manifest_path

    manifest = get_manifest_path(InstallScope.PROJECT)
    try:
        return b"x-i18n" in manifest.read_bytes()  # sealed-source-exempt: project manifest
    except OSError:
        return False


def disable_replays() -> None:
    """Take the full install and audit in a translating project.

    The recorded shortcuts prove a run from the packages and the lockfile; neither
    changes when only a translation does.
    """
    if opted_in():
        os.environ["APM_INSTALL_FAST_PATH"] = "0"
        os.environ["APM_AUDIT_RECORDS"] = "0"


def _locale_root() -> Path | None:
    """The configured ``<path>/<locale>`` directory, or None when not opted in."""
    from apm_cli.core.scope import InstallScope, get_manifest_path, is_user_scope_source_root
    from apm_cli.utils.yaml_io import load_yaml

    if not opted_in() or is_user_scope_source_root(Path.home()):
        return None
    manifest = get_manifest_path(InstallScope.PROJECT)
    config = (load_yaml(manifest) or {}).get("x-i18n")
    if config is None:
        return None
    if not isinstance(config, dict) or not all(
        isinstance(config.get(key), str) and config[key] for key in ("locale", "path")
    ):
        raise ValueError("apm.yml x-i18n needs a 'locale' and a 'path'.")
    if config["locale"] in (".", "..") or not {"/", "\\"}.isdisjoint(config["locale"]):
        raise ValueError("apm.yml x-i18n 'locale' must be a single folder name.")
    root = manifest.parent.resolve()
    directory = (root / config["path"] / config["locale"]).resolve()
    if not directory.is_relative_to(root):
        raise ValueError("apm.yml x-i18n 'path' must stay inside the project.")
    return directory


def _record(destination: Path) -> Path | None:
    """The translation record of the skill deployed at *destination*, if it has one."""
    directory = _locale_root()
    record = directory / f"{destination.name}.json" if directory is not None else None
    if record is None:
        return None
    if record.is_symlink():
        raise ValueError(f"{record}: a translation record cannot be a symlink.")
    return record if record.is_file() else None


def has_translation(destination: Path) -> bool:
    """Whether *destination* is written by :func:`localize_skill`, not as a plain copy."""
    return _record(destination) is not None


def _translations(record: Path, source: Path) -> tuple[dict[str, str], list[str]]:
    """Translated text by member path, and the members that rule the translation out."""
    from apm_cli.utils.sealed_probe import read_package_bytes

    try:
        text = record.read_text(encoding="utf-8")  # sealed-source-exempt: project translation
        files = json.loads(text)["files"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{record}: expected a JSON object with a 'files' mapping.") from exc
    if not isinstance(files, dict):
        raise ValueError(f"{record}: expected a JSON object with a 'files' mapping.")
    if not all(isinstance(digest, str) for digest in files.values()):
        raise ValueError(f"{record}: every file needs the SHA-256 of its original.")
    texts: dict[str, str] = {}
    stale: list[str] = []
    for name, digest in files.items():
        member = PurePosixPath(name)
        if (
            name != member.as_posix()
            or "\\" in name
            or member.is_absolute()
            or ".." in member.parts
            or member.suffix not in TRANSLATABLE_SUFFIXES
        ):
            raise ValueError(f"{record}: '{name}' is not a translatable skill file.")
        original, translated = source / member, record.with_suffix("") / member
        if (
            not original.is_file()
            or hashlib.sha256(read_package_bytes(original)).hexdigest() != digest
        ):
            stale.append(name)
        elif not translated.is_file() or translated.resolve() != translated:
            raise ValueError(f"{record}: the translation of '{name}' is missing or a symlink.")
        else:
            text = translated.read_text(encoding="utf-8")  # sealed-source-exempt: translation
            texts[name] = text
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
    member = source_file.relative_to(source_root)
    record = _record(target_file.parents[len(member.parts) - 1])
    if record is None:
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
    record = _record(destination)
    if record is None:
        return set()
    texts, stale = _translations(record, source)
    if stale:
        if diagnostics is not None:
            diagnostics.warn_once(
                f"{destination.name}: deployed in its original language; the {record.parent.name} "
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
