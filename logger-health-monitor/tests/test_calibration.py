import codecs
from datetime import date

from calibration import item_from_description, parse_due_date, parse_setup_file, parse_setup_text


# --- reading dates ----------------------------------------------------------


def test_uk_two_digit_year_is_day_first():
    assert parse_due_date("VT array _ 24/11/27") == date(2027, 11, 24)


def test_four_digit_year_and_other_separators():
    assert parse_due_date("CT _ 05/01/2028") == date(2028, 1, 5)
    assert parse_due_date("CT _ 05.01.28") == date(2028, 1, 5)
    assert parse_due_date("CT _ 5-1-28") == date(2028, 1, 5)


def test_impossible_date_is_ignored():
    assert parse_due_date("VT _ 31/02/27") is None
    assert parse_due_date("VT _ 31/02/27 then 12/03/27") == date(2027, 3, 12)


def test_no_date():
    assert parse_due_date("VT array") is None
    assert item_from_description("VT array") is None


def test_equipment_name_drops_separator_and_cal_due_words():
    item = item_from_description("Rogowski coil R3 _ cal due: 10/01/27", channel="I_Return")
    assert item.equipment == "Rogowski coil R3"
    assert item.channel == "I_Return"
    assert item.due == date(2027, 1, 10)


# --- reading setup files ----------------------------------------------------


def test_xml_child_elements():
    xml = """<?xml version="1.0"?><Setup><Channels>
      <Channel><Name>U_OCL</Name><Description>VT array _ 24/11/27</Description></Channel>
      <Channel><Name>I_F1</Name><Description>CT 2000-1A _ 01/03/27</Description></Channel>
    </Channels></Setup>"""
    result = parse_setup_text(xml)
    assert result.method == "xml"
    assert {(i.channel, i.equipment, i.due) for i in result.items} == {
        ("U_OCL", "VT array", date(2027, 11, 24)),
        ("I_F1", "CT 2000-1A", date(2027, 3, 1)),
    }


def test_xml_attributes_and_namespace():
    xml = '<s:Setup xmlns:s="urn:x"><s:Ch Name="U1" Description="VT _ 24/11/27"/></s:Setup>'
    (item,) = parse_setup_text(xml).items
    assert (item.channel, item.equipment) == ("U1", "VT")


def test_xml_name_found_on_parent_element():
    xml = "<Setup><Channel><Name>U1</Name><Info><Description>VT _ 01/02/27</Description></Info></Channel></Setup>"
    (item,) = parse_setup_text(xml).items
    assert item.channel == "U1"


def test_xml_ignores_dates_outside_description_fields():
    xml = "<Setup><SavedOn>08/12/2026</SavedOn><Channel Name='U1' Description='VT _ 01/02/27'/></Setup>"
    result = parse_setup_text(xml)
    assert [i.due for i in result.items] == [date(2027, 2, 1)]


def test_duplicates_removed():
    xml = "<S><C Name='U1' Description='VT _ 01/02/27'/><C Name='U1' Description='VT _ 01/02/27'/></S>"
    assert len(parse_setup_text(xml).items) == 1


def test_text_fallback_when_not_xml():
    text = "U_OCL;VT array _ 24/11/27\nI_F1;CT 2000-1A _ 01/03/27\nSaved 08/12/2026"
    result = parse_setup_text(text)
    assert result.method == "text"
    assert [(i.equipment, i.due) for i in result.items] == [
        ("VT array", date(2027, 11, 24)),
        ("CT 2000-1A", date(2027, 3, 1)),
    ]


def test_nothing_found_is_reported_not_hidden():
    result = parse_setup_text("<Setup><Channel Name='U1' Description='VT array'/></Setup>")
    assert result.items == [] and result.method == "none"
    assert "No 'Equipment _ DD/MM/YY'" in result.note


def test_utf16_file_with_bom(tmp_path):
    path = tmp_path / "setup.dxs"
    path.write_bytes(codecs.BOM_UTF16_LE + "<S><C Name='U1' Description='VT _ 24/11/27'/></S>".encode("utf-16-le"))
    (item,) = parse_setup_file(path).items
    assert item.due == date(2027, 11, 24)
