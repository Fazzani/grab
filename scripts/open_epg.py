import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
from unicodedata import name as unicode_name


CHANNEL_ALIASES = {
    "MBC1Ar.sa": "MBC",
    "MBC2Ar.sa": "MBC 2",
    "MBC3Ar.sa": "MBC 3",
    "MBC4Ar.sa": "MBC 4",
    "DubaiTVAr.sa": "Dubai TV",
    "CBCDramaAr.sa": "CBC Drama",
}


def xmltv_time(value):
    value = value.strip()
    if len(value) == 14:
        value += " +0000"
    return datetime.strptime(value, "%Y%m%d%H%M%S %z")


def active_start(programme, now):
    try:
        start = xmltv_time(programme.get("start", ""))
        stop = programme.get("stop")
        if stop:
            return start if xmltv_time(stop) > max(start, now) else None
        return start if start >= now else None
    except ValueError:
        return None


def has_arabic_title(programme):
    for title in programme.iterfind("title"):
        language = title.get("lang", "").lower().partition("-")[0]
        if language in {"ar", "ara"}:
            return True
        if not language and any(
            unicode_name(char, "").startswith(("ARABIC LETTER ", "ARABIC LIGATURE "))
            for char in title.text or ""
        ):
            return True
    return False


def read_open_epg(path, now):
    channels = {}
    programmes = defaultdict(dict)
    arabic_ids = set()
    entries = ET.iterparse(path, events=("start", "end"))
    _, root = next(entries)
    if root.tag != "tv":
        raise ValueError("Open-EPG feed must have a <tv> root")

    for event, element in entries:
        if event != "end":
            continue
        if element.tag == "channel":
            if source_id := element.get("id"):
                channels[source_id] = element
            root.clear()
        elif element.tag == "programme":
            source_id = element.get("channel", "")
            if source_id and not source_id.endswith("En.sa"):
                if source_id not in arabic_ids and (source_id.endswith("Ar.sa") or has_arabic_title(element)):
                    arabic_ids.add(source_id)
                if (start := active_start(element, now)) is not None:
                    programmes[source_id].setdefault(start, element)
            root.clear()

    return channels, {
        source_id: schedule for source_id, schedule in programmes.items()
        if source_id in arabic_ids and source_id in channels
    }


def supplement(guide_path, source_path, now):
    channels, programmes = read_open_epg(source_path, now)
    if not programmes:
        raise ValueError("No current or upcoming Arabic programmes in the Open-EPG feed")

    tree = ET.parse(guide_path)
    guide = tree.getroot()
    declared = {channel.get("id") for channel in guide.iterfind("channel")}
    target_by_source = {source_id: CHANNEL_ALIASES.get(source_id, source_id) for source_id in programmes}
    target_ids = set(target_by_source.values())
    covered = {
        programme.get("channel")
        for programme in guide.iterfind("programme")
        if programme.get("channel") in target_ids and active_start(programme, now) is not None
    }

    extra_channels = []
    extra_programmes = []
    added = dict.fromkeys(target_by_source.values(), 0)
    for source_id, target_id in target_by_source.items():
        if target_id in covered:
            continue
        if target_id not in declared:
            channel = channels[source_id]
            channel.set("id", target_id)
            extra_channels.append(channel)
        for programme in programmes[source_id].values():
            programme.set("channel", target_id)
            extra_programmes.append(programme)
            added[target_id] += 1
        covered.add(target_id)

    if extra_programmes:
        first_programme = next((i for i, element in enumerate(guide) if element.tag == "programme"), len(guide))
        guide[first_programme:first_programme] = extra_channels
        guide.extend(extra_programmes)
        tree.write(guide_path, encoding="UTF-8", xml_declaration=True)
    return added


if __name__ == "__main__":
    try:
        added = supplement(sys.argv[1], sys.argv[2], datetime.now(timezone.utc))
    except (OSError, ET.ParseError, ValueError) as error:
        sys.exit(f"Open-EPG import failed: {error}")
    for target_id in CHANNEL_ALIASES.values():
        print(f"Open-EPG {target_id}: {added.get(target_id, 0)} programmes added")
    print(f"Open-EPG added {sum(added.values())} programmes for {sum(n > 0 for n in added.values())} channels")
