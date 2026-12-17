"""Compila con las herramientas oficiales y arma la imagen de flash que se
"sube" a la placa simulada.

- ESP-IDF: `idf.py set-target` + `idf.py build`, y se leen
  build/flasher_args.json y build/project_description.json.
- Arduino-ESP32: `arduino-cli compile --fqbn esp32:esp32:<chip>`.

La imagen final es un único .bin del tamaño de la flash, con el bootloader,
la tabla de particiones y la app en sus direcciones, igual que lo que esptool
escribiría en un chip real. QEMU exige ese tamaño exacto; Wokwi lo acepta.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .targets import Target
from .toolchain import IdfEnvironment, LineSink, run_streaming

_SIZE_RE = re.compile(r"^(\d+)\s*([KM])B$", re.IGNORECASE)


class BuildError(RuntimeError):
    pass


@dataclass
class BuildResult:
    target: str
    build_dir: Path
    flash_files: dict[int, Path]          # dirección -> binario
    flash_size: int                       # bytes
    elf: Path | None = None
    merged: Path | None = None            # ya listo (Arduino lo trae hecho)
    log_tail: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "target": self.target,
            "build_dir": str(self.build_dir),
            "flash_files": {hex(k): str(v) for k, v in sorted(self.flash_files.items())},
            "flash_size": self.flash_size,
            "elf": str(self.elf) if self.elf else None,
            "merged": str(self.merged) if self.merged else None,
        }


def parse_flash_size(text: str | None, default: int = 4 * 1024 * 1024) -> int:
    if not text:
        return default
    m = _SIZE_RE.match(text.strip())
    if not m:  # "detect" u otro valor: se usa el de por defecto
        return default
    unit = 1024 if m.group(2).upper() == "K" else 1024 * 1024
    return int(m.group(1)) * unit


def read_sdkconfig_target(sdkconfig: Path) -> str | None:
    if not sdkconfig.exists():
        return None
    for line in sdkconfig.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("CONFIG_IDF_TARGET="):
            return line.split("=", 1)[1].strip().strip('"')
    return None


def load_idf_build(build_dir: Path, target: str) -> BuildResult:
    """Lee lo que ESP-IDF dejó en build/ después de compilar."""
    flasher = build_dir / "flasher_args.json"
    if not flasher.exists():
        raise BuildError(f"No encontré {flasher}. ¿Terminó bien la compilación?")
    data = json.loads(flasher.read_text(encoding="utf-8"))
    files = {int(off, 16): build_dir / path for off, path in data["flash_files"].items()}
    chip = data.get("extra_esptool_args", {}).get("chip")
    if chip and chip != target:
        raise BuildError(f"La compilación es para {chip}, no para {target}.")
    size = parse_flash_size(data.get("flash_settings", {}).get("flash_size"))
    elf = None
    desc = build_dir / "project_description.json"
    if desc.exists():
        app_elf = json.loads(desc.read_text(encoding="utf-8")).get("app_elf")
        if app_elf:
            elf = build_dir / app_elf
    return BuildResult(target, build_dir, files, size, elf)


def build_idf(env: IdfEnvironment, project: Path, target: Target,
              on_line: LineSink | None = None, build_dir: Path | None = None,
              timeout_s: float = 1800) -> BuildResult:
    project = Path(project)
    build_dir = Path(build_dir or project / "build")
    base = ["-C", str(project), "-B", str(build_dir)]
    if read_sdkconfig_target(project / "sdkconfig") != target.id:
        code, lines = run_streaming(env.command([*base, "set-target", target.id]),
                                    on_line=on_line, timeout_s=timeout_s)
        if code != 0:
            raise BuildError("Falló idf.py set-target:\n" + "\n".join(lines[-30:]))
    code, lines = run_streaming(env.command([*base, "build"]), on_line=on_line,
                                timeout_s=timeout_s)
    if code != 0:
        raise BuildError("Falló idf.py build:\n" + "\n".join(lines[-40:]))
    result = load_idf_build(build_dir, target.id)
    result.log_tail = lines[-20:]
    return result


def build_arduino(arduino_cli: str, sketch: Path, target: Target,
                  on_line: LineSink | None = None, out_dir: Path | None = None,
                  timeout_s: float = 1800) -> BuildResult:
    if not target.arduino_fqbn:
        raise BuildError(f"{target.name} no está en Arduino-ESP32 como placa; usa ESP-IDF.")
    sketch = Path(sketch)
    out_dir = Path(out_dir or sketch / "build")
    cmd = [arduino_cli, "compile", "--fqbn", target.arduino_fqbn,
           "--output-dir", str(out_dir), str(sketch)]
    code, lines = run_streaming(cmd, on_line=on_line, timeout_s=timeout_s)
    if code != 0:
        raise BuildError("Falló arduino-cli compile:\n" + "\n".join(lines[-40:]))
    merged = next(iter(sorted(out_dir.glob("*.merged.bin"))), None)
    elf = next(iter(sorted(out_dir.glob("*.elf"))), None)
    if merged is None:
        raise BuildError("arduino-cli no dejó un .merged.bin; actualiza el núcleo esp32.")
    return BuildResult(target.id, out_dir, {0: merged}, merged.stat().st_size, elf,
                       merged=merged, log_tail=lines[-20:])


def merge_flash_image(build: BuildResult, out_path: Path) -> Path:
    """Arma la imagen completa de la flash, rellenando con 0xFF como un chip borrado."""
    if build.merged is not None and build.merged.stat().st_size == build.flash_size:
        if build.merged.resolve() != Path(out_path).resolve():
            Path(out_path).write_bytes(build.merged.read_bytes())
        return Path(out_path)
    image = bytearray(b"\xff" * build.flash_size)
    for offset, path in sorted(build.flash_files.items()):
        data = Path(path).read_bytes()
        end = offset + len(data)
        if end > build.flash_size:
            raise BuildError(f"{Path(path).name} no cabe en la flash de "
                             f"{build.flash_size // 1024} KB (termina en {hex(end)}).")
        image[offset:end] = data
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bytes(image))
    return out
