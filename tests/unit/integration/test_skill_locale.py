"""A project's own translation replaces a skill as a whole, or not at all."""

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from apm_cli.integration.skill_adoption import _expected_bytes
from apm_cli.integration.skill_locale import localize_skill

ORIGINAL = {"SKILL.md": "original\n", "guide.md": "guide\n", "run.sh": "echo hi\n"}


def _identity(text, *_args, **_kwargs):
    return text, 0


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "apm.yml").write_text(
        "name: demo\nversion: 1.0.0\nx-i18n:\n  locale: zh-CN\n  path: i18n\n", encoding="utf-8"
    )
    for root in ("source", "deployed/demo"):
        (tmp_path / root).mkdir(parents=True)
        for name, text in ORIGINAL.items():
            (tmp_path / root / name).write_text(text, encoding="utf-8")
    _translate(tmp_path, {"SKILL.md": "译文\n", "guide.md": "指南\n"})
    return tmp_path


def _translate(root: Path, texts: dict[str, str]) -> None:
    folder = root / "i18n/zh-CN/demo"
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        (folder / name).write_text(text, encoding="utf-8")
    digests = {n: hashlib.sha256(ORIGINAL[n].encode()).hexdigest() for n in texts}
    folder.with_name("demo.json").write_text(json.dumps({"files": digests}), encoding="utf-8")


def _deploy(root: Path, diagnostics=None) -> dict[str, str]:
    destination = root / "deployed/demo"
    localize_skill(
        root / "source", destination, sorted(destination.iterdir()), _identity, diagnostics, "demo"
    )
    return {name: (destination / name).read_text(encoding="utf-8") for name in ORIGINAL}


def test_translated_files_replace_the_originals(project: Path) -> None:
    assert _deploy(project) == {"SKILL.md": "译文\n", "guide.md": "指南\n", "run.sh": "echo hi\n"}


def test_one_changed_original_returns_the_whole_skill_to_its_original(project: Path) -> None:
    (project / "source/guide.md").write_text("changed\n", encoding="utf-8")
    diagnostics = MagicMock()
    assert _deploy(project, diagnostics) == ORIGINAL
    assert "guide.md" in diagnostics.warn_once.call_args.args[0]


def test_without_opt_in_nothing_changes(project: Path) -> None:
    (project / "apm.yml").write_text("name: demo\nversion: 1.0.0\n", encoding="utf-8")
    assert _deploy(project) == ORIGINAL


@pytest.mark.parametrize("name", ["run.sh", "../SKILL.md", "/SKILL.md"])
def test_only_text_inside_the_skill_can_be_translated(project: Path, name: str) -> None:
    (project / "i18n/zh-CN/demo.json").write_text(json.dumps({"files": {name: ""}}))
    with pytest.raises(ValueError, match="not a translatable skill file"):
        _deploy(project)


def test_translations_must_stay_inside_the_project(project: Path) -> None:
    manifest = project / "apm.yml"
    manifest.write_text(manifest.read_text().replace("path: i18n", "path: ../elsewhere"))
    with pytest.raises(ValueError, match="inside the project"):
        _deploy(project)


def test_links_in_translated_markdown_are_resolved(project: Path) -> None:
    destination = project / "deployed/demo"
    localize_skill(
        project / "source",
        destination,
        [destination / "SKILL.md"],
        lambda text, *_a, **_k: (text.replace("译文", "链接"), 1),
        None,
        "demo",
    )
    assert (destination / "SKILL.md").read_text(encoding="utf-8") == "链接\n"


@pytest.mark.parametrize("changed", [False, True])
def test_the_adoption_check_expects_what_the_deployer_writes(project: Path, changed: bool) -> None:
    if changed:
        (project / "source/guide.md").write_text("changed\n", encoding="utf-8")
        (project / "deployed/demo/guide.md").write_text("changed\n", encoding="utf-8")
    deployed = _deploy(project)
    source = project / "source"
    for name, text in deployed.items():
        target = project / "deployed/demo" / name
        assert _expected_bytes(_identity, source / name, target, source) == text.encode()
