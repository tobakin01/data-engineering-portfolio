"""
Read calibration due dates out of a Dewesoft setup file.

Convention used in the Dewesoft channel *Description* field:

    <equipment> _ <due date DD/MM/YY>        e.g.  "VT array _ 24/11/27"

The date is read day-first (UK), so 24/11/27 = 24 November 2027.
DD/MM/YYYY, and "." or "-" as separators, are also accepted.

The exact layout of Dewesoft's setup file is not assumed. Two methods are
tried in turn:

1. XML:  if the file is XML, look at every element for a field whose name
         contains "desc" (attribute or child element) holding a date, and
         take the channel name from a "...name" field on the same element
         (or its parent / grandparent).
2. Text: if that finds nothing, scan the raw text for anything shaped like
         "<equipment> _ <date>". No channel names in this mode.
"""

from __future__ import annotations

import codecs
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?!\d)")

# Text-scan fallback: "<equipment> _ [cal due] <date>"
TEXT_RE = re.compile(
    r"([A-Za-z0-9][^<>\"'=;,\t\r\n\x00_]{0,60}?)\s*_\s*"
    r"(?:cal(?:ibration)?\.?\s*(?:due)?\s*[:\-]?\s*)?"
    r"(\d{1,2}[/.\-]\d{1,2}[/.\-](?:\d{4}|\d{2}))(?!\d)",
    re.IGNORECASE,
)

# Words people tend to put between the equipment name and the date.
TRAILING_NOISE_RE = re.compile(r"[\s_\-:;,|]*(cal(ibration)?\.?\s*(due)?|due)?[\s_\-:;,|]*$", re.IGNORECASE)


@dataclass(frozen=True)
class CalibrationItem:
    channel: str  # channel name, "" when unknown
    equipment: str  # e.g. "VT array"
    due: date
    description: str  # original description text


@dataclass
class SetupParseResult:
    items: list = field(default_factory=list)
    method: str = "none"  # "xml", "text" or "none"
    note: str = ""


# --------------------------------------------------------------------------- dates


def parse_due_date(text: str) -> Optional[date]:
    """Last valid DD/MM/YY(YY) date in the text, or None."""
    found = None
    for m in DATE_RE.finditer(text):
        found = _to_date(m) or found
    return found


def _to_date(m: re.Match) -> Optional[date]:
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None  # e.g. 31/02/27 - not a real date


def item_from_description(description: str, channel: str = "") -> Optional[CalibrationItem]:
    """'VT array _ 24/11/27' -> CalibrationItem(equipment='VT array', due=2027-11-24)."""
    last_valid = None
    for m in DATE_RE.finditer(description):
        if _to_date(m):
            last_valid = m
    if last_valid is None:
        return None
    equipment = TRAILING_NOISE_RE.sub("", description[: last_valid.start()]).strip() or "(unnamed)"
    return CalibrationItem(channel=channel, equipment=equipment, due=_to_date(last_valid), description=description.strip())


# --------------------------------------------------------------------------- file reading


def decode_text(raw: bytes) -> str:
    """Bytes -> text, coping with UTF-8, UTF-16 (common on Windows) and ANSI."""
    if raw.startswith(codecs.BOM_UTF8):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", "replace")
    head = raw[:400]
    if head and head.count(b"\x00") > len(head) // 4:  # UTF-16 without a BOM
        return raw.decode("utf-16-le", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _local(tag: str) -> str:
    """Strip any XML namespace: '{ns}Name' -> 'Name'."""
    return tag.rsplit("}", 1)[-1]


def _fields(el: ET.Element) -> dict:
    """An element's attributes plus the text of its simple child elements."""
    fields = {_local(k): v for k, v in el.attrib.items()}
    for child in el:
        if len(child) == 0 and child.text and child.text.strip():
            fields.setdefault(_local(child.tag), child.text.strip())
    return fields


def _name_from(fields: dict) -> str:
    lowered = {k.lower(): v for k, v in fields.items()}
    for key in ("name", "channelname", "chname", "ch_name"):
        if lowered.get(key, "").strip():
            return lowered[key].strip()
    for key, value in lowered.items():
        if key.endswith("name") and "desc" not in key and value.strip():
            return value.strip()
    return ""


def items_from_xml(text: str) -> Optional[list]:
    """Calibration items from an XML setup. None if the text is not XML."""
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text)
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None

    parent = {child: p for p in root.iter() for child in p}
    items = []
    for el in root.iter():
        fields = _fields(el)
        for key, value in fields.items():
            if "desc" not in key.lower():
                continue
            # Channel name: same element first, then parent, then grandparent.
            channel, node = "", el
            for _ in range(3):
                if node is None:
                    break
                channel = _name_from(_fields(node))
                if channel:
                    break
                node = parent.get(node)
            item = item_from_description(value, channel)
            if item:
                items.append(item)
    return items


def items_from_text(text: str) -> list:
    """Fallback: find '<equipment> _ <date>' anywhere in the text."""
    items = []
    for m in TEXT_RE.finditer(text):
        item = item_from_description(f"{m.group(1).strip()} _ {m.group(2)}")
        if item:
            items.append(item)
    return items


def _dedupe(items: list) -> list:
    seen, unique = set(), []
    for item in items:
        key = (item.channel, item.equipment, item.due)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def parse_setup_text(text: str) -> SetupParseResult:
    xml_items = items_from_xml(text)
    if xml_items:
        return SetupParseResult(_dedupe(xml_items), "xml")
    text_items = items_from_text(text)
    if text_items:
        return SetupParseResult(_dedupe(text_items), "text", "Channel names not found - matched description text only")
    note = "No 'Equipment _ DD/MM/YY' dates found in the setup file"
    if xml_items is None and text.count("\x00") > len(text) // 10:
        note = "Setup file looks binary - descriptions could not be read"
    return SetupParseResult([], "none", note)


def parse_setup_file(path: Path) -> SetupParseResult:
    return parse_setup_text(decode_text(Path(path).read_bytes()))
