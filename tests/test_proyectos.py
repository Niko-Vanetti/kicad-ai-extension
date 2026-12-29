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


def test_the_list_only_has_the_folders_you_chose(two, tmp_path):
    """Solo sale lo de las carpetas de la lista; al abrir un proyecto de fuera se añade la suya, y se puede quitar."""
    root = str(tmp_path / "proyectos")
    dron = project(tmp_path / "otra", "Dron", {"Dron.kicad_sch": sch()})
    names = lambda: {p["name"] for p in P.listing()["projects"]}  # noqa: E731
    assert P.listing()["places"] == [root] and "Dron" not in names()
    P.organize("opened", [dron, two[0]])
    assert P.listing()["places"] == [root, str(Path(dron).parent)] and "Dron" in names()
    P.organize("enter", [root])
    P.organize("drop_folder", [str(Path(dron).parent), root])
    assert P.listing(root) == {"places": [], "root": root, "last": root, "projects": []}
    assert {p["name"] for p in P.listing(root, [dron])["projects"]} == {"Dron"}     # el abierto se conoce aunque no salga
    P.organize("add_folder", [root])
    assert P.listing()["places"] == [root] and names() == {"viejo", "nuevo"}


def test_a_loose_project_does_not_bring_all_your_documents(two, tmp_path):
    folder = tmp_path / "Documents"
    folder.mkdir()
    (folder / "suelto.kicad_pro").write_text("{}", encoding="utf-8")
    project(folder, "otro", {"otro.kicad_sch": sch()})
    P.organize("opened", [str(folder / "suelto.kicad_pro")])
    assert P.listing()["places"][1:] == [str(folder / "suelto.kicad_pro")]
    assert {p["name"] for p in P.listing()["projects"]} == {"viejo", "nuevo", "suelto"}


def test_two_boards_are_one_project(two):
    """El carro y su control: un solo proyecto en la lista, cada placa con sus esquemas y sin mover archivos."""
    P.join(two[0], [two[1]])
    only, = P.listing()["projects"]
    assert only["path"] == two[0] and only["boards"] == list(two) and Path(two[1]).is_file()
    P.rename(two[1], "Carro RC")
    got = P.files(two[1])
    assert got["name"] == "Carro RC" and [(b["name"], [s["name"] for s in b["sheets"]]) for b in got["parts"]] == [
        ("viejo", ["viejo", "Sensores"]), ("nuevo", ["nuevo"])]
    P.part(two[0])          # si se saca la principal, manda la siguiente
    assert {p["name"] for p in P.listing()["projects"]} == {"viejo", "nuevo"}


def test_folders_have_the_name_you_want(two):
    """Las carpetas de un proyecto («Dron», «Control»…) se llaman como quiera la persona y sus archivos no se tocan."""
    names = lambda path: [b["name"] for b in P.files(path)["parts"]]  # noqa: E731
    assert P.rename(two[0], "Dron: principal", whole=False) == two[0] and names(two[0]) == ["Dron: principal"]
    P.join(two[0], [two[1]])
    P.rename(two[1], "Control", whole=False)
    only, = P.listing()["projects"]
    assert only["names"] == ["Dron: principal", "Control"]
    assert only["path"] == two[0] and only["name"] == "viejo" and only["boards"] == list(two)
    assert names(two[1]) == ["Dron: principal", "Control"]
    with pytest.raises(P.ProjectError):
        P.rename(two[0], "control", whole=False)
    assert names(P.duplicate(two[0], "copia")) == ["Dron: principal", "Control"]
    P.part(two[1])
    moved = P.rename(two[0], "Dron")            # el proyecto entero cambia de archivos y la carpeta conserva su nombre
    assert names(moved) == ["Dron: principal"] and names(two[1]) == ["nuevo"]
    assert [f.name for f in Path(moved).parent.glob("*.placas.json")] == ["Dron.placas.json"]


def test_a_project_goes_and_is_copied_with_its_boards(two):
    inside = project(Path(two[0]).parent, "Control", {"Control.kicad_sch": sch()})
    P.join(two[0], [inside, two[1]])
    plan, = P.removal([two[0]])
    assert plan["whole"] and plan["items"] == [str(Path(two[0]).parent), str(Path(two[1]).parent)]
    assert P.removal([inside], whole=False)[0]["items"] == [str(Path(inside).parent)]
    copy = P.duplicate(two[0], "copia")
    assert P.title(copy) == "copia" and [p.stem for p in P.boards(copy)] == ["viejo", "Control", "nuevo"]
    assert all(Path(copy).parent in p.parents for p in P.boards(copy))
    Path(inside).unlink()
    P.forget([inside])
    assert [p.stem for p in P.boards(two[0])] == ["viejo", "nuevo"]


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
    copy = P.duplicate(two[0], "copia")
    text = Path(copy).with_suffix(".kicad_sch").read_text(encoding="utf-8")
    assert '(project "copia"' in text and Path(two[0]).is_file()
    moved = P.rename(two[0], "Fuente 5 V")
    assert Path(moved).parent.name == "Fuente 5 V" and not Path(two[0]).exists()
    assert '(project "Fuente 5 V"' in Path(moved).with_suffix(".kicad_sch").read_text(encoding="utf-8")
    assert {p["name"] for p in P.listing()["projects"]} == {"Fuente 5 V", "copia", "nuevo"}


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


def test_what_opens_from_a_project(tmp_path):
    """Al elegir un proyecto se ven sus hojas en orden, las sueltas y sus placas, sin las del vecino."""
    home = tmp_path
    path = project(home, "Carro", {"Carro.kicad_sch": sch(sheet("Motores", "Motores.kicad_sch"), sheet("Radio", "Radio.kicad_sch")),
                                   "Motores.kicad_sch": sch(sheet("Puente H", "Puente.kicad_sch")),
                                   "Puente.kicad_sch": sch(), "Radio.kicad_sch": sch(), "Pruebas.kicad_sch": sch()})
    for name in ("Carro", "Mando", "Adaptador"):
        (home / "Carro" / f"{name}.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")
    (home / "Carro" / "Mando.kicad_pro").write_text("{}", encoding="utf-8")
    (home / "Carro" / "Mando.kicad_sch").write_text(sch(), encoding="utf-8")
    got, = P.files(path)["parts"]
    assert [(s["name"], s["depth"], s["loose"]) for s in got["sheets"]] == [
        ("Carro", 0, False), ("Motores", 1, False), ("Puente H", 2, False), ("Radio", 1, False), ("Pruebas", 0, True)]
    assert [b["name"] for b in got["boards"]] == ["Carro", "Adaptador"]
