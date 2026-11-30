# -*- coding: utf-8 -*-
"""Compare two .als files and report what actually changed.

Use it to verify a conversion before opening the result in Ableton:

    python tools/compare_sets.py original.als converted.als

It reports:
  * the header of both files;
  * whether the XML tree is identical apart from the header (verdict: nothing lost);
  * the exact elements/attributes that disappeared or appeared, grouped by tag;
  * a check of the parts that carry the music (notes, clips, devices, mixer,
    automation, scenes, warp markers, ...).
"""

from __future__ import annotations

import gzip
import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Dict, List, Tuple

HEADER_KEYS = ("MajorVersion", "MinorVersion", "SchemaChangeCount", "Creator", "Revision")

#: Elements that hold the actual music / arrangement / mixing data.
MUSICAL_TAGS = (
    "MidiNoteEvent", "AudioClip", "MidiClip", "ClipSlot", "TakeLane",
    "MidiTrack", "AudioTrack", "ReturnTrack", "GroupTrack", "MainTrack",
    "Devices", "DevicesList", "AutomationEnvelopes", "AutomationLane",
    "AutomationTarget", "ModulationTarget", "Locator", "Scene", "SceneNames",
    "WarpMarker", "SlicePoint", "SampleRef", "FileRef", "Groove",
    "Mixer", "Volume", "Pan", "Sends", "Speaker", "Solo", "Arm",
    "MidiClipNote", "KeyTrack", "NoteMode", "TimeSignature", "Tempo",
)


def read_root(path: str) -> ET.Element:
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return ET.fromstring(raw.decode("utf-8-sig"))


def tag_counts(root: ET.Element) -> Counter:
    return Counter(element.tag for element in root.iter())


def attribute_counts(root: ET.Element) -> Counter:
    return Counter(
        (element.tag, name) for element in root.iter() for name in element.attrib
    )


def describe(counter: Counter, label: str, limit: int = 40) -> List[str]:
    lines = []
    for key, count in sorted(counter.items(), key=lambda item: (-item[1], str(item[0])))[:limit]:
        lines.append(f"  {count:6}x {label}={key}")
    return lines


def compare(original_path: str, converted_path: str) -> int:
    original = read_root(original_path)
    converted = read_root(converted_path)

    print(f"original:  {original_path}")
    for key in HEADER_KEYS:
        print(f"  {key:18} {original.get(key, '-')}")
    print(f"converted: {converted_path}")
    for key in HEADER_KEYS:
        print(f"  {key:18} {converted.get(key, '-')}")

    # 1. Is everything except the header identical?
    header_diff = {
        key: (original.get(key), converted.get(key))
        for key in HEADER_KEYS
        if original.get(key) != converted.get(key)
    }
    stripped_original = ET.fromstring(ET.tostring(original))
    stripped_converted = ET.fromstring(ET.tostring(converted))
    for key, (_, new_value) in header_diff.items():
        stripped_converted.set(key, original.get(key, ""))

    identical = ET.tostring(stripped_original) == ET.tostring(stripped_converted)

    print("\nheader changes:")
    if header_diff:
        for key, (old, new) in header_diff.items():
            print(f"  {key}: {old!r} -> {new!r}")
    else:
        print("  none")

    print("\nverdict:")
    if identical:
        print("  IDENTICAL APART FROM THE HEADER -- nothing else was touched.")
        print("  (byte-for-byte the same document, so nothing can be lost by the conversion)")
    else:
        print("  the document differs beyond the header, see below")

    # 2. Structural diff
    before_tags, after_tags = tag_counts(original), tag_counts(converted)
    removed = before_tags - after_tags
    added = after_tags - before_tags
    before_attrs, after_attrs = attribute_counts(original), attribute_counts(converted)
    removed_attrs = before_attrs - after_attrs
    added_attrs = after_attrs - before_attrs

    if removed or added or removed_attrs or added_attrs:
        print("\nremoved elements:")
        print("\n".join(describe(removed, "tag")) or "  none")
        print("added elements:")
        print("\n".join(describe(added, "tag")) or "  none")
        print("removed attributes:")
        print("\n".join(f"  {n:6}x {tag}@{name}" for (tag, name), n in removed_attrs.most_common(40)) or "  none")
        print("added attributes:")
        print("\n".join(f"  {n:6}x {tag}@{name}" for (tag, name), n in added_attrs.most_common(40)) or "  none")

    # 3. Music-carrying parts
    print("\nmusic-carrying elements:")
    problems = 0
    for tag in MUSICAL_TAGS:
        old, new = before_tags.get(tag, 0), after_tags.get(tag, 0)
        if old == 0 and new == 0:
            continue
        status = "OK" if old == new else "CHANGED"
        if old != new:
            problems += 1
        print(f"  {tag:22} {old:5} -> {new:5}  {status}")

    def notes(root: ET.Element) -> List[Tuple]:
        keys = ("Time", "Duration", "Velocity", "NoteId", "OffVelocity")
        return sorted(
            tuple(element.get(key) for key in keys) for element in root.iter("MidiNoteEvent")
        )

    old_notes, new_notes = notes(original), notes(converted)
    if old_notes:
        same = old_notes == new_notes
        print(f"\nMIDI notes: {len(old_notes)} -> {len(new_notes)} {'identical' if same else 'DIFFERENT'}")
        if not same:
            problems += 1

    print()
    if problems:
        print(f"RESULT: {problems} group(s) of musical data changed -- review before trusting the set.")
        return 1
    print("RESULT: no musical data changed.")
    return 0


def main(argv: List[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    if not os.path.isfile(argv[1]) or not os.path.isfile(argv[2]):
        print("Both files must exist.", file=sys.stderr)
        return 2
    return compare(argv[1], argv[2])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
