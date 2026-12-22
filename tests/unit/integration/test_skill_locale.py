"""A project's own translation replaces a skill as a whole, or not at all."""

import hashlib
import json
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from apm_cli.core.invocation_memo import invocation_scope
from apm_cli.core.scope import InstallScope, get_source_root
from apm_cli.integration.skill_adoption import _expected_bytes, is_skill_dir_identical_to_source
from apm_cli.integration.skill_locale import disable_replays, localize_skill
from apm_cli.integration.skill_preflight import _matches_deployed_file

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


@pytest.mark.parametrize(
    "name", ["run.sh", "../SKILL.md", "/SKILL.md", "./SKILL.md", "a\\SKILL.md"]
)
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


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "{}",
        "[]",
        '{"files": null}',
        '{"files": [["SKILL.md", ""]]}',
        '{"files": {"SKILL.md": 1}}',
    ],
)
def test_a_broken_record_is_named(project: Path, text: str) -> None:
    (project / "i18n/zh-CN/demo.json").write_text(text)
    with pytest.raises(ValueError, match=r"demo\.json"):
        _deploy(project)


@pytest.mark.parametrize("link", ["demo.json", "demo", "demo/SKILL.md"])
def test_symlinked_translations_are_refused(project: Path, link: str) -> None:
    path = project / "i18n/zh-CN" / link
    moved = path.rename(project / "elsewhere")
    path.symlink_to(moved, target_is_directory=moved.is_dir())
    with pytest.raises(ValueError, match="symlink"):
        _deploy(project)
    if link == "demo.json":  # a dangling link is refused too, not read as "no translation"
        moved.unlink()
        with pytest.raises(ValueError, match="symlink"):
            _deploy(project)


def test_the_locale_is_one_folder_name(project: Path) -> None:
    manifest = project / "apm.yml"
    manifest.write_text(manifest.read_text().replace("zh-CN", "../escape"))
    with pytest.raises(ValueError, match="single folder name"):
        _deploy(project)


def test_an_original_copy_of_a_translated_skill_is_not_up_to_date(project: Path) -> None:
    source, deployed = project / "source", project / "deployed/demo"
    assert not is_skill_dir_identical_to_source(source, deployed)
    (project / "i18n/zh-CN/demo.json").unlink()
    assert is_skill_dir_identical_to_source(source, deployed)


def test_an_unmanaged_copy_of_a_translated_skill_is_never_adopted(project: Path) -> None:
    integrator = MagicMock(resolve_links=_identity, link_resolver=None)
    source, deployed = project / "source", project / "deployed/demo"

    def adoptable() -> list[bool]:
        return [
            _matches_deployed_file(integrator, source / name, deployed / name, source)
            for name in ORIGINAL
        ]

    assert adoptable() == [False] * 3
    _deploy(project)
    assert adoptable() == [False] * 3
    (project / "i18n/zh-CN/demo.json").unlink()
    assert adoptable() == [False, False, True]


def test_recorded_shortcuts_are_off_only_when_opted_in(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    switches = ("APM_INSTALL_FAST_PATH", "APM_AUDIT_RECORDS")
    for name in switches:
        monkeypatch.setenv(name, "trace")
    (project / "apm.yml").rename(project / "kept.yml")
    disable_replays()
    assert [os.environ[name] for name in switches] == ["trace", "trace"]
    (project / "kept.yml").rename(project / "apm.yml")
    disable_replays()
    assert [os.environ[name] for name in switches] == ["0", "0"]


def test_a_user_scope_install_ignores_the_project_translation(project: Path) -> None:
    with invocation_scope():
        get_source_root(InstallScope.USER)
        assert _deploy(project) == ORIGINAL
