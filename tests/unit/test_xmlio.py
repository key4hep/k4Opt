"""Values of XML files a program reads, located by XPath and set in a copy (``k4opt.xmlio``)."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from k4opt.errors import XmlError
from k4opt.xmlio import (
    Edit,
    apply_edits,
    check_file,
    check_xpath,
    identity,
    parse,
    resolve,
    shortest,
    xml_declaration,
    xml_text,
)

# what a file of CLDConfig looks like: a license header with "--" inside its comment, which XML
# forbids and the parser of Pandora's settings (TinyXML) reads
SETTINGS = b"""<!--
-- Copyright (c) 2014-2024 Key4hep-Project.
--
  -->

<!-- Pandora settings xml file -->

<pandora>
    <ShouldDisplayAlgorithmInfo>false</ShouldDisplayAlgorithmInfo>
    <algorithm type = "PhotonReconstruction">
        <algorithm type = "ConeClustering" description = "PhotonClusterFormation">
            <ConeApproachMaxSeparation>250.</ConeApproachMaxSeparation>
        </algorithm>
        <HistogramFile>PandoraSettingsCLD/PandoraLikelihoodData9EBin.xml</HistogramFile>
    </algorithm>
    <algorithm type = "ConeClustering" instance = "Reclustering1">
        <TanConeAngleFine>0.24</TanConeAngleFine>
    </algorithm>
    <algorithm type = "ConeClustering" instance = "Reclustering2">
        <TanConeAngleFine>0.18</TanConeAngleFine>
    </algorithm>
    <Clustering distance="5.0" mode="fast"/>
    <Mixed>1<!-- a comment -->2</Mixed>
</pandora>
"""
FILE = "PandoraSettingsCLD/PandoraSettingsDefault.xml"
CONE = (
    "//algorithm[@type='PhotonReconstruction']/algorithm[@description='PhotonClusterFormation']"
    "/ConeApproachMaxSeparation"
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A private copy of a job's directory, holding the settings."""
    (tmp_path / "job" / "PandoraSettingsCLD").mkdir(parents=True)
    (tmp_path / "job" / FILE).write_bytes(SETTINGS)
    return tmp_path / "job"


def test_an_element_s_text_and_an_attribute_are_located() -> None:
    cone, distance = resolve(SETTINGS, FILE, [CONE, "/pandora/Clustering/@distance"])
    assert (cone.location, cone.attribute, cone.value) == (
        "/pandora/algorithm[1]/algorithm/ConeApproachMaxSeparation",
        None,
        "250.",
    )
    assert cone.line == 12
    assert (distance.location, distance.attribute, distance.value) == (
        "/pandora/Clustering",
        "distance",
        "5.0",
    )


@pytest.mark.parametrize(
    ("xpath", "message"),
    [
        ("//Nope", "selects nothing"),
        (
            "//TanConeAngleFine",
            "selects 2 values; it must select exactly one, so say which (or name each as a target "
            "of its own):\n  //algorithm[@instance='Reclustering1']/TanConeAngleFine\n"
            "  //algorithm[@instance='Reclustering2']/TanConeAngleFine",
        ),
        ("count(//algorithm)", "computes the value 4.0"),
        ("/pandora/ShouldDisplayAlgorithmInfo/text()", "selects text, not an element"),
        ("/pandora/algorithm[1]", "holds more than text"),
        ("/pandora/Mixed", "holds more than text"),
        ("/pandora/Clustering/@nope", "selects nothing"),
        ("x:y", "Undefined namespace prefix"),
    ],
)
def test_an_expression_must_land_on_one_value_of_its_own(xpath: str, message: str) -> None:
    with pytest.raises(XmlError, match=re.escape(message)):
        resolve(SETTINGS, FILE, [xpath])


def test_two_expressions_of_one_value_are_refused() -> None:
    with pytest.raises(XmlError, match="both select /pandora/Clustering/@distance"):
        resolve(SETTINGS, FILE, ["//Clustering/@distance", "/pandora/Clustering/@distance"])


def test_each_value_an_expression_selects_is_told_apart_as_a_person_would() -> None:
    tree = parse(SETTINGS, FILE)
    cone = tree.xpath(CONE)[0]
    assert shortest(tree, cone) == "//ConeApproachMaxSeparation"  # the only one: its tag will do
    fine = tree.xpath("//TanConeAngleFine")
    assert [shortest(tree, each) for each in fine] == [
        "//algorithm[@instance='Reclustering1']/TanConeAngleFine",
        "//algorithm[@instance='Reclustering2']/TanConeAngleFine",
    ]
    clustering = tree.xpath("/pandora/Clustering")[0]
    assert shortest(tree, clustering, "mode") == "//Clustering/@mode"


def test_a_file_with_other_errors_than_a_comment_s_hyphens_is_refused() -> None:
    with pytest.raises(XmlError, match="not well-formed XML"):
        parse(b"<a>1</a><b>2</b>", "two.xml")  # recovery would keep <a> alone
    with pytest.raises(XmlError, match="not well-formed XML"):
        parse(b"<a><b></a>", "open.xml")
    assert parse(SETTINGS, FILE).getroot().tag == "pandora"


def test_edits_set_values_in_the_copy_and_keep_the_rest(root: Path) -> None:
    applied, edited = apply_edits(
        root,
        [
            Edit(FILE, CONE, "300.5"),
            Edit(FILE, "/pandora/Clustering/@distance", 'a<b&"c'),
            Edit(FILE, "/pandora/ShouldDisplayAlgorithmInfo", "true"),
        ],
        {FILE: identity(SETTINGS)},
    )
    written = (root / FILE).read_bytes()
    assert b"<ConeApproachMaxSeparation>300.5</ConeApproachMaxSeparation>" in written
    assert b'distance="a&lt;b&amp;&quot;c"' in written
    assert b"<ShouldDisplayAlgorithmInfo>true</ShouldDisplayAlgorithmInfo>" in written
    assert b"-- Copyright (c) 2014-2024 Key4hep-Project." in written  # the comment kept
    assert b"<TanConeAngleFine>0.18</TanConeAngleFine>" in written  # the rest too
    assert b"<Mixed>1<!-- a comment -->2</Mixed>" in written
    assert written.endswith(b"</pandora>\n")
    tree = parse(written, FILE)
    assert tree.xpath("/pandora/Clustering/@distance") == ['a<b&"c']
    assert [each.to_dict()["old_value"] for each in applied] == ["250.", "5.0", "false"]
    assert [each.to_dict()["new_value"] for each in applied] == ["300.5", 'a<b&"c', "true"]
    assert edited == {FILE: {"source": identity(SETTINGS), "prepared": identity(written)}}


def test_edits_are_located_before_any_is_made(root: Path) -> None:
    # the second expression selects by the attribute the first changes: it still lands where it
    # did in the file as it was
    applied, _ = apply_edits(
        root,
        [
            Edit(FILE, "/pandora/algorithm[1]/@type", "Other"),
            Edit(FILE, "//algorithm[@type='PhotonReconstruction']/HistogramFile", "x.xml"),
        ],
    )
    assert [each.location.location for each in applied] == [
        "/pandora/algorithm[1]",
        "/pandora/algorithm[1]/HistogramFile",
    ]


def test_nothing_is_written_if_an_edit_cannot_be_made(root: Path) -> None:
    with pytest.raises(XmlError, match="selects nothing"):
        apply_edits(root, [Edit(FILE, CONE, "1.0"), Edit(FILE, "//Nope", "2")])
    assert (root / FILE).read_bytes() == SETTINGS


def test_a_copy_that_is_not_the_identified_file_is_refused(root: Path) -> None:
    other = identity(SETTINGS + b"\n")
    with pytest.raises(XmlError, match="the copy is not the file that was identified"):
        apply_edits(root, [Edit(FILE, CONE, "1.0")], {FILE: other})
    assert (root / FILE).read_bytes() == SETTINGS


def test_a_link_and_a_file_outside_the_copy_are_never_edited(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "original.xml"
    outside.write_bytes(SETTINGS)
    (root / "linked.xml").symlink_to(outside)
    with pytest.raises(XmlError, match="no regular file"):
        apply_edits(root, [Edit("linked.xml", CONE, "1.0")])
    (root / "elsewhere").symlink_to(tmp_path)
    with pytest.raises(XmlError, match="leads out of"):
        apply_edits(root, [Edit("elsewhere/original.xml", CONE, "1.0")])
    with pytest.raises(XmlError, match="not in"):
        apply_edits(root, [Edit("missing.xml", CONE, "1.0")])
    assert outside.read_bytes() == SETTINGS


def test_the_written_file_keeps_its_mode(root: Path) -> None:
    os.chmod(root / FILE, 0o640)
    apply_edits(root, [Edit(FILE, CONE, "1.0")])
    assert (root / FILE).stat().st_mode & 0o777 == 0o640
    assert [p.name for p in (root / "PandoraSettingsCLD").iterdir()] == [Path(FILE).name]


def test_a_declaration_and_an_encoding_are_kept(root: Path) -> None:
    data = '<?xml version="1.0" encoding="ISO-8859-1"?>\n<a><b>é</b><c>1</c></a>\n'.encode(
        "latin-1"
    )
    (root / "latin.xml").write_bytes(data)
    apply_edits(root, [Edit("latin.xml", "/a/c", "ü")])
    written = (root / "latin.xml").read_bytes()
    assert written.startswith(b"<?xml version='1.0' encoding='ISO-8859-1'?>")
    assert "<b>é</b><c>ü</c>".encode("latin-1") in written


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (True, "true"),
        (False, "false"),
        (3, "3"),
        (2**60, "1152921504606846976"),
        (250.0, "250.0"),
        (0.1, "0.1"),
        (1e-05, "1e-05"),
        (1 / 3, "0.3333333333333333"),
        ("Fast mode", "Fast mode"),
    ],
)
def test_a_value_is_written_as_text_that_reads_back_exactly(value: object, text: str) -> None:
    assert xml_text(value) == text  # type: ignore[arg-type]
    if isinstance(value, float):
        assert float(text) == value


def test_a_value_xml_cannot_hold_is_refused() -> None:
    with pytest.raises(XmlError, match="not valid in XML"):
        xml_text("a\x00b")
    with pytest.raises(XmlError, match="finite"):
        xml_text(float("nan"))


@pytest.mark.parametrize(
    "file", ["/abs.xml", "../up.xml", "a/../b.xml", "./a.xml", "a//b.xml", "$DIR/a.xml", "~/a.xml"]
)
def test_a_file_is_named_plainly_inside_the_directory(file: str) -> None:
    with pytest.raises(XmlError):
        check_file(file)
    assert check_file("PandoraSettingsCLD/PandoraSettingsDefault.xml")


def test_an_expression_must_compile() -> None:
    with pytest.raises(XmlError, match="is no XPath expression"):
        check_xpath("/a[")
    assert check_xpath(CONE) == CONE


NAMESPACED = b"""<settings xmlns="urn:default" xmlns:cfg="urn:configuration">
  <cfg:threshold cfg:unit="mm">1.0</cfg:threshold>
  <cfg:threshold>2.0</cfg:threshold>
</settings>
"""


SETTINGS_NS = "*[local-name()='settings' and namespace-uri()='urn:default']"
THRESHOLD_NS = "*[local-name()='threshold' and namespace-uri()='urn:configuration']"


def test_values_of_namespaced_xml_are_located_and_set_without_prefixes(root: Path) -> None:
    (root / "ns.xml").write_bytes(NAMESPACED)
    first = "(//*[local-name()='threshold'])[1]"
    unit = "//*[local-name()='threshold']/@*[local-name()='unit']"
    cut, mm = resolve(NAMESPACED, "ns.xml", [first, unit])
    # where they are needs no prefix, and selects them in the file
    assert cut.location == f"/{SETTINGS_NS}/{THRESHOLD_NS}[1]"
    assert (mm.location, mm.attribute) == (cut.location, "{urn:configuration}unit")
    assert parse(NAMESPACED, "ns.xml").xpath(cut.location)[0].text == "1.0"
    apply_edits(root, [Edit("ns.xml", first, "7"), Edit("ns.xml", unit, "cm")])
    written = (root / "ns.xml").read_bytes()
    assert b'<cfg:threshold cfg:unit="cm">7</cfg:threshold>' in written
    assert b"<cfg:threshold>2.0</cfg:threshold>" in written


def test_an_ambiguous_expression_in_namespaced_xml_is_answered_with_ones_that_work() -> None:
    with pytest.raises(XmlError, match="selects 2 values") as caught:
        resolve(NAMESPACED, "ns.xml", ["//*[local-name()='threshold']"])
    suggested = [line.strip() for line in str(caught.value).splitlines()[1:]]
    unit = "@*[local-name()='unit' and namespace-uri()='urn:configuration']"
    assert suggested == [f"//{THRESHOLD_NS}[{unit}='mm']", f"/{SETTINGS_NS}/{THRESHOLD_NS}[2]"]
    for expression in suggested:  # each selects its value alone
        assert len(resolve(NAMESPACED, "ns.xml", [expression])) == 1


@pytest.mark.parametrize(
    ("encoding", "bom"),
    [("UTF-16BE", ""), ("UTF-16LE", ""), ("UTF-16", "﻿")],
)
def test_a_utf_16_document_is_written_back_in_utf_16(root: Path, encoding: str, bom: str) -> None:
    codec = {"UTF-16": "utf-16-le"}.get(encoding, encoding.lower())
    text = f'{bom}<?xml version="1.0" encoding="{encoding}"?>\n<a><b>1</b></a>\n'
    data = text.encode(codec)
    assert xml_declaration(data) == (True, None)
    (root / "wide.xml").write_bytes(data)
    apply_edits(root, [Edit("wide.xml", "/a/b", "2")])
    written = (root / "wide.xml").read_bytes()
    assert parse(written, "wide.xml").xpath("/a/b")[0].text == "2"
    assert len(written) % 2 == 0  # every character two bytes: no lone newline byte appended


TWO = b"""<settings xmlns:a="urn:a" xmlns:b="urn:b">
  <a:threshold a:unit="mm" b:unit="cm">1.0</a:threshold>
  <b:threshold>2.0</b:threshold>
</settings>
"""


def test_names_alike_in_two_namespaces_are_told_apart(root: Path) -> None:
    (root / "two.xml").write_bytes(TWO)
    a, b, a_unit, b_unit = resolve(
        TWO,
        "two.xml",
        [
            "/settings/*[1]",
            "/settings/*[2]",
            "/settings/*[1]/@*[namespace-uri()='urn:a']",
            "/settings/*[1]/@*[namespace-uri()='urn:b']",
        ],
    )  # four values of their own: none taken for another
    assert a.location != b.location and a_unit.attribute != b_unit.attribute
    tree = parse(TWO, "two.xml")
    assert [e.text for e in tree.xpath(a.location)] == ["1.0"]  # each location selects its own
    assert [e.text for e in tree.xpath(b.location)] == ["2.0"]
    with pytest.raises(XmlError, match="selects 2 values") as caught:
        resolve(TWO, "two.xml", ["//*[local-name()='threshold']"])
    suggested = [line.strip() for line in str(caught.value).splitlines()[1:]]
    assert [resolve(TWO, "two.xml", [each])[0].location for each in suggested] == [
        a.location,
        b.location,
    ]
    apply_edits(
        root,
        [
            Edit("two.xml", "/settings/*[1]", "7"),
            Edit("two.xml", "/settings/*[2]", "8"),
            Edit("two.xml", "/settings/*[1]/@*[namespace-uri()='urn:b']", "m"),
        ],
    )
    written = (root / "two.xml").read_bytes()
    assert b'<a:threshold a:unit="mm" b:unit="m">7</a:threshold>' in written
    assert b"<b:threshold>8</b:threshold>" in written


def test_a_file_in_an_encoding_whose_declaration_would_be_lost_is_refused() -> None:
    data = '<?xml version="1.0" encoding="UTF-32LE"?>\n<a><b>1</b></a>\n'.encode("utf-32-le")
    with pytest.raises(XmlError, match="in UTF-32LE; k4opt reads and writes XML files in UTF-8"):
        parse(data, "wide.xml")
    latin = '<?xml version="1.0" encoding="ISO-8859-1"?>\n<a>é</a>\n'.encode("latin-1")
    assert parse(latin, "latin.xml").getroot().text == "é"


def test_a_quote_in_a_name_or_value_is_written_as_xpath_reads_it() -> None:
    data = b"""<s><v k="it's &quot;so&quot;">1</v><v k="x">2</v></s>"""
    tree = parse(data, "q.xml")
    first = tree.xpath("/s/v[1]")[0]
    expression = shortest(tree, first)
    assert tree.xpath(expression) == [first]


@pytest.mark.parametrize("codec", ["utf-16-le", "utf-16-be"])
def test_a_utf_16_document_that_declares_nothing_stays_in_its_utf_16(
    root: Path, codec: str
) -> None:
    data = "\ufeff<a><b>1</b></a>\n".encode(codec)  # its byte order mark alone says UTF-16
    (root / "marked.xml").write_bytes(data)
    apply_edits(root, [Edit("marked.xml", "/a/b", "2")])
    written = (root / "marked.xml").read_bytes()
    assert written[:2] == data[:2]  # its mark, and so its byte order
    assert written.decode(codec) == "\ufeff<a><b>2</b></a>"
