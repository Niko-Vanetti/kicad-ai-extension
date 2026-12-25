"""La lista de proyectos y llevar un bloque de uno a otro."""
import re
from pathlib import Path

import pytest

from kicad_ai import proyectos as P
from kicad_ai.modules import sexpr


def symbol(ref, value, x, y, lib="Device:R_Small", fp=""):
    return f'''	(symbol
		(lib_id "{lib}")
		(at {x} {y} 0)
		(uuid "u-{ref}")
		(property "Reference" "{ref}"
			(at {x} {y} 0)
		)
		(property "Value" "{value}"
			(at {x} {y} 0)
		)
		(property "Footprint" "{fp}"
			(at {x} {y} 0)
		)
		(instances
			(project "viejo"
				(path "/raiz"
					(reference "{ref}")
					(unit 1)
				)
			)
		)
	)'''


def sheet(name, file):
    return f'''	(sheet
		(at 150 50)
		(size 20 20)
		(uuid "s-{name}")
		(property "Sheetname" "{name}"
			(at 150 50 0)
		)
		(property "Sheetfile" "{file}"
			(at 150 70 0)
		)
	)'''


def frame(title, x0, y0, x1, y1):
    return f'''	(rectangle
		(start {x0} {y0})
		(end {x1} {y1})
		(uuid "r-{title}")
	)
	(text "{title}"
		(at {x0 + 1.5} {y0 + 1.5} 0)
		(uuid "t-{title}")
	)'''


def label(name, x, y, kind="label"):
    return f'	({kind} "{name}"\n\t\t(at {x} {y} 0)\n\t\t(uuid "l-{name}-{x}")\n\t)'


def wire(x0, y0, x1, y1):
    return f'	(wire\n\t\t(pts\n\t\t\t(xy {x0} {y0}) (xy {x1} {y1})\n\t\t)\n\t\t(uuid "w-{x0}-{y0}")\n\t)'


LIB = '''	(lib_symbols
		(symbol "Device:R_Small"
			(pin_names)
		)
		(symbol "Propia:Chip"
			(pin_names)
		)
	)'''


def sch(*items):
    return "\n".join(['(kicad_sch', '	(version 20260306)', '	(generator "eeschema")', '	(uuid "raiz")', '	(paper "A4")',
                      LIB, *items, '	(embedded_fonts no)', ')', ''])


def project(home: Path, name: str, files: dict) -> str:
    folder = home / name
    folder.mkdir(parents=True)
    (folder / f"{name}.kicad_pro").write_text(f'{{"meta": {{"filename": "{name}.kicad_pro"}}}}', encoding="utf-8")
    for file, text in files.items():
        (folder / file).parent.mkdir(exist_ok=True)
        (folder / file).write_text(text, encoding="utf-8")
    return str(folder / f"{name}.kicad_pro")


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "casa"))
    root = tmp_path / "proyectos"
    old = project(root, "viejo", {
        "viejo.kicad_sch": sch(frame("Buck a 5 V", 20, 20, 80, 60), symbol("U1", "LMR33630", 40, 40, "Propia:Chip", "Mia:SO8"),
                               symbol("R1", "10k", 60, 40), wire(40, 40, 60, 40), label("SW", 50, 40), label("EN", 30, 40),
                               symbol("R9", "1k", 100, 40), label("EN", 100, 40), sheet("Sensores", "sensores.kicad_sch")),
        "sensores.kicad_sch": sch(symbol("R1", "47k", 30, 30), label("SDA", 30, 30, "hierarchical_label")),
        "sym-lib-table": '(sym_lib_table\n  (version 7)\n  (lib (name "Propia")(type "KiCad")(uri "${KIPRJMOD}/Propia.kicad_sym")(options "")(descr ""))\n)\n',
        "fp-lib-table": '(fp_lib_table\n  (version 7)\n  (lib (name "Mia")(type "KiCad")(uri "${KIPRJMOD}/Mia.pretty")(options "")(descr ""))\n)\n',
        "Propia.kicad_sym": "(kicad_symbol_lib)", "Mia.pretty/SO8.kicad_mod": '(footprint "SO8")', "Mia.pretty/otra.kicad_mod": "(footprint)",
    })
    new = project(root, "nuevo", {"nuevo.kicad_sch": sch(symbol("R1", "1M", 30, 30), label("SW", 30, 30), label("EN", 30, 50))})
    P.listing(str(root))
    return old, new


def read(got):
    return sexpr.parse(Path(got["file"]).read_text(encoding="utf-8"))


def test_every_project_is_listed(two):
    assert {p["name"] for p in P.listing()["projects"]} == {"viejo", "nuevo"}


def test_groups_do_not_move_files(two):
    P.organize("group", "Potencia", [two[0]])
    assert {p["name"]: p["group"] for p in P.listing()["projects"]} == {"viejo": "Potencia", "nuevo": ""}
    P.organize("rename_group", "Potencia", new="Fuentes")
    assert P.listing()["groups"] == ["Fuentes"] and Path(two[0]).is_file()
    P.organize("drop_group", "Fuentes")
    assert not any(p["group"] for p in P.listing()["projects"])


def test_frames_and_sheets_are_blocks(two):
    assert [(b["title"], b["parts"]) for b in P.blocks(two[0])] == [("Buck a 5 V", 2), ("Sensores", 1)]


def test_a_block_is_found_by_its_parts(two):
    assert P.search("lmr33630")[0]["title"] == "Buck a 5 V"


def test_the_block_travels_without_clashing(two):
    got = P.take_out(two[0], "viejo.kicad_sch|Buck a 5 V", two[1])
    tree = read(got)
    refs = [sexpr.prop(s, "Reference") for s in sexpr.children(tree, "symbol")]
    assert refs == ["U1", "R2"] and got["parts"] == 2       # allí ya hay un R1
    # SW es interno y allí ya existe: uniría dos circuitos. EN sale del bloque: es su conexión.
    assert [str(n[1]) for n in sexpr.children(tree, "label")] == ["SW_2", "EN"] and got["renamed"] == {"SW": "SW_2"}
    text = Path(got["file"]).read_text(encoding="utf-8")
    assert "viejo" not in text and '"u-U1"' not in text and "R9" not in text


def test_its_libraries_travel_too(two):
    got = P.take_out(two[0], "viejo.kicad_sch|Buck a 5 V", two[1])
    home = Path(two[1]).parent
    assert got["libraries"] == ["Propia", "Mia"]
    assert dict(P._rows(home / "sym-lib-table"))["Propia"] == "${KIPRJMOD}/Propia.kicad_sym"
    assert (home / "Propia.kicad_sym").is_file() and (home / "Mia.pretty/SO8.kicad_mod").is_file()
    assert not (home / "Mia.pretty/otra.kicad_mod").exists()
    assert P.take_out(two[0], "viejo.kicad_sch|Buck a 5 V", two[1])["libraries"] == []


def test_a_whole_sheet_takes_its_subsheets(two):
    folder = Path(two[0]).parent
    (folder / "sensores.kicad_sch").write_text(sch(symbol("R1", "47k", 30, 30), sheet("Dentro", "dentro.kicad_sch")), encoding="utf-8")
    (folder / "dentro.kicad_sch").write_text(sch(symbol("R1", "22k", 30, 30)), encoding="utf-8")
    (Path(two[1]).parent / "dentro.kicad_sch").write_text("ajeno", encoding="utf-8")
    got = P.take_out(two[0], "sensores.kicad_sch", two[1])
    assert got["sheets"] == ["dentro_2.kicad_sch"]
    assert (Path(two[1]).parent / "dentro.kicad_sch").read_text(encoding="utf-8") == "ajeno"
    assert '"dentro_2.kicad_sch"' in Path(got["file"]).read_text(encoding="utf-8")


def test_ports_of_a_sheet_become_names(two):
    assert [str(n[1]) for n in sexpr.children(read(P.take_out(two[0], "sensores.kicad_sch", two[1])), "label")] == ["SDA"]


def test_rename_and_duplicate(two):
    P.organize("group", "Potencia", [two[0]])
    copy = P.duplicate(two[0], "copia")
    text = Path(copy).with_suffix(".kicad_sch").read_text(encoding="utf-8")
    assert '(project "copia"' in text and Path(two[0]).is_file()
    moved = P.rename(two[0], "Fuente 5 V")
    assert Path(moved).parent.name == "Fuente 5 V" and not Path(two[0]).exists()
    assert '(project "Fuente 5 V"' in Path(moved).with_suffix(".kicad_sch").read_text(encoding="utf-8")
    assert {p["name"]: p["group"] for p in P.listing()["projects"]} == {"Fuente 5 V": "Potencia", "copia": "Potencia", "nuevo": ""}


def test_rename_never_steps_on_another(two):
    with pytest.raises(P.ProjectError, match="Ya existe"):
        P.rename(two[0], "nuevo")
    assert Path(two[0]).is_file()


def test_an_open_project_is_not_renamed(two):
    (Path(two[0]).parent / "~viejo.kicad_pro.lck").write_text("{}")
    with pytest.raises(P.ProjectError, match="abierto"):
        P.rename(two[0], "otro")


def test_removal_only_says_what_would_go(two):
    (Path(two[0]).parent / "programa.ino").write_text("x")
    plan = P.removal([two[0]])[0]
    assert plan["whole"] and plan["items"] == [str(Path(two[0]).parent)] and plan["other"] == 1 and Path(two[0]).is_file()


def test_a_shared_folder_only_loses_that_project(two):
    folder = Path(two[0]).parent
    (folder / "vecino.kicad_pro").write_text("{}")
    (folder / "vecino.kicad_sch").write_text(sch(sheet("Sensores", "sensores.kicad_sch")), encoding="utf-8")
    plan = P.removal([two[0]])[0]
    assert not plan["whole"] and {Path(p).name for p in plan["items"]} == {"viejo.kicad_pro", "viejo.kicad_sch"}


def test_a_repository_is_never_removed_whole(two):
    (Path(two[0]).parent / ".git").mkdir()
    assert not P.removal([two[0]])[0]["whole"]


def test_a_wire_to_the_next_block_is_cut_at_the_frame(two):
    old, new = two
    box = (100, 100, 160, 140)
    long = sexpr.parse(wire(20.32, 111.76, 111.76, 111.76))
    beyond = [sexpr.parse(wire(20.32, 90.17, 20.32, 111.76)), sexpr.parse(label("VM", 20.32, 90.17, "hierarchical_label"))]
    name = P._cut(long, box, beyond)
    assert P._points(long) == [(99.06, 111.76), (111.76, 111.76)]
    assert (name[0], name[1], P._points(name)) == ("label", "VM", [(99.06, 111.76)])
    inside = sexpr.parse(wire(110, 110, 120, 110))
    assert P._cut(inside, box, beyond) is None and P._points(inside) == [(110, 110), (120, 110)]
    loose = sexpr.parse(wire(20.32, 111.76, 111.76, 111.76))
    assert P._cut(loose, box, [])[1] == "ENTRADA"
