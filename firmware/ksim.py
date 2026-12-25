"""Simulador propio de la familia ESP32 en la PC ("ksim").

No hay un emulador libre con GPIO para todas las variantes, así que este
módulo cubre las que faltan a nivel de API: compila el código fuente de la
aplicación (ESP-IDF o Arduino) para la PC contra los modelos de
`firmware/simhost/` y lo corre en tiempo virtual. Las reglas de cada variante
(qué GPIO existen, cuáles son solo de entrada, cuáles son de la flash) salen
de `targets.json`, así que una variante nueva solo necesita su entrada ahí.

Aquí viven las dos piezas que no son C:
- `target_headers(target)`: genera `sdkconfig.h` y `ksim_target.h`.
- `parse_events(text, probes)`: convierte las líneas "@KSIM ..." en un PinTrace.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .pin_bridge import PinEdge, PinProbe, PinPwm, PinTrace
from .targets import Target

SIMHOST_DIR = Path(__file__).with_name("simhost")
INCLUDE_DIR = SIMHOST_DIR / "include"
SOURCES_C = sorted((SIMHOST_DIR / "src").glob("*.c"))
SOURCES_CXX = sorted((SIMHOST_DIR / "src").glob("*.cpp"))


def _mask(pins: list[int] | None) -> int:
    value = 0
    for pin in pins or ():
        value |= 1 << pin
    return value


def target_headers(target: Target, led_builtin: int | None = None) -> dict[str, str]:
    """Contenido de los encabezados que dependen de la variante."""
    macro = target.id.upper()
    sdkconfig = "\n".join([
        "/* Generado por firmware/ksim.py: no editar. */",
        "#pragma once",
        f'#define CONFIG_IDF_TARGET "{target.id}"',
        f"#define CONFIG_IDF_TARGET_{macro} 1",
        f"#define CONFIG_IDF_TARGET_ARCH_{'XTENSA' if target.arch == 'xtensa' else 'RISCV'} 1",
        "#define CONFIG_FREERTOS_HZ 100",
        "#define CONFIG_LOG_DEFAULT_LEVEL 3",
        f"#define SOC_GPIO_PIN_COUNT {target.gpio_count}",
        "#define KSIM 1",
        "#define ESP_PLATFORM 1",
        *(["#define SOC_DAC_SUPPORTED 1"] if target.dac_pins else []),
        *(["#define SOC_ADC_SUPPORTED 1",
           f"#define SOC_ADC_RTC_MAX_BITWIDTH {target.adc['bits']}",
           "#define ADC_CALI_SCHEME_LINE_FITTING_SUPPORTED 1" if target.adc["cali"] == "line"
           else "#define ADC_CALI_SCHEME_CURVE_FITTING_SUPPORTED 1"] if target.adc else []),
        "",
    ])
    lines = [
        "/* Generado por firmware/ksim.py: no editar. */",
        "#pragma once",
        f'#define KSIM_TARGET_NAME "{target.name}"',
        f"#define KSIM_VALID_MASK 0x{target.valid_mask:x}ULL",
        f"#define KSIM_OUTPUT_MASK 0x{target.output_mask:x}ULL",
        f"#define KSIM_FLASH_MASK 0x{_mask(target.flash_pins):x}ULL",
        f"#define KSIM_DAC_COUNT {len(target.dac_pins)}",
        "#define KSIM_DAC_GPIOS {" + ", ".join(str(g) for g in target.dac_pins or [-1]) + "}",
        f"#define KSIM_ADC_BITS {(target.adc or {}).get('bits', 12)}",
        f"#define KSIM_ADC1_COUNT {len((target.adc or {}).get('adc1') or [])}",
        "#define KSIM_ADC1_GPIOS {" + ", ".join(str(g) for g in (target.adc or {}).get('adc1') or [-1]) + "}",
        f"#define KSIM_ADC2_COUNT {len((target.adc or {}).get('adc2') or [])}",
        "#define KSIM_ADC2_GPIOS {" + ", ".join(str(g) for g in (target.adc or {}).get('adc2') or [-1]) + "}",
    ]
    if led_builtin is not None:
        lines.append(f"#define KSIM_LED_BUILTIN {int(led_builtin)}")
    lines.append("")
    return {"sdkconfig.h": sdkconfig, "ksim_target.h": "\n".join(lines)}


@dataclass
class KsimReport:
    trace: PinTrace
    warnings: list[str]
    finished: bool        # llegó al "end" (por tiempo o porque terminó app_main)


def _t_ns(token: str) -> int:
    whole, _, frac = token.partition(".")
    return int(whole) * 1000 + int((frac + "000")[:3])


def parse_events(text: str, probes: list[PinProbe] | None = None) -> KsimReport:
    """Lee las líneas "@KSIM <tipo> <t_us> ..." del archivo de eventos."""
    trace = PinTrace(probes=list(probes or []), source="ksim")
    warnings: list[str] = []
    finished = False
    last: dict[int, int | None] = {}
    for raw in text.splitlines():
        if not raw.startswith("@KSIM "):
            continue
        parts = raw.split(" ", 3)
        if len(parts) < 3:
            continue
        kind, t_ns = parts[1], _t_ns(parts[2])
        rest = parts[3] if len(parts) > 3 else ""
        trace.end_ns = max(trace.end_ns, t_ns)
        args = rest.split()
        if kind == "pin" and len(args) == 2:
            gpio, level = int(args[0]), int(args[1])
            if last.get(gpio, "x") != level:
                trace.edges.append(PinEdge(t_ns, gpio, level))
                last[gpio] = level
        elif kind == "dir" and len(args) == 2:
            gpio = int(args[0])
            if args[1] in ("in", "off") and last.get(gpio) is not None:
                # La salida se suelta: el pin queda en alta impedancia para el circuito.
                trace.edges.append(PinEdge(t_ns, gpio, None))
                last[gpio] = None
        elif kind == "pwm" and len(args) >= 3:     # también "hpoint fase" al final
            trace.pwm.append(PinPwm(t_ns, int(args[0]), float(args[1]), float(args[2])))
        elif kind == "warn":
            warnings.append(rest)
        elif kind == "end":
            finished = True
    return KsimReport(trace, warnings, finished)


def write_stimulus(path: Path, inputs: list[tuple[float, str, int, int]]) -> None:
    """inputs: (t_us, "D" o "A", gpio, nivel o valor crudo de 12 bits)."""
    path.write_text("".join(f"{t:.3f} {k} {g} {v}\n" for t, k, g, v in inputs),
                    encoding="utf-8")
