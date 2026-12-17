"""Conventions that were prose in AGENTS.md, checked instead of asked for."""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def tracked(*patterns: str) -> list[Path]:
    listed = subprocess.run(  # noqa: S603 - a fixed git command on repository files
        ["git", "ls-files", "--", *patterns],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return [REPO_ROOT / name for name in listed]


MIGRATION_IMPORT = re.compile(
    r"^\s*(?:import alembic\b|from alembic\b|from \S*\bmigrations import|import \S*\.migrations\b)",
    re.MULTILINE,
)


def test_no_service_runs_its_migrations_on_startup() -> None:
    sources = [
        path
        for path in tracked("services/*/src/*.py")
        if path.name != "migrations.py" and "alembic" not in path.parts
    ]
    assert sources
    offenders = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in sources
        if MIGRATION_IMPORT.search(path.read_text())
    ]
    assert not offenders, (
        f"{offenders} import Alembic or a migrations module. Services never migrate on "
        "startup: the chart runs migrations as a pre-install hook "
        "(deploy/helm/primer/templates/migrations.yaml). Move the call there."
    )


RUNE_CALL = re.compile(r"\$(?:state|derived|effect|props|bindable|inspect|host)(?:\.\w+)?\(")


def test_runes_appear_only_where_svelte_compiles_them() -> None:
    scripts = tracked("apps/web/src/*.ts")
    assert scripts
    offenders = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in scripts
        if ".svelte." not in path.name and RUNE_CALL.search(path.read_text())
    ]
    assert not offenders, (
        f"{offenders} call a rune, which Svelte compiles only in .svelte and .svelte.ts "
        "files. Rename the module to <name>.svelte.ts, or <name>.svelte.test.ts for a test."
    )


LIBRARY_OWNER_COMPARISON = re.compile(
    r"[Ll]ibrary\.owner_user_id\s*[!=]=|[!=]=\s*\w*[Ll]ibrary\.owner_user_id"
)


def test_only_library_access_compares_a_library_owner() -> None:
    decider = REPO_ROOT / "services/control-api/src/primer_control/services/library_access.py"
    assert LIBRARY_OWNER_COMPARISON.search(decider.read_text())
    offenders = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in tracked("services/*/src/*.py", "packages/*/src/*.py")
        if path != decider and LIBRARY_OWNER_COMPARISON.search(path.read_text())
    ]
    assert not offenders, (
        f"{offenders} compare a library's owner. LibraryAccess alone decides who may read a "
        "library, so sharing keeps working: take its predicate instead."
    )


def test_python_projects_use_dependency_groups_and_uv_build() -> None:
    projects = tracked("pyproject.toml", "*/pyproject.toml")
    assert len(projects) > 1
    for path in projects:
        config = tomllib.loads(path.read_text())
        name = path.relative_to(REPO_ROOT).as_posix()
        assert "optional-dependencies" not in config.get("project", {}), (
            f"{name} declares [project.optional-dependencies]. Put the group in "
            "[dependency-groups] instead."
        )
        backend = config.get("build-system", {}).get("build-backend")
        assert backend in (None, "uv_build"), (
            f"{name} builds with {backend}. Use uv_build, like every other member."
        )


COMPONENT_IMPORT = re.compile(
    r"""^\s*import\s+(?:[^;'"]*?\sfrom\s+)?["']([^"']+)["']""", re.MULTILINE
)
COMPONENT_PACKAGES = ("svelte", "$app", "@sivir-ui/svelte", "@lucide/svelte")


def test_components_import_ui_from_sivir_and_icons_from_lucide() -> None:
    components = tracked("apps/web/src/*.svelte")
    assert components
    for path in components:
        for module in COMPONENT_IMPORT.findall(path.read_text()):
            if module.startswith((".", "$lib", "#lib")):
                continue
            assert module.split("/")[0] in COMPONENT_PACKAGES or module.startswith(
                COMPONENT_PACKAGES
            ), (
                f"{path.relative_to(REPO_ROOT)} imports {module}. Components come from "
                "@sivir-ui/svelte and icons from @lucide/svelte; anything else belongs in a "
                "module under src/lib that the component imports."
            )
