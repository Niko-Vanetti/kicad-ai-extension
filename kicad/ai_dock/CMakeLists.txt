# KiCad AI - paneles nativos de IA para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Biblioteca estática con los paneles de KiCad AI. Los parches de
# kicad/patches/ la enlazan con los editores de placas y de esquemas.

add_library( ai_dock STATIC
    ai_dock.cpp
    ai_dock_theme.cpp
    ai_dock_widgets.cpp
    ai_chat_panel.cpp
    ai_tools_panel.cpp
    )

set_target_properties( ai_dock PROPERTIES POSITION_INDEPENDENT_CODE ON )

target_include_directories( ai_dock PUBLIC ${CMAKE_CURRENT_SOURCE_DIR} )

target_link_libraries( ai_dock
    PUBLIC
        common
        ${wxWidgets_LIBRARIES}
    )

# Pruebas de la lógica sin interfaz (colores, contraste, ajuste de texto,
# estado de los paneles). No necesitan wxWidgets.
add_executable( ai_dock_logic_tests tests/test_ai_dock_logic.cpp )
target_include_directories( ai_dock_logic_tests PRIVATE ${CMAKE_CURRENT_SOURCE_DIR} )
add_test( NAME ai_dock_logic COMMAND ai_dock_logic_tests )
