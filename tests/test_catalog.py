"""Pruebas del catálogo de bibliotecas de símbolos (pestaña Componentes)."""

import json
import os

import pytest

from kicad_ai.components import catalog as catalog_module
from kicad_ai.components.catalog import SymbolCatalog, parse_symbols
from kicad_ai.modules.kicad_libs import LibIndex

@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    """Las piezas que la persona tenga en su biblioteca KiCad_AI no cuentan aquí."""
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "home"))


DEVICE = '''(kicad_symbol_lib
\t(version 20241209)
\t(generator "kicad_symbol_editor")
\t(symbol "D_TVS"
\t\t(property "Reference" "D" (at 0 0 0))
\t\t(property "Value" "D_TVS" (at 0 0 0))
\t\t(property "Footprint" "" (at 0 0 0))
\t\t(property "Datasheet" "~" (at 0 0 0))
\t\t(property "Description" "Bidirectional transient-voltage-suppression diode" (at 0 0 0))
\t\t(property "ki_keywords" "diode TVS thyrector" (at 0 0 0))
\t\t(property "ki_fp_filters" "TO-???* *_Diode_* *SingleDiode* D_*" (at 0 0 0))
\t\t(symbol "D_TVS_0_1"
\t\t\t(property "Description" "no debe leerse" (at 0 0 0))
\t\t)
\t)
\t(symbol "R"
\t\t(property "Value" "R" (at 0 0 0))
\t\t(property "Description" "Resistor" (at 0 0 0))
\t\t(property "ki_keywords" "R res resistor" (at 0 0 0))
\t\t(property "Sim.Device" "R" (at 0 0 0))
\t\t(symbol "R_0_1")
\t)
)
'''

REG_PARENT = '''(kicad_symbol_lib
\t(version 20241209)
\t(symbol "AMS1117-3.3"
\t\t(property "Value" "AMS1117-3.3" (at 0 0 0))
\t\t(property "Footprint" "Package_TO_SOT_SMD:SOT-223-3_TabPin2" (at 0 0 0))
\t\t(property "Description" "1A Low Dropout regulator, positive, 3.3V fixed output" (at 0 0 0))
\t\t(property "ki_keywords" "linear regulator ldo fixed positive" (at 0 0 0))
\t\t(symbol "AMS1117-3.3_0_1")
\t)
)
'''

REG_CHILD = '''(kicad_symbol_lib
\t(version 20241209)
\t(symbol "AZ1117-3.3"
\t\t(extends "AMS1117-3.3")
\t\t(property "Value" "AZ1117-3.3" (at 0 0 0))
\t)
)
'''

POWER = '''(kicad_symbol_lib
\t(version 20241209)
\t(symbol "GND"
\t\t(power global)
\t\t(property "Value" "GND" (at 0 0 0))
\t\t(property "Description" "Power symbol creates a global label with name GND" (at 0 0 0))
\t\t(symbol "GND_0_1")
\t)
)
'''


def _libs(tmp_path):
    stock = tmp_path / "stock"
    stock.mkdir(exist_ok=True)
    (stock / "Device.kicad_sym").write_text(DEVICE, encoding="utf-8")
    symdir = stock / "Regulator_Linear.kicad_symdir"
    symdir.mkdir(exist_ok=True)
    (symdir / "AMS1117-3.3.kicad_sym").write_text(REG_PARENT, encoding="utf-8")
    (symdir / "AZ1117-3.3.kicad_sym").write_text(REG_CHILD, encoding="utf-8")
    (stock / "power.kicad_sym").write_text(POWER, encoding="utf-8")
    return stock


def _catalog(tmp_path, stock):
    index = LibIndex(None, variables={"KICAD10_SYMBOL_DIR": str(stock)}, use_global=False)
    return SymbolCatalog(cache_dir=tmp_path / "cache", index=index).load()


def test_parse_reads_only_symbol_header():
    syms = parse_symbols(DEVICE)
    assert [s["name"] for s in syms] == ["D_TVS", "R"]
    assert syms[0]["description"].startswith("Bidirectional")
    assert syms[0]["keywords"] == "diode TVS thyrector"
    assert "footprint" not in syms[0]  # vacía: no se guarda
    assert syms[1]["sim_device"] == "R"


def test_power_symbols_are_marked():
    assert parse_symbols(POWER)[0]["power"] is True


def test_derived_symbol_inherits_from_parent(tmp_path):
    cat = _catalog(tmp_path, _libs(tmp_path))
    child = cat.get("Regulator_Linear:AZ1117-3.3")
    assert child is not None
    assert child.entry.extends == "AMS1117-3.3"
    assert child.entry.footprint == "Package_TO_SOT_SMD:SOT-223-3_TabPin2"
    assert "Low Dropout" in child.entry.description
    assert child.source == "kicad"


def test_search_in_spanish(tmp_path):
    cat = _catalog(tmp_path, _libs(tmp_path))
    assert [h.entry.lib_id for h in cat.search("diodo tvs")] == ["Device:D_TVS"]
    names = [h.entry.name for h in cat.search("regulador 3.3")]
    assert sorted(names) == ["AMS1117-3.3", "AZ1117-3.3"]
    assert cat.search("resistencia")[0].entry.lib_id == "Device:R"


def test_every_term_must_match(tmp_path):
    cat = _catalog(tmp_path, _libs(tmp_path))
    assert cat.search("diodo regulador") == []
    assert cat.search("   ") == []


def test_power_symbols_hidden_unless_asked(tmp_path):
    cat = _catalog(tmp_path, _libs(tmp_path))
    assert cat.search("gnd") == []
    assert cat.search("gnd", include_power=True)[0].entry.lib_id == "power:GND"


def test_exact_name_ranks_first(tmp_path):
    cat = _catalog(tmp_path, _libs(tmp_path))
    hits = cat.search("r")
    assert hits[0].entry.lib_id == "Device:R"


def test_to_dict_has_lib_id_and_source(tmp_path):
    cat = _catalog(tmp_path, _libs(tmp_path))
    d = cat.search("tvs")[0].to_dict()
    assert d["lib_id"] == "Device:D_TVS"
    assert d["source"] == "kicad"
    assert d["name"] == "D_TVS"


def test_cache_is_reused_and_refreshed(tmp_path):
    stock = _libs(tmp_path)
    _catalog(tmp_path, stock)
    cache = catalog_module.folder_cache(tmp_path / "cache", stock)
    data = json.loads(cache.read_text(encoding="utf-8"))
    # Si el archivo no cambia, el catálogo usa lo que ya leyó.
    key = "Device.kicad_sym"
    data["libs"][key]["symbols"].append({"name": "SOLO_EN_CACHE"})
    cache.write_text(json.dumps(data), encoding="utf-8")
    catalog_module._memory.clear()
    assert _catalog(tmp_path, stock).get("Device:SOLO_EN_CACHE") is not None
    # Si cambia, se vuelve a leer.
    path = stock / "Device.kicad_sym"
    path.write_text(DEVICE.replace('"Resistor"', '"Resistor fijo"'), encoding="utf-8")
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 10))
    cat = _catalog(tmp_path, stock)
    assert cat.get("Device:SOLO_EN_CACHE") is None
    assert cat.get("Device:R").entry.description == "Resistor fijo"


def test_each_folder_has_its_own_index(tmp_path):
    old = tmp_path / "cache" / "simbolos.json"
    old.parent.mkdir()
    old.write_text("{}", encoding="utf-8")
    first = _libs(tmp_path)
    _catalog(tmp_path, first)
    assert not old.exists()
    assert [p.name for p in old.parent.iterdir()] == [catalog_module.folder_cache(old.parent, first).name]


def test_project_library_source(tmp_path):
    stock = _libs(tmp_path)
    proj = tmp_path / "proyecto"
    proj.mkdir()
    (proj / "mias.kicad_sym").write_text(POWER.replace("GND", "MIO").replace("(power global)", ""), encoding="utf-8")
    (proj / "sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n  (lib (name "Mias")(type "KiCad")(uri "${KIPRJMOD}/mias.kicad_sym")(options "")(descr ""))\n)\n',
        encoding="utf-8")
    index = LibIndex(proj, variables={"KICAD10_SYMBOL_DIR": str(stock)}, use_global=False)
    cat = SymbolCatalog(project_dir=proj, cache_dir=tmp_path / "cache", index=index).load()
    hit = cat.get("Mias:MIO")
    assert hit is not None and hit.source == "proyecto"


def test_nested_lib_table_of_kicad_10(tmp_path):
    """La tabla global de KiCad 10 trae las bibliotecas oficiales como otra tabla."""
    from kicad_ai.modules.kicad_libs import parse_lib_table
    stock = _libs(tmp_path)
    (tmp_path / "plantilla").mkdir()
    (tmp_path / "plantilla" / "sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n'
        '  (lib (name "Device")(type "KiCad")(uri "${KICAD10_SYMBOL_DIR}/Device.kicad_sym")(options "")(descr ""))\n'
        '  (lib (name "Vieja")(type "KiCad")(uri "${KICAD10_SYMBOL_DIR}/vieja.kicad_sym")(options "")(descr "")(disabled))\n'
        ')\n', encoding="utf-8")
    table = tmp_path / "sym-lib-table"
    table.write_text(
        '(sym_lib_table (version 7)\n'
        f'  (lib (name "KiCad")(type "Table")(uri "{tmp_path.as_posix()}/plantilla/sym-lib-table")(options "")(descr ""))\n'
        '  (lib (name "Bucle")(type "Table")(uri "${KIPRJMOD}/sym-lib-table")(options "")(descr ""))\n'
        ')\n', encoding="utf-8")
    libs = parse_lib_table(table, {"KICAD10_SYMBOL_DIR": str(stock), "KIPRJMOD": str(tmp_path)})
    assert libs == {"Device": stock / "Device.kicad_sym"}
