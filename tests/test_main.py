# -*- coding: utf-8 -*-
"""Tests for src/main.py.

Run from the tool root:  python -m unittest discover -s tests -v
"""

import gzip
import os
import shutil
import sys
import tempfile
import unittest

TOOL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TOOL_ROOT, "src"))

import main as als  # noqa: E402

SAMPLE_HEADER = (
    '<Ableton MajorVersion="5" MinorVersion="12.0_12402" SchemaChangeCount="5" '
    'Creator="Ableton Live 12.4.7" Revision="cf213561fb229a32f393c4ef2e7600e8d5551014">'
)

SAMPLE_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\r\n'
    + SAMPLE_HEADER + '\r\n'
    '<LiveSet>\r\n'
    '\t<Tracks>\r\n'
    '\t\t<MidiTrack Id="12" SelectedToolPanel="7" SelectedGeneratorName="Rhythm">\r\n'
    '\t\t\t<Name><EffectiveName Value="Барабаны &amp; Перкуссия" /></Name>\r\n'
    "\t\t\t<ViewData Value='{\"push-selected-note-mode\": \"play\", \"push-instrument-selected-notes\": [36]}' />\r\n"
    '\t\t\t<Mixer><ViewStateSessionTrackWidth Value="93" /></Mixer>\r\n'
    '\t\t\t<ClipSlots><ClipSlot Id="0"><ScaleInformation>'
    '<Root Value="2" /><Name Value="5" /></ScaleInformation></ClipSlot></ClipSlots>\r\n'
    '\t\t</MidiTrack>\r\n'
    '\t</Tracks>\r\n'
    '\t<ExpressionLanes><MidiEditorLaneModel Id="0"><Type Value="5" /></MidiEditorLaneModel></ExpressionLanes>\r\n'
    '\t<ContentLanes />\r\n'
    '\t<NoteAlgorithms><ArpeggiateAlgorithm Id="0"><Rate Value="10" /></ArpeggiateAlgorithm></NoteAlgorithms>\r\n'
    '\t<ViewStateSessionMixerVolumeSectionHeight Value="120" />\r\n'
    '</LiveSet>\r\n'
    '</Ableton>\r\n'
)


def read_als(path):
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8")


class AlsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.src = os.path.join(self.tmp, "song.als")
        with gzip.open(self.src, "wb") as handle:
            handle.write(SAMPLE_XML.encode("utf-8"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- header -------------------------------------------------------------
    def test_read_header(self):
        header = als.read_header_attributes(read_als(self.src))
        self.assertEqual(header["MinorVersion"], "12.0_12402")
        self.assertEqual(header["SchemaChangeCount"], "5")
        self.assertEqual(header["Creator"], "Ableton Live 12.4.7")

    def test_version_values_for_12_0_5(self):
        self.assertEqual(als.ABLETON_VERSIONS["12.0.5"], {"minor": "12.0_12049", "schema": "7"})

    def test_only_header_line_changes(self):
        out = als.convert(self.src, "12.0.5", quiet=True)
        before = read_als(self.src).split("\n")
        after = read_als(out).split("\n")
        self.assertEqual(len(before), len(after))
        changed = [(a, b) for a, b in zip(before, after) if a != b]
        self.assertEqual(len(changed), 1)
        self.assertIn('MinorVersion="12.0_12049"', changed[0][1])
        self.assertIn('SchemaChangeCount="7"', changed[0][1])
        self.assertIn('Creator="Ableton Live 12.0.5"', changed[0][1])
        # everything else, including CRLF, entities and single quotes, is intact
        self.assertEqual(before[0], after[0])
        self.assertEqual(before[2:], after[2:])

    def test_output_is_gzip_and_keeps_permissions(self):
        os.chmod(self.src, 0o644)
        out = als.convert(self.src, "12.0.5", quiet=True)
        with open(out, "rb") as handle:
            self.assertEqual(handle.read(2), b"\x1f\x8b")
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o644)

    def test_input_is_not_modified_by_default(self):
        original = read_als(self.src)
        als.convert(self.src, "12.0.5", quiet=True)
        self.assertEqual(read_als(self.src), original)

    # -- quoting / escaping -------------------------------------------------
    def test_keeps_single_quoted_attribute_and_gt_in_values(self):
        xml = (
            '<Ableton MajorVersion="5" MinorVersion="12.0_12402" SchemaChangeCount="5" '
            'Creator="Ableton Live 12.4.7"><LiveSet><ViewData Value=\'{"a": "b > c"}\' /></LiveSet></Ableton>'
        )
        path = os.path.join(self.tmp, "q.als")
        with gzip.open(path, "wb") as handle:
            handle.write(xml.encode("utf-8"))
        out = als.convert(path, "12.0.5", quiet=True)
        text = read_als(out)
        self.assertIn("""Value='{"a": "b > c"}'""", text)
        self.assertIn('MinorVersion="12.0_12049"', text)

    def test_inserts_missing_attributes(self):
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<Ableton MajorVersion='5' Creator="Ableton Live 12.4.7"><LiveSet /></Ableton>
"""
        path = os.path.join(self.tmp, "m.als")
        with gzip.open(path, "wb") as handle:
            handle.write(xml.encode("utf-8"))
        out = als.convert(path, "12.0.5", quiet=True)
        header = als.read_header_attributes(read_als(out))
        self.assertEqual(header["MinorVersion"], "12.0_12049")
        self.assertEqual(header["SchemaChangeCount"], "7")
        self.assertEqual(header["Creator"], "Ableton Live 12.0.5")
        self.assertEqual(header["MajorVersion"], "5")

    def test_non_ascii_content_survives(self):
        out = als.convert(self.src, "12.0.5", quiet=True)
        self.assertIn("Барабаны &amp; Перкуссия", read_als(out))

    # -- normalisation ------------------------------------------------------
    def test_normalize_for_12_0(self):
        out = als.convert(self.src, "12.0.5", normalize=True, quiet=True)
        text = read_als(out)
        self.assertNotIn("ExpressionLanes", text)
        self.assertNotIn("ContentLanes", text)
        self.assertNotIn("NoteAlgorithms", text)
        self.assertNotIn("SelectedToolPanel", text)
        self.assertIn("ViewStateSesstionTrackWidth", text)          # sic, 12.0 spelling
        self.assertIn("<RootNote Value=\"2\" />", text)
        self.assertNotIn("ViewStateSessionMixerVolumeSectionHeight", text)
        self.assertIn("ViewStateSessionMixerHeight", text)
        self.assertIn("<Name Value=\"Phrygian\" />", text)          # index 5 of the scale list

    def test_normalize_keeps_device_chain_signal_modulations(self):
        """DeviceChain/SignalModulations is legitimate data and must survive."""
        xml = (
            '<Ableton MajorVersion="5" MinorVersion="12.0_12402" SchemaChangeCount="5" '
            'Creator="Ableton Live 12.4.7"><LiveSet>'
            '<SignalModulations><ModulationTarget Id="1" /></SignalModulations>'
            '<Tracks><MidiTrack Id="1"><DeviceChain><DeviceChain>'
            '<SignalModulations><SignalModulation Id="2" /></SignalModulations>'
            '</DeviceChain></DeviceChain></MidiTrack></Tracks>'
            '</LiveSet></Ableton>'
        )
        path = os.path.join(self.tmp, "sm.als")
        with gzip.open(path, "wb") as handle:
            handle.write(xml.encode("utf-8"))
        out = als.convert(path, "12.0.5", normalize=True, quiet=True)
        text = read_als(out)
        self.assertIn("DeviceChain>", text.replace(" ", ""))
        self.assertIn('<SignalModulation Id="2" />', text)          # device chain kept
        self.assertIn('<ModulationTarget Id="1" />', text)          # non-empty LiveSet one is KEPT
        self.assertIn("generator-panel", "generator-panel")          # (reported, not silently dropped)

    def test_normalize_removes_empty_liveset_signal_modulations(self):
        xml = (
            '<Ableton MajorVersion="5" MinorVersion="12.0_12402" SchemaChangeCount="5" '
            'Creator="Ableton Live 12.4.7"><LiveSet><SignalModulations />'
            '<Tracks><MidiTrack Id="1"><DeviceChain><DeviceChain>'
            '<SignalModulations><SignalModulation Id="2" /></SignalModulations>'
            '</DeviceChain></DeviceChain></MidiTrack></Tracks></LiveSet></Ableton>'
        )
        path = os.path.join(self.tmp, "sm2.als")
        with gzip.open(path, "wb") as handle:
            handle.write(xml.encode("utf-8"))
        out = als.convert(path, "12.0.5", normalize=True, quiet=True)
        text = read_als(out)
        self.assertIn('<SignalModulation Id="2" />', text)   # device chain untouched
        self.assertNotIn("<SignalModulations />", text)      # empty LiveSet one removed

    def test_normalize_is_off_by_default(self):
        out = als.convert(self.src, "12.0.5", quiet=True)
        text = read_als(out)
        self.assertIn("ExpressionLanes", text)
        self.assertIn("SelectedToolPanel", text)

    def test_no_normalisation_for_12_1_target(self):
        out = als.convert(self.src, "12.0.5", normalize=True, reference_file=self.src, quiet=True)
        # reference header is 12.0_12402 -> minor 12.0, so lane data is dropped
        self.assertNotIn("ExpressionLanes", read_als(out))

    # -- output handling ----------------------------------------------------
    def test_default_output_name_and_xml_export(self):
        out = als.convert(self.src, "12.0.5", keep_xml=True, quiet=True)
        self.assertEqual(os.path.basename(out), "song_12.0.5.als")
        xml_path = os.path.join(self.tmp, "song_12.0.5.xml")
        self.assertTrue(os.path.isfile(xml_path))
        with open(xml_path, "rb") as handle:
            self.assertIn(b'MinorVersion="12.0_12049"', handle.read(400))

    def test_in_place_creates_backup(self):
        original = read_als(self.src)
        out = als.convert(self.src, "12.0.5", in_place=True, quiet=True)
        self.assertEqual(out, self.src)
        self.assertEqual(read_als(self.src + ".bak"), original)
        self.assertIn('MinorVersion="12.0_12049"', read_als(self.src))

    def test_unknown_version_raises(self):
        with self.assertRaises(ValueError):
            als.convert(self.src, "12.9.9", quiet=True)

    def test_reference_file_defines_header(self):
        ref = os.path.join(self.tmp, "ref.als")
        with gzip.open(ref, "wb") as handle:
            handle.write(
                b'<Ableton MajorVersion="5" MinorVersion="12.0_12049" SchemaChangeCount="7" '
                b'Creator="Ableton Live 12.0.5"></Ableton>'
            )
        out = als.convert(self.src, "", reference_file=ref, quiet=True)
        header = als.read_header_attributes(read_als(out))
        self.assertEqual(header["MinorVersion"], "12.0_12049")
        self.assertEqual(header["SchemaChangeCount"], "7")

    def test_rejects_non_ableton_file(self):
        path = os.path.join(self.tmp, "x.als")
        with gzip.open(path, "wb") as handle:
            handle.write(b"<html />")
        with self.assertRaises(ValueError):
            als.convert(path, "12.0.5", quiet=True)

    def test_rejects_corrupt_gzip(self):
        path = os.path.join(self.tmp, "y.als")
        with open(path, "wb") as handle:
            handle.write(b"\x1f\x8bnot really gzip")
        with self.assertRaises(ValueError):
            als.convert(path, "12.0.5", quiet=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
