"""Переносимость (spec 011, задача 4, ADR 0023): в файлах под git нет машинных путей.

Проект клонируют на разные машины: `/Users/<имя>/…` в файле под git ломает его на чужой машине.
Если проверка красная — перенесите путь в `architect.local.yaml` (он в .gitignore) или замените на имя команды.
"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = ("/Users/", "/home/", "C:\\Users\\", "C:/Users/")
# Файлы, где такие подстроки — часть проверки или объяснения, а не настоящий путь.
ALLOWED_FILES = {
    "tests/test_portable_paths.py",  # здесь запрещённые подстроки перечислены
    "tests/test_core_config.py",     # примеры для is_machine_path
    "tests/test_doctor.py",          # пример машинного пути в конфиге
    "tests/test_setup.py",
    "tests/test_init_status.py",     # примеры машинных путей для проверки шагов
    "src/architect/prompts/init.md",  # промпт перечисляет запрещённые шаблоны как правило для агента           # условный путь клона
    "tests/test_gateway_secrets_008.py",   # данные для детектора: вымышленные пути в командных строках
    "tests/test_structure.py",             # данные для read-structure: пути томов в compose-файле
    "tests/test_structure_config.py",      # данные для read-structure: строка подключения с путём
    "CLAUDE.md",                     # правила для агентов называют запрещённые шаблоны
    "src/architect/core/config.py",  # is_machine_path ищет эти подстроки
}


def tracked_files():
    done = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                          capture_output=True, text=True, check=True)
    return [name for name in done.stdout.splitlines() if (ROOT / name).is_file()]


def read_text(path):
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None  # бинарный файл


def test_no_machine_paths_in_files_under_git():
    problems = []
    for name in tracked_files():
        if name in ALLOWED_FILES or name.startswith("specs/"):  # спеки и ADR объясняют правило, цитируя шаблоны
            continue
        text = read_text(ROOT / name)
        if text is None:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if any(bad in line for bad in FORBIDDEN):
                problems.append(f"{name}:{number}: {line.strip()[:100]}")
    assert not problems, ("Машинные пути в файлах под git (перенесите в architect.local.yaml или замените именем команды):\n"
                          + "\n".join(problems))


def test_the_local_layer_is_not_tracked_and_is_ignored():
    ignored = subprocess.run(["git", "check-ignore", "architect.local.yaml"], cwd=ROOT, capture_output=True, text=True)
    assert ignored.returncode == 0, "architect.local.yaml должен быть в .gitignore"
    assert "architect.local.yaml" not in tracked_files()
