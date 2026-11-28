"""Просмотрщик диаграмм: один контейнер Structurizr на несколько проектов (spec 004, ADR 0016)."""
import subprocess
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
VIEWER = REPO / "examples" / "viewer"


def load(name):
    return yaml.safe_load((VIEWER / name).read_text(encoding="utf-8"))["services"]["structurizr"]


def test_base_compose_enables_multi_workspace_mode():
    service = load("docker-compose.yml")
    assert service["environment"]["STRUCTURIZR_WORKSPACES"] == "*"
    assert service["command"] == "local"


def test_base_compose_mounts_only_the_synthetic_project_by_relative_path():
    volumes = load("docker-compose.yml")["volumes"]
    assert volumes, "демо-проект должен быть подключён"
    for volume in volumes:
        source = volume.split(":")[0]
        assert not Path(source).is_absolute(), f"личный абсолютный путь в базовом файле: {source}"
        assert (VIEWER / source).resolve().is_dir(), f"папка не существует: {source}"


def test_workspace_folder_names_start_with_a_unique_number():
    for name in ("docker-compose.yml", "docker-compose.override.example.yml"):
        for volume in load(name)["volumes"]:
            target = volume.split(":")[1]
            assert target.startswith("/usr/local/structurizr/")
            assert target.rsplit("/", 1)[1].split("-")[0].isdigit(), target


def test_personal_override_is_ignored_by_git():
    result = subprocess.run(["git", "check-ignore", "examples/viewer/docker-compose.override.yml"],
                            cwd=REPO, capture_output=True, text=True)
    assert result.returncode == 0, "личный override-файл не в .gitignore"


def test_override_example_is_tracked_not_ignored():
    result = subprocess.run(["git", "check-ignore", "examples/viewer/docker-compose.override.example.yml"],
                            cwd=REPO, capture_output=True, text=True)
    assert result.returncode == 1
