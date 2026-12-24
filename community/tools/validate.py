"""Revisión automática de un PR a la base comunitaria.

Comprueba cada archivo de parts/:
  1. que el registro cumpla schema/component.schema.json y las reglas que el
     esquema no expresa (cada valor con su página, sin comandos SPICE);
  2. que el archivo esté en parts/<id>.json;
  3. que lleve la licencia de datos de esta base;
  4. con --simular, que el modelo vuelva a cuadrar con el datasheet en ngspice.

Necesita el paquete kicad_ai de la extensión instalado (pip install de su repo).

    python tools/validate.py [--simular] [archivos...]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    import jsonschema
except ImportError:  # en CI se instala; en local es opcional
    jsonschema = None

from kicad_ai.components import find_runner
from kicad_ai.components.builder import validate_record
from kicad_ai.components.chip import unproven
from kicad_ai.components.community import privacy_problems
from kicad_ai.components.coverage import gaps
from kicad_ai.components.record import ComponentRecord, part_id, validate_record_dict

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schema" / "component.schema.json").read_text(encoding="utf-8"))
DATA_LICENSE = (ROOT / "LICENSE-DATA-ID").read_text().strip() if (ROOT / "LICENSE-DATA-ID").exists() else ""


def incomplete(d: dict) -> list[str]:
    """Sin el PDF delante: que haya cobertura y que ningún pin ni valor esté de adorno."""
    model, pin_map = d["model"], d["kicad"]["pin_map"]
    nc = {pin_map[n] for p in (d.get("cad") or {}).get("pins", []) if p["type"] == "no_connect"
          for n in str(p["num"]).split(",") if n in pin_map}
    out = [] if model.get("coverage") else ["falta coverage: qué hace el datasheet y qué prueba lo comprueba"]
    return out + gaps(None, model, d["values"], pin_map, nc)


def check_file(path: Path, simulate: bool, runner) -> list[str]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"no es JSON válido: {exc}"]
    errors = validate_record_dict(d)
    if jsonschema is not None:
        errors += [f"esquema: {e.message}" for e in jsonschema.Draft202012Validator(SCHEMA).iter_errors(d)]
    if errors:
        return errors
    errors += privacy_problems(ComponentRecord.from_dict(d))
    if d.get("origin", "fabricante") != "fabricante":
        errors.append("solo se aceptan piezas de fabricante; las propias no se comparten")
    rec_id = part_id(d["family"], d["manufacturer"], d["mpn"])
    expected = ROOT / "parts" / f"{rec_id}.json"
    if path.resolve() != expected.resolve():
        errors.append(f"el archivo debe estar en parts/{rec_id}.json")
    if DATA_LICENSE and d.get("license") != DATA_LICENSE:
        errors.append(f"license debe ser {DATA_LICENSE}")
    if d["family"] == "chip":
        errors += [f"cobertura: {e}" for e in incomplete(d)]
    if simulate:
        if runner is None:
            errors.append("ngspice no está instalado: no se pudo simular")
        else:
            result = validate_record(d, runner)
            for row in result.get("checks", []):
                if not row["passed"]:
                    errors.append(f"{row['name']}: simulado {row.get('simulated') or row.get('error')} frente a "
                                  f"{row['target']} del datasheet (tolerancia {row['tolerance_pct']} %)")
            if d["family"] == "chip" and not errors:
                errors += [f"cobertura: {e}" for e in unproven(d["model"], d["values"])]
    return errors


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")    # la consola de Windows no sabe escribir ✓ ni ✗
    ap = argparse.ArgumentParser()
    ap.add_argument("--simular", action="store_true")
    ap.add_argument("files", nargs="*")
    args = ap.parse_args(argv)
    files = [Path(f) for f in args.files] or sorted((ROOT / "parts").rglob("*.json"))
    runner = find_runner() if args.simular else None
    bad = 0
    for f in files:
        errs = check_file(f, args.simular, runner)
        if errs:
            bad += 1
            print(f"✗ {f}")
            for e in errs:
                print(f"    {e}")
        else:
            print(f"✓ {f}")
    print(f"{len(files) - bad} de {len(files)} registros correctos")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
