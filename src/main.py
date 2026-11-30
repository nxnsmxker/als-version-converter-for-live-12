# -*- coding: utf-8 -*-
"""Change the Ableton Live version stored in an .als (Live Set) file.

The .als container is gzip-compressed XML.  The root element carries the
version information Ableton checks when a set is opened:

    <Ableton MajorVersion="5" MinorVersion="12.0_12402"
            SchemaChangeCount="5" Creator="Ableton Live 12.4.7" Revision="...">

Only the three attributes MinorVersion / SchemaChangeCount / Creator are
rewritten -- exactly the header line that the Ableton community swaps by hand
when a set has to be opened in an older Live.  Everything else in the document
is kept byte for byte, so formatting, attribute quoting (e.g. the JSON inside
ViewData), entity escaping and element order stay exactly as Ableton wrote them.

Usage:
    main.py SONG.als 12.0.5
    main.py SONG.als 12.0.5 --xml            # keep a readable .xml next to it
    main.py SONG.als 12.0.5 -o out.als       # explicit output path
    main.py SONG.als 12.0.5 --in-place       # overwrite (a .bak is created)
    main.py SONG.als 12.0.5 --reference ref_saved_by_12.0.5.als
"""

from __future__ import annotations

import argparse
import gzip
import io
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

GZIP_MAGIC = b"\x1f\x8b"
XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'

# ---------------------------------------------------------------------------
# Version table
# ---------------------------------------------------------------------------
# "minor"  -> value of the root attribute MinorVersion
# "schema" -> value of the root attribute SchemaChangeCount
#
# Both values belong together and are *frozen per minor release*: Ableton
# renumbers SchemaChangeCount when a new minor line starts (11.2 -> "11",
# 11.3 -> "3"), so it is NOT a monotonically growing counter and must never be
# combined with a MinorVersion from another line.
#
# 12.0.x  = "12.0_12049" / "7"   (confirmed on real 12.0.1 demo sets; 12.0.5
#                                 shares the same schema as the whole 12.0 line)
# 11.3.x  = "11.0_11300" / "3"
# 11.2.x  = "11.0_11202" / "11"
# 11.0.5  = "11.0_433"   / "7"   (legacy entry, not verified against a real set)
#
# If you have a set that was really saved by the target Live version, prefer
# --reference: then the values are copied from it instead of this table.
ABLETON_VERSIONS: Dict[str, Dict[str, str]] = {
    "11.0.5": {"minor": "11.0_433", "schema": "7"},
    "11.2.11": {"minor": "11.0_11202", "schema": "11"},
    "11.3.21": {"minor": "11.0_11300", "schema": "3"},
    "12.0.5": {"minor": "12.0_12049", "schema": "7"},
    "12.2.7": {"minor": "12.0_12203", "schema": "3"},
    "12.4.7": {"minor": "12.0_12402", "schema": "5"},
}

#: Target version used when none is passed on the command line.
#: 12.2 is the sweet spot for sets saved by 12.3/12.4: the schema is close
#: enough that no structural cleanup is needed, and the header values are
#: confirmed against a real 12.2 set.
DEFAULT_ABLETON_VERSION = "12.2.7"

#: Versions whose values were checked against a real set saved by that Live.
#: Everything else in ABLETON_VERSIONS is inherited knowledge -- prefer --reference.
VERIFIED_VERSIONS = frozenset({"12.0.5", "12.2.7", "12.4.7", "11.3.21"})

HEADER_ATTRIBUTES = ("MinorVersion", "SchemaChangeCount", "Creator")


# ---------------------------------------------------------------------------
# Container handling
# ---------------------------------------------------------------------------
def add_als_extension_if_it_is_not_set(als_file: str) -> str:
    """Append '.als' when the user passed a path without an extension."""
    if os.path.splitext(als_file)[1]:
        return als_file
    return als_file + ".als"


def read_project_text(als_file: str) -> Tuple[str, bool]:
    """Return (xml_text, was_gzip).  Accepts gzip-compressed and plain XML."""
    if not os.path.isfile(als_file):
        raise FileNotFoundError(f"The Ableton project {als_file!r} does not exist.")

    with open(als_file, "rb") as project_file:
        raw = project_file.read()

    if not raw:
        raise ValueError(f"The Ableton project {als_file!r} is empty.")

    was_gzip = raw[:2] == GZIP_MAGIC
    if was_gzip:
        try:
            raw = gzip.decompress(raw)
        except OSError as exc:
            raise ValueError(f"{als_file!r} starts like gzip but cannot be decompressed: {exc}") from exc

    # Ableton writes UTF-8; be forgiving about a BOM that some editors add.
    text = raw.decode("utf-8-sig")
    return text, was_gzip


def gzip_bytes(data: bytes) -> bytes:
    """gzip-compress deterministically (no file name, no timestamp)."""
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=0) as gz:
        gz.write(data)
    return buffer.getvalue()


def write_bytes_atomic(path: str, data: bytes, mode: Optional[int] = None) -> None:
    """Write via a temp file in the same directory + os.replace (atomic)."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".als-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as tmp_file:
            tmp_file.write(data)
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def source_mode(path: str) -> Optional[int]:
    """Permission bits of `path`, so the result is not 0600 after mkstemp."""
    try:
        return os.stat(path).st_mode & 0o777
    except OSError:
        return None


# ---------------------------------------------------------------------------
# Header manipulation (text based, keeps the rest of the file untouched)
# ---------------------------------------------------------------------------
def find_root_tag_span(xml_text: str) -> Tuple[int, int]:
    """Locate the '<Ableton ...>' start tag, honouring quotes inside values."""
    match = re.search(r"<Ableton\b", xml_text)
    if not match:
        raise ValueError("This file is not an Ableton Live Set: no <Ableton> root element.")

    index = match.end()
    quote: Optional[str] = None
    while index < len(xml_text):
        char = xml_text[index]
        if quote is not None:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == ">":
            return match.start(), index + 1
        index += 1
    raise ValueError("Malformed XML: the <Ableton> start tag is never closed.")


ATTRIBUTE_RE = re.compile(
    r"([^\s=/>]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')"
)


def read_header_attributes(xml_text: str) -> Dict[str, str]:
    start, end = find_root_tag_span(xml_text)
    tag = xml_text[start:end]
    header: Dict[str, str] = {}
    for attr_match in ATTRIBUTE_RE.finditer(tag):
        name = attr_match.group(1)
        value = attr_match.group(2) if attr_match.group(2) is not None else attr_match.group(3)
        header[name] = value
    return header


def patch_header(xml_text: str, updates: Dict[str, str]) -> str:
    """Rewrite/insert attributes in the <Ableton> start tag only."""
    start, end = find_root_tag_span(xml_text)
    tag = xml_text[start:end]

    for name, value in updates.items():
        pattern = re.compile(
            r"(?<![^\s])" + re.escape(name) + r"(\s*=\s*)(?:\"([^\"]*)\"|'([^']*)')"
        )

        def replace(attr_match: re.Match) -> str:
            original_quote = '"' if attr_match.group(2) is not None else "'"
            if original_quote in value:
                original_quote = "'" if original_quote == '"' else '"'
            escaped = value.replace("&", "&amp;").replace("<", "&lt;")
            if original_quote in escaped:
                escaped = escaped.replace(original_quote, "&quot;" if original_quote == '"' else "&apos;")
            return f"{name}{attr_match.group(1)}{original_quote}{escaped}{original_quote}"

        tag, count = pattern.subn(replace, tag, count=1)
        if count == 0:
            closing = tag.rfind(">")
            self_closing = tag.rfind("/>") != -1 and tag.rfind("/>") == closing - 1
            insert_at = closing - 1 if self_closing else closing
            escaped = value.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
            tag = f'{tag[:insert_at]} {name}="{escaped}"{tag[insert_at:]}'

    return xml_text[:start] + tag + xml_text[end:]


# ---------------------------------------------------------------------------
# Optional best-effort normalisation towards an older 12.x schema
# ---------------------------------------------------------------------------
# Things that exist in newer 12.x sets and that 12.0 does not know about.
# Unknown elements/attributes make an older Live refuse the file, so they are
# dropped (or renamed to the spelling 12.0 uses) -- only with --normalize,
# because it is a heuristic: review the result in Live before trusting it.
DROPPED_LIVESET_CHILDREN = (
    "ExpressionLanes",   # MIDI editor lane layout, 12.1+
    "ContentLanes",      # MIDI editor lane layout, 12.1+
    "NoteAlgorithms",    # MIDI Tools / generator+transformation state, 12.1+
)
# NOTE: SignalModulations exists twice in a set -- inside every DeviceChain
# (that one is *not* touched, it is legitimate device/signal modulation data)
# and directly in LiveSet (generator panel routing, 12.1+).  Only the LiveSet
# one is dropped, and only while it is empty.
OPTIONAL_LIVESET_CHILD = "SignalModulations"
DROPPED_TRACK_ATTRIBUTES = (
    "SelectedToolPanel",
    "SelectedTransformationName",
    "SelectedGeneratorName",
)
TRACK_TAGS = ("MidiTrack", "AudioTrack", "ReturnTrack", "GroupTrack", "MainTrack", "PreHearTrack")

RENAMES = (
    # (parent tag, old spelling in the source set, spelling 12.0 expects)
    ("Mixer", "ViewStateSessionTrackWidth", "ViewStateSesstionTrackWidth"),  # sic
    ("LiveSet", "ViewStateSessionMixerVolumeSectionHeight", "ViewStateSessionMixerHeight"),
)

#: Scale names, in the order 12.0 stores them as a number in ScaleInformation/Name.
SCALES = (
    "Major", "Minor", "Dorian", "Mixolydian", "Lydian", "Phrygian", "Locrian",
    "Whole Tone", "Half-whole Dim.", "Whole-half Dim.", "Minor Blues",
    "Minor Pentatonic", "Major Pentatonic", "Harmonic Minor", "Harmonic Major",
    "Dorian #4", "Phrygian Dominant", "Melodic Minor", "Lydian Augmented",
    "Lydian Dominant", "Super Locrian", "8-Tone Spanish", "Bhairav",
    "Hungarian Minor", "Hirajoshi", "In-Sen", "Iwato", "Kumoi", "Pelog Selisir",
    "Pelog Tembung", "Messiaen 3", "Messiaen 4", "Messiaen 5", "Messiaen 6",
    "Messiaen 7",
)


def normalize_for_older_schema(root: ET.Element, target_minor: float) -> List[str]:
    """Best-effort removal of data an older 12.x does not understand.

    `target_minor` is the numeric minor version of the target (12.1, 12.0, ...).
    Returns a list of human readable changes (empty == nothing had to be done).
    """
    changes: List[str] = []
    live_set = root.find("LiveSet")
    if live_set is None:
        return changes

    if target_minor < 12.1:
        for child_name in DROPPED_LIVESET_CHILDREN:
            for child in live_set.findall(child_name):
                live_set.remove(child)
                changes.append(f"removed LiveSet/{child_name}")

        # Only the top-level (LiveSet) element is generator-panel routing; the
        # same tag nested in a DeviceChain must stay untouched.
        for child in live_set.findall(OPTIONAL_LIVESET_CHILD):
            if len(child):
                changes.append(
                    f"KEPT LiveSet/{OPTIONAL_LIVESET_CHILD} with {len(child)} routing(s) -- "
                    "the target version may not understand it"
                )
            else:
                live_set.remove(child)
                changes.append(f"removed empty LiveSet/{OPTIONAL_LIVESET_CHILD}")

    for parent_name, old_name, new_name in RENAMES:
        for parent in root.iter(parent_name):
            if target_minor >= 12.1:
                break
            for child in parent.findall(old_name):
                child.tag = new_name
                changes.append(f"renamed {parent_name}/{old_name} -> {new_name}")

    if target_minor < 12.1:
        for tag in TRACK_TAGS:
            for element in root.iter(tag):
                for attribute in DROPPED_TRACK_ATTRIBUTES:
                    if attribute in element.attrib:
                        del element.attrib[attribute]
                        changes.append(f"removed @{attribute} from {tag}")

        for scale_info in root.iter("ScaleInformation"):
            root_element = scale_info.find("Root")
            if root_element is not None:
                root_element.tag = "RootNote"
                changes.append("renamed ScaleInformation/Root -> RootNote")
            name_element = scale_info.find("Name")
            if name_element is not None:
                value = name_element.get("Value", "")
                if value.isdigit():
                    index = int(value)
                    if index < len(SCALES):
                        name_element.set("Value", SCALES[index])
                        changes.append("ScaleInformation/Name: number -> name")

    # De-duplicate while keeping order, so the report stays readable.
    unique: List[str] = []
    for change in changes:
        if change not in unique:
            unique.append(change)
    return unique


# ---------------------------------------------------------------------------
# Audit: which newer-than-12.0 features does this set contain?
# ---------------------------------------------------------------------------
#: (description, first Live version that writes it, how to detect it, what a
#:  12.0 target has to do about it)
NEWER_FEATURES = (
    ("Раскладка редактора MIDI (ExpressionLanes/ContentLanes)", "12.1",
     lambda root: root.find("LiveSet/ExpressionLanes") is not None
     or root.find("LiveSet/ContentLanes") is not None,
     "удаляется при --normalize (теряется только расположение дорожек редактора)"),
    ("MIDI Tools / генераторы (NoteAlgorithms)", "12.1",
     lambda root: root.find("LiveSet/NoteAlgorithms") is not None,
     "удаляется при --normalize (теряются настройки Arpeggiate/Span/Connect/Seed)"),
    ("Состояние панели инструментов трека (SelectedToolPanel и др.)", "12.1",
     lambda root: any(
         name in element.attrib
         for element in root.iter()
         for name in DROPPED_TRACK_ATTRIBUTES
     ),
     "удаляется при --normalize (теряется только то, какая панель была открыта)"),
    ("Переименования полей микшера и лада", "12.1",
     lambda root: any(
         element.find(old) is not None
         for parent_name, old, _ in RENAMES
         for element in root.iter(parent_name)
     ) or any(element.find("Root") is not None for element in root.iter("ScaleInformation")),
     "переименовывается при --normalize, значения сохраняются"),
)


def audit(als_file: str) -> int:
    """Explain which target versions are realistic for this set."""
    als_file = add_als_extension_if_it_is_not_set(als_file)
    xml_text, was_gzip = read_project_text(als_file)
    root = ET.fromstring(xml_text.encode("utf-8"))
    header = read_header_attributes(xml_text)

    print(f"File:              {als_file}")
    print(f"Container:         {'gzip' if was_gzip else 'plain XML'}")
    print(f"Saved by:          {header.get('Creator', '?')}")
    print(f"Header:            MinorVersion={header.get('MinorVersion', '?')} "
          f"SchemaChangeCount={header.get('SchemaChangeCount', '?')}")
    print(f"MajorVersion:      {header.get('MajorVersion', '?')}")

    counts = {}
    for element in root.iter():
        counts[element.tag] = counts.get(element.tag, 0) + 1
    print("Content:           " + ", ".join(
        f"{name}={counts[name]}"
        for name in ("MidiTrack", "AudioTrack", "ReturnTrack", "MidiClip", "AudioClip",
                     "MidiNoteEvent", "Scene", "Devices")
        if counts.get(name)
    ))

    print("\nДанные новее, чем понимает Live 12.0:")
    found = []
    for description, since, detector, consequence in NEWER_FEATURES:
        if detector(root):
            found.append(description)
            print(f"  [+] {description}  (с {since})")
            print(f"      -> {consequence}")
    if not found:
        print("  ничего: файл должен открыться даже без --normalize")

    print("\nВывод:")
    print(f"  • цель {DEFAULT_ABLETON_VERSION} (по умолчанию, откроется в 12.2 и новее):")
    print("      ничего не удаляется и не переименовывается — заголовок уже подтверждён")
    if found:
        print("  • цель 12.0.5 (если нужна совместимость вплоть до 12.0.x):")
        print("      обязателен --normalize, иначе 12.0.x откажет")
    else:
        print("  • цель 12.0.5 (если нужна совместимость вплоть до 12.0.x):")
        print("      достаточно сменить заголовок, --normalize не нужен")
    print("  Внимание: данные, добавленные в 12.3/12.4, этот аудит не видит —")
    print("  если 12.2 откажет, возьмите заголовок из файла, сохранённого 12.2/12.3.")
    return 0


# ---------------------------------------------------------------------------
# Main conversion
# ---------------------------------------------------------------------------
def resolve_version(version: str, reference_file: Optional[str]) -> Dict[str, str]:
    """Return the three header values for the requested target version."""
    if reference_file:
        reference_text, _ = read_project_text(reference_file)
        header = read_header_attributes(reference_text)
        missing = [name for name in HEADER_ATTRIBUTES if not header.get(name)]
        if missing:
            raise ValueError(
                f"The reference file {reference_file!r} has no {', '.join(missing)} in its header."
            )
        return {name: header[name] for name in HEADER_ATTRIBUTES}

    if version not in ABLETON_VERSIONS:
        raise ValueError(
            f"Version {version!r} is not valid. Available: {', '.join(sorted(ABLETON_VERSIONS))}. "
            "Pass --reference SONG_SAVED_BY_THAT_VERSION.als for any other version."
        )
    info = ABLETON_VERSIONS[version]
    return {
        "MinorVersion": info["minor"],
        "SchemaChangeCount": info["schema"],
        "Creator": f"Ableton Live {version}",
    }


def minor_of(minor_version: str) -> float:
    """Decode the minor line from a MinorVersion value.

    The left part is always the schema family ("12.0", "11.0"); the actual
    minor line lives in the digits after the underscore:
        '12.0_12049' -> 12.0      '12.0_12203' -> 12.2
        '12.0_12402' -> 12.4      '11.0_11300' -> 11.3
    """
    match = re.match(r"\s*(\d+)\.(\d+)_(\d+)\s*$", minor_version or "")
    if not match:
        return 0.0
    block = match.group(3)
    if len(block) >= 5:
        return float(f"{block[:2]}.{block[2]}")
    # legacy short form (e.g. '11.0_433'): fall back to the left-hand numbers
    return float(f"{match.group(1)}.{match.group(2)}")


def convert(
    als_file: str,
    version: str,
    output_file: Optional[str] = None,
    keep_xml: bool = False,
    normalize: bool = False,
    reference_file: Optional[str] = None,
    in_place: bool = False,
    make_backup: bool = True,
    quiet: bool = False,
) -> str:
    """Convert `als_file` and return the path of the written .als file."""
    def log(message: str) -> None:
        if not quiet:
            print(message)

    als_file = add_als_extension_if_it_is_not_set(als_file)
    xml_text, was_gzip = read_project_text(als_file)
    old_header = read_header_attributes(xml_text)
    log(
        "Source header: MinorVersion={} SchemaChangeCount={} Creator={}".format(
            old_header.get("MinorVersion", "?"),
            old_header.get("SchemaChangeCount", "?"),
            old_header.get("Creator", "?"),
        )
    )

    new_header = resolve_version(version, reference_file)
    log(
        "Target header: MinorVersion={} SchemaChangeCount={} Creator={}".format(
            new_header["MinorVersion"], new_header["SchemaChangeCount"], new_header["Creator"]
        )
    )

    # --- optional structural normalisation (needs a real XML parse) --------
    if normalize and minor_of(new_header["MinorVersion"]) >= 12.1:
        log(
            "Note: --normalize is meant for targets older than 12.1; the target "
            f"{new_header['MinorVersion']} understands this data, so nothing was removed."
        )
        normalize = False

    if normalize:
        root = ET.fromstring(xml_text.encode("utf-8"))
        changes = normalize_for_older_schema(root, minor_of(new_header["MinorVersion"]))
        if changes:
            log("Normalisation applied:")
            for change in changes:
                log(f"  - {change}")
            xml_text = XML_DECLARATION + ET.tostring(root, encoding="unicode") + "\n"
        else:
            log("Normalisation: nothing to remove.")

    source_minor = minor_of(old_header.get("MinorVersion", ""))
    target_minor = minor_of(new_header["MinorVersion"])
    if target_minor < source_minor and not normalize:
        if target_minor < 12.1:
            log(
                "Note: the set was saved by a newer Live. If it uses features that did not\n"
                "      exist in the target version, Live may still refuse it -- then run\n"
                "      again with --normalize, or with --reference SONG_OF_THAT_VERSION.als."
            )
        else:
            log(
                "Note: the set was saved by a newer Live. Data that 12.3/12.4 added is\n"
                "      invisible to this tool, so if the target refuses the file, use\n"
                "      --reference SONG_SAVED_BY_THAT_VERSION.als (see --audit)."
            )

    # --- header patch (textual: the rest of the document is untouched) -----
    xml_text = patch_header(xml_text, new_header)

    # --- output ------------------------------------------------------------
    if in_place:
        destination = als_file
    elif output_file:
        destination = output_file
    else:
        stem, _ = os.path.splitext(als_file)
        destination = f"{stem}_{version}.als"

    if make_backup and os.path.abspath(destination) == os.path.abspath(als_file):
        backup = als_file + ".bak"
        with open(als_file, "rb") as source, open(backup, "wb") as target:
            target.write(source.read())
        log(f"Backup written to {backup!r}")

    encoded = xml_text.encode("utf-8")
    payload = gzip_bytes(encoded) if (was_gzip or not destination.lower().endswith(".xml")) else encoded
    write_bytes_atomic(destination, payload, mode=source_mode(als_file))
    log(f"New Ableton project created in {destination!r}")

    if keep_xml:
        xml_path = os.path.splitext(destination)[0] + ".xml"
        write_bytes_atomic(xml_path, encoded, mode=source_mode(als_file))
        log(f"Uncompressed XML kept in {xml_path!r}")

    return destination


def show_info(als_file: str) -> None:
    als_file = add_als_extension_if_it_is_not_set(als_file)
    xml_text, was_gzip = read_project_text(als_file)
    header = read_header_attributes(xml_text)
    print(f"File:       {als_file}")
    print(f"Container:  {'gzip' if was_gzip else 'plain XML (not compressed!)'}")
    for name in ("MajorVersion",) + HEADER_ATTRIBUTES + ("Revision",):
        print(f"{name + ':':12} {header.get(name, '-')}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Change the Ableton Live version stored in an .als project."
    )
    parser.add_argument("als_file", type=str, help="Path to the Ableton project '.als' file.")
    parser.add_argument(
        "ableton_version_to_set",
        type=str,
        nargs="?",
        default=None,
        help=f"Target Ableton version (default: {DEFAULT_ABLETON_VERSION}). "
             "Other table entries: " + ", ".join(sorted(ABLETON_VERSIONS)) + ".",
    )
    parser.add_argument("-o", "--output", type=str, default=None,
                        help="Output file (default: <name>_<version>.als next to the input).")
    parser.add_argument("-i", "--in-place", action="store_true",
                        help="Overwrite the input file (creates a .bak backup).")
    parser.add_argument("--no-backup", action="store_true",
                        help="Do not create a .bak file when --in-place is used.")
    parser.add_argument("--xml", action="store_true", default=False,
                        help="Also keep the uncompressed .xml next to the output.")
    parser.add_argument("--normalize", action="store_true", default=False,
                        help="Best effort: drop/rename elements the target version does not know.")
    parser.add_argument("--reference", type=str, default=None,
                        help="Take MinorVersion/SchemaChangeCount/Creator from this .als file "
                             "that was really saved by the target Live version.")
    parser.add_argument("--info", action="store_true", default=False,
                        help="Only print the version stored in the file and exit.")
    parser.add_argument("--audit", action="store_true", default=False,
                        help="Report which newer-than-12.0 features the set contains "
                             "and which target versions are realistic.")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.info:
            show_info(args.als_file)
            return 0

        if args.audit:
            return audit(args.als_file)

        if args.reference:
            version = args.ableton_version_to_set or ""   # --reference wins
        else:
            version = args.ableton_version_to_set or DEFAULT_ABLETON_VERSION

        convert(
            als_file=args.als_file,
            version=version,
            output_file=args.output,
            keep_xml=args.xml,
            normalize=args.normalize,
            reference_file=args.reference,
            in_place=args.in_place,
            make_backup=not args.no_backup,
        )
        return 0
    except (FileNotFoundError, ValueError, ET.ParseError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
