#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Удобный запуск src/main.py (modify-ableton-project-version).

Версию можно указать позиционно, флагом или сокращённо — все варианты ниже
эквивалентны и дают одно и то же:

    python run.py song.als 12.0.5
    python run.py song.als --version 12.0.5
    python run.py song.als -v 12.0.5
    python run.py --version 12.0.5 song.als
    python run.py song.als 12.0.5 --xml --normalize

Допустимые версии: 12.0.5, 12.2.7, 12.4.7 (список берётся из src/main.py,
так что он всегда совпадает с таблицей инструмента). Если версию не указать,
используется 12.2.7.

Примеры:
    python run.py                             # единственный .als выше папки → 12.2.7
    python run.py song.als                    # явный файл → 12.2.7
    python run.py song.als 12.0.5 --normalize # спуститься до 12.0.x
    python run.py song.als -v 12.4.7          # поднять до 12.4.7
    python run.py song.als --info             # показать версию в файле
    python run.py song.als --audit            # что в сете новее 12.0
    python run.py song.als --reference ref.als
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from typing import List, Optional

TOOL_MAIN_REL = os.path.join("src", "main.py")

# Прокидываем src на путь импорта, чтобы список версий был один на весь проект.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "src"))
try:  # pragma: no cover - зависит от структуры проекта
    from main import ABLETON_VERSIONS, DEFAULT_ABLETON_VERSION  # type: ignore
except ImportError:  # src/main.py ещё не найден — ищем корень ниже
    ABLETON_VERSIONS = {"12.0.5": {}, "12.2.7": {}, "12.4.7": {}}
    DEFAULT_ABLETON_VERSION = "12.2.7"

#: Порядок, в котором версии показываются пользователю.
VERSION_ORDER = ("12.0.5", "12.2.7", "12.4.7")
SUPPORTED_VERSIONS = tuple(
    version for version in VERSION_ORDER if version in ABLETON_VERSIONS
) or tuple(sorted(ABLETON_VERSIONS))


def find_tool_root() -> str:
    """Return the folder that contains src/main.py, walking up from here."""
    start = os.path.dirname(os.path.abspath(__file__))
    current = start
    while True:
        if os.path.isfile(os.path.join(current, TOOL_MAIN_REL)):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            sys.exit(f"Не найден {TOOL_MAIN_REL} вверх по дереву от {start}")
        current = parent


def _als_files(directory: str) -> List[str]:
    if not os.path.isdir(directory):
        return []
    return sorted(
        os.path.join(directory, name)
        for name in os.listdir(directory)
        if name.lower().endswith(".als")
        and not name.lower().endswith(".als.bak")
        and os.path.isfile(os.path.join(directory, name))
    )


def find_als(tool_root: str) -> str:
    """Find the .als to convert (above the tool root, then in the cwd)."""
    candidates = _als_files(os.path.dirname(tool_root))
    if not candidates:
        candidates = _als_files(os.getcwd())
    if not candidates:
        raise FileNotFoundError(
            "Не найден .als файл ни в "
            f"{os.path.dirname(tool_root)!r}, ни в {os.getcwd()!r}"
        )
    if len(candidates) > 1:
        print(f"Найдено несколько .als, использую первый: {candidates[0]!r}")
        print("(сконвертированные файлы вроде *_12.2.7.als лучше удалить или указать файл явно)")
    return candidates[0]


def version_type(value: str) -> str:
    """argparse-тип: принимает только известные версии и подсказывает опечатки."""
    cleaned = value.strip()
    if cleaned in SUPPORTED_VERSIONS:
        return cleaned

    lowered = {version.lower(): version for version in SUPPORTED_VERSIONS}
    if cleaned.lower() in lowered:                       # "12.2.7" в любом регистре
        return lowered[cleaned.lower()]

    import difflib

    close = difflib.get_close_matches(cleaned, SUPPORTED_VERSIONS, n=1, cutoff=0.6)
    hint = f" Возможно, вы имели в виду {close[0]!r}." if close else ""
    raise argparse.ArgumentTypeError(
        f"неизвестная версия {value!r}.{hint} "
        f"Доступно: {', '.join(SUPPORTED_VERSIONS)}."
    )


def build_launcher_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="Сменить версию Ableton в .als. Версии: "
                    + ", ".join(SUPPORTED_VERSIONS),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("als_file", nargs="?", default=None,
                        help="Путь к .als (по умолчанию ищется автоматически).")
    parser.add_argument("version_positional", nargs="?", default=None,
                        type=version_type, metavar="VERSION",
                        help=f"Версия: {', '.join(SUPPORTED_VERSIONS)} "
                             f"(по умолчанию {DEFAULT_ABLETON_VERSION}).")
    parser.add_argument("-v", "--version", dest="version_option", default=None,
                        type=version_type, metavar="VERSION",
                        help="Версия (то же, что позиционный аргумент).")
    parser.add_argument("-o", "--output", default=None, help="Путь результата.")
    parser.add_argument("-i", "--in-place", action="store_true",
                        help="Перезаписать исходный файл (создаст .bak).")
    parser.add_argument("--no-backup", action="store_true",
                        help="Не создавать .bak при --in-place.")
    parser.add_argument("--xml", action="store_true", help="Сохранить рядом .xml.")
    parser.add_argument("--normalize", action="store_true",
                        help="Удалить/переименовать данные, которых нет в целевой версии.")
    parser.add_argument("--reference", default=None,
                        help="Взять заголовок из .als, сохранённого нужной версией.")
    parser.add_argument("--info", action="store_true", help="Показать версию файла и выйти.")
    parser.add_argument("--audit", action="store_true",
                        help="Показать, что в сете новее 12.0, и выйти.")
    parser.add_argument("--list-versions", action="store_true",
                        help="Показать поддерживаемые версии и выйти.")
    return parser


def resolve_target(version_positional: Optional[str],
                   version_option: Optional[str],
                   reference: Optional[str],
                   info: bool,
                   audit: bool,
                   list_versions: bool) -> Optional[str]:
    """Свести три способа задать версию к одному значению."""
    if version_positional and version_option and version_positional != version_option:
        raise ValueError(
            f"Версия указана дважды и по-разному: {version_positional!r} и "
            f"{version_option!r}. Оставьте один вариант."
        )
    explicit = version_positional or version_option

    # Эти режимы версию не используют.
    if info or audit or list_versions or reference:
        if explicit:
            print(f"Примечание: версия {explicit!r} здесь не используется.")
        return None
    return explicit or DEFAULT_ABLETON_VERSION


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_launcher_parser()
    args = parser.parse_args(argv)

    if args.list_versions:
        print("Доступные версии:")
        for version in SUPPORTED_VERSIONS:
            info = ABLETON_VERSIONS.get(version, {})
            marker = " (по умолчанию)" if version == DEFAULT_ABLETON_VERSION else ""
            print(f"  {version:8} MinorVersion={info.get('minor', '?'):12} "
                  f"SchemaChangeCount={info.get('schema', '?')}{marker}")
        return 0

    try:
        target = resolve_target(args.version_positional, args.version_option,
                                args.reference, args.info, args.audit,
                                args.list_versions)
    except ValueError as exc:
        parser.error(str(exc))
        return 2

    tool_root = find_tool_root()
    print(f"tool_root = {tool_root!r}")

    als_path = args.als_file
    if als_path:
        als_path = os.path.abspath(als_path)
        if not os.path.isfile(als_path):
            sys.exit(f"Файл не найден: {als_path}")
    else:
        try:
            als_path = find_als(tool_root)
        except FileNotFoundError as exc:
            sys.exit(str(exc))
    print(f"path_to_als = {als_path!r}")
    if target:
        print(f"target_version = {target!r}")

    forwarded: List[str] = [als_path]
    if target:
        forwarded.append(target)
    if args.output:
        forwarded += ["-o", args.output]
    if args.in_place:
        forwarded.append("--in-place")
    if args.no_backup:
        forwarded.append("--no-backup")
    if args.xml:
        forwarded.append("--xml")
    if args.normalize:
        forwarded.append("--normalize")
    if args.reference:
        forwarded += ["--reference", args.reference]
    if args.info:
        forwarded.append("--info")
    if args.audit:
        forwarded.append("--audit")

    cmd = [sys.executable, TOOL_MAIN_REL, *forwarded]
    print(f"Запускаю (cwd={tool_root}): {subprocess.list2cmdline(cmd)}")
    try:
        completed = subprocess.run(cmd, cwd=tool_root, check=True)
    except subprocess.CalledProcessError as exc:
        sys.exit(f"Инструмент завершился с ошибкой (код {exc.returncode}).")

    print("Готово.")
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
