# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""KiCad and Eagle schematic parsing, and the hardware analyzer on top."""

import pytest

from ebuild.eos_ai.eagle_parser import EagleParser
from ebuild.eos_ai.eos_hw_analyzer import EosHardwareAnalyzer
from ebuild.eos_ai.kicad_parser import KiCadParser

# Pin instances the way KiCad 6+ writes them: number and uuid, no name and no
# position (those live in lib_symbols). FAR sits near the sheet origin.
KICAD = r'''(kicad_sch (version 20230121) (generator eeschema)
  (title_block (title "Demo \"A\""))
  (lib_symbols (symbol "MCU:STM32F407"))
  (symbol (lib_id "MCU:STM32F407") (at 100 50 0)
    (property "Reference" "U1") (property "Value" "STM32F407")
    (property "Footprint" "QFP") (property "Path" "a\\b")
    (pin "1" (uuid aaaa)))
  (symbol (lib_id "power:GND") (at 0 0 0) (property "Reference" "#PWR1"))
  (wire (pts (xy 1 2) (xy 3 4)))
  (global_label "FAR" (at 1 1 0))
)'''

EAGLE = '''<?xml version="1.0"?>
<eagle version="9.6.2"><drawing><schematic>
 <libraries><library name="st"><devicesets><deviceset name="STM32F407">
  <devices><device name="VG" package="LQFP100"/></devices>
 </deviceset></devicesets></library></libraries>
 <parts>
  <part name="U1" library="st" deviceset="STM32F407" device="VG" value="MAIN">
   <attribute name="MPN" value="X1"/></part>
  <part name="R1" library="r" deviceset="RES" device="" />
 </parts>
 <sheets><sheet><nets>
  <net name="SDA"><segment><pinref part="U1" gate="A" pin="PB7"/></segment></net>
  <net name="NC"><segment/></net>
 </nets></sheet></sheets>
</schematic></drawing></eagle>'''


@pytest.fixture
def write(tmp_path):
    def _write(name, text):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return str(path)
    return _write


def test_kicad_components_wires_and_title(write):
    r = KiCadParser().parse(write("k.kicad_sch", KICAD))
    assert r.errors == []
    assert r.version == "20230121"
    assert [c.reference for c in r.components] == ["U1"]  # power symbols skipped
    u1 = r.find_mcu()
    assert (u1.value, u1.footprint, u1.position) == ("STM32F407", "QFP", (100.0, 50.0))
    assert [(w.start, w.end) for w in r.wires] == [((1.0, 2.0), (3.0, 4.0))]


def test_kicad_string_escapes_are_decoded(write):
    r = KiCadParser().parse(write("k.kicad_sch", KICAD))
    assert r.title == 'Demo "A"'
    assert r.find_component("U1").properties["Path"] == "a\\b"


def test_kicad_instance_pin_without_name_or_position(write):
    r = KiCadParser().parse(write("k.kicad_sch", KICAD))
    pin = r.find_component("U1").pins[0]
    assert (pin.number, pin.name) == ("1", "")  # not "['uuid', 'aaaa']"
    # An unknown position is not the origin: the label there is unconnected.
    assert pin.net == ""
    assert r.nets[0].name == "FAR" and r.nets[0].pins == []


def test_kicad_positioned_pin_is_joined_to_its_label(write):
    r = KiCadParser().parse(write("k.kicad_sch", '''(kicad_sch
      (symbol (lib_id "x:y") (at 0 0) (property "Reference" "U2")
        (pin "7" "SDA" (at 20 20)))
      (label "I2C1_SDA" (at 20 20 0)))'''))
    assert r.get_nets_for_component("U2")[0].name == "I2C1_SDA"
    assert KiCadParser().infer_peripheral_connections(r) == {"I2C_SDA": ["U2.7"]}


@pytest.mark.parametrize("text", [
    "", "(other)", "atom", "(kicad_sch () (version 1))",
    "(kicad_sch (symbol (lib_id", '(kicad_sch (label "unterminated',
])
def test_kicad_malformed_input_never_raises(write, text):
    KiCadParser().parse(write("bad.kicad_sch", text))


def test_eagle_parts_packages_and_nets(write):
    r = EagleParser().parse(write("e.sch", EAGLE))
    assert r.errors == [] and r.version == "9.6.2"
    u1 = r.find_mcu()
    assert (u1.name, u1.package, u1.attributes) == ("U1", "LQFP100", {"MPN": "X1"})
    assert r.find_component("R1").value == "RES"  # falls back to the deviceset
    assert [n.name for n in r.nets] == ["SDA"]  # pinless nets dropped
    assert r.get_nets_for_part("U1")[0].pins[0].pin == "PB7"


@pytest.mark.parametrize("name,text,error", [
    ("e.txt", EAGLE, "Not an Eagle schematic"),
    ("e.sch", "<eagle>", "XML parse error"),
    ("e.sch", "<svg/>", "Not an Eagle file"),
    ("e.sch", "<eagle/>", "No <drawing>"),
    ("e.sch", "<eagle><drawing/></eagle>", "No <schematic>"),
])
def test_eagle_errors_are_reported(write, name, text, error):
    assert error in EagleParser().parse(write(name, text)).errors[0]


def test_analyzer_reads_kicad(write):
    profile = EosHardwareAnalyzer().interpret_file(write("k.kicad_sch", KICAD))
    assert profile.mcu_family == "STM32F4"
    assert profile.confidence == 0.85


def test_analyzer_finds_eagle_mcu_named_only_by_its_deviceset(write):
    profile = EosHardwareAnalyzer().interpret_file(write("e.sch", EAGLE))
    assert profile.mcu_family == "STM32F4"
    assert any(p.peripheral_type == "i2c" for p in profile.peripherals)


@pytest.mark.parametrize("name,text", [
    ("bad.kicad_sch", "stm32f407"), ("bad.sch", "<eagle>stm32f407"),
])
def test_analyzer_text_fallback_still_records_the_source(write, name, text):
    path = write(name, text)
    profile = EosHardwareAnalyzer().interpret_file(path)
    assert profile.mcu_family == "STM32F4"
    assert profile.source_files == [path]
