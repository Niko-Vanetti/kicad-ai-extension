"""Proyecto ESP-IDF mínimo para empezar: parpadea un GPIO y escribe por la consola.

El mismo código sirve para toda la familia; la variante se elige al compilar
con `idf.py set-target`.
"""

from __future__ import annotations

import re
from pathlib import Path

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,40}$")

ROOT_CMAKE = """cmake_minimum_required(VERSION 3.22)
include($ENV{{IDF_PATH}}/tools/cmake/project.cmake)
project({name})
"""

MAIN_CMAKE = """idf_component_register(SRCS "main.c" INCLUDE_DIRS ".")
"""

MAIN_C = """#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/gpio.h"

#define BLINK_GPIO {gpio}

void app_main(void)
{{
    gpio_reset_pin(BLINK_GPIO);
    gpio_set_direction(BLINK_GPIO, GPIO_MODE_OUTPUT);
    int level = 0;
    while (1) {{
        level = !level;
        gpio_set_level(BLINK_GPIO, level);
        printf("GPIO%d=%d\\n", BLINK_GPIO, level);
        vTaskDelay(pdMS_TO_TICKS({period_ms}));
    }}
}}
"""


def create_idf_project(path: Path, name: str = "firmware", blink_gpio: int = 2,
                       period_ms: int = 500) -> list[Path]:
    """Crea el proyecto sin pisar archivos que ya existan. Devuelve los creados."""
    if not _NAME_RE.match(name):
        raise ValueError("El nombre del proyecto solo admite letras, números y _.")
    if not 0 <= blink_gpio <= 63:
        raise ValueError("GPIO fuera de rango.")
    path = Path(path)
    files = {
        path / "CMakeLists.txt": ROOT_CMAKE.format(name=name),
        path / "main" / "CMakeLists.txt": MAIN_CMAKE,
        path / "main" / "main.c": MAIN_C.format(gpio=blink_gpio, period_ms=int(period_ms)),
    }
    created = []
    for file, text in files.items():
        if file.exists():
            continue
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        created.append(file)
    return created
