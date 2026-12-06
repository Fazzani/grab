import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from scripts.open_epg import supplement


NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
START = "20261206130000 +0000"
STOP = "20261206140000 +0000"


def add_channel(guide, channel_id, name=None):
    channel = ET.SubElement(guide, "channel", id=channel_id)
    ET.SubElement(channel, "display-name").text = name or channel_id


def add_programme(guide, channel_id, title, start=START, stop=STOP, lang="ar"):
    programme = ET.SubElement(guide, "programme", channel=channel_id, start=start, stop=stop)
    element = ET.SubElement(programme, "title")
    if lang:
        element.set("lang", lang)
    element.text = title


class OpenEpgTests(unittest.TestCase):
    def setUp(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.guide_path = work / "guide.xml"
        self.source_path = work / "open-epg.xml"

    def write_guides(self, guide, source):
        ET.ElementTree(guide).write(self.guide_path, encoding="UTF-8")
        ET.ElementTree(source).write(self.source_path, encoding="UTF-8")

    def test_maps_the_six_legacy_ids_and_keeps_existing_metadata(self):
        expected = {
            "MBC1Ar.sa": "MBC",
            "MBC2Ar.sa": "MBC 2",
            "MBC3Ar.sa": "MBC 3",
            "MBC4Ar.sa": "MBC 4",
            "DubaiTVAr.sa": "Dubai TV",
            "CBCDramaAr.sa": "CBC Drama",
        }
        guide, source = ET.Element("tv"), ET.Element("tv")
        add_channel(guide, "MBC 2", "MBC 2 original")
        add_channel(guide, "other")
        add_programme(guide, "other", "Original")
        for source_id in (*expected, "MBC2En.sa", "other.sa"):
            add_channel(source, source_id)
        for source_id in expected:
            add_programme(source, source_id, f"برنامج {source_id}")
        add_programme(source, "MBC2En.sa", "عنوان مترجم")
        add_programme(source, "other.sa", "English programme", lang="en")
        add_programme(source, "MBC2Ar.sa", "Duplicate", "20261206160000 +0300", "20261206170000 +0300")
        add_programme(source, "MBC1Ar.sa", "Expired", "20261206100000 +0000", "20261206110000 +0000")
        self.write_guides(guide, source)

        self.assertEqual(supplement(self.guide_path, self.source_path, NOW), dict.fromkeys(expected.values(), 1))
        result = ET.parse(self.guide_path).getroot()
        channel_ids = [channel.get("id") for channel in result.findall("channel")]
        self.assertCountEqual(channel_ids, [*expected.values(), "other"])
        self.assertTrue(all(child.tag == "channel" for child in list(result)[:len(channel_ids)]))
        self.assertEqual(result.findtext("channel[@id='MBC 2']/display-name"), "MBC 2 original")
        self.assertEqual(result.findtext("programme[@channel='other']/title"), "Original")
        for source_id, target_id in expected.items():
            with self.subTest(target_id=target_id):
                programme, = result.findall(f"programme[@channel='{target_id}']")
                self.assertEqual((programme.get("start"), programme.get("stop")), (START, STOP))
                self.assertEqual(programme.findtext("title[@lang='ar']"), f"برنامج {source_id}")

    def test_imports_arabic_schedules_outside_the_legacy_mapping(self):
        guide, source = ET.Element("tv"), ET.Element("tv")
        fixtures = (
            ("ADSports1Ar.sa", "Live match", None),
            ("DubaiAr.sa", "خيوط القدر", None),
            ("AbuDhabiTV.sa", "مسلسل", None),
            ("CBC.sa", "Al Hayat", "ar-SA"),
            ("ClubEn.sa", "مسلسل", None),
            ("Other.sa", "١٣:٠٠", None),
            ("EnglishTitle.sa", "عنوان مترجم", "en"),
        )
        for channel_id, _, _ in fixtures:
            add_channel(source, channel_id)
        add_channel(source, "InactiveAr.sa")
        for channel_id, title, lang in fixtures:
            add_programme(source, channel_id, title, lang=lang)
        add_programme(source, "AbuDhabiTV.sa", "International film", STOP, "20261206150000 +0000", "en")
        add_programme(source, "MissingChannelAr.sa", "بلا معرّف")
        self.write_guides(guide, source)

        expected = {"ADSports1Ar.sa": 1, "DubaiAr.sa": 1, "AbuDhabiTV.sa": 2, "CBC.sa": 1}
        self.assertEqual(supplement(self.guide_path, self.source_path, NOW), expected)
        result = ET.parse(self.guide_path).getroot()
        self.assertCountEqual([channel.get("id") for channel in result.findall("channel")], expected.keys())
        self.assertCountEqual(
            [programme.get("channel") for programme in result.findall("programme")],
            [channel_id for channel_id, count in expected.items() for _ in range(count)],
        )

    def test_keeps_a_primary_programme_already_running_and_can_be_repeated(self):
        guide, source = ET.Element("tv"), ET.Element("tv")
        primary_channels = ("MBC", "MBC 2", "MBC 3", "MBC 4", "Dubai TV")
        for channel_id in primary_channels:
            add_channel(guide, channel_id)
        for channel_id in primary_channels:
            add_programme(guide, channel_id, "Primary", "20261206110000", "20261206123000")
        add_channel(source, "MBC1Ar.sa")
        add_channel(source, "CBCDramaAr.sa")
        add_programme(source, "MBC1Ar.sa", "Fallback")
        add_programme(source, "CBCDramaAr.sa", "Drama")
        self.write_guides(guide, source)

        added = supplement(self.guide_path, self.source_path, NOW)
        self.assertEqual((added["MBC"], added["CBC Drama"]), (0, 1))
        result = ET.parse(self.guide_path)
        self.assertEqual([p.findtext("title") for p in result.findall("programme[@channel='MBC']")], ["Primary"])
        before_retry = self.guide_path.read_bytes()
        self.assertEqual(sum(supplement(self.guide_path, self.source_path, NOW).values()), 0)
        self.assertEqual(self.guide_path.read_bytes(), before_retry)

    def test_rejects_a_feed_without_current_arabic_programmes(self):
        guide, source = ET.Element("tv"), ET.Element("tv")
        add_channel(source, "MBC1En.sa")
        add_channel(source, "MBC1Ar.sa")
        add_programme(source, "MBC1En.sa", "Valid", lang="en")
        add_programme(source, "MBC1Ar.sa", "Expired", "20261206100000 +0000", "20261206110000 +0000")
        self.write_guides(guide, source)

        before = self.guide_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "No current or upcoming Arabic programmes"):
            supplement(self.guide_path, self.source_path, NOW)
        self.assertEqual(self.guide_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
