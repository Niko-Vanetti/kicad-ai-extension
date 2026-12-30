# KiCad AI - paneles nativos de IA para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Biblioteca estática con los paneles de KiCad AI. Los parches de
# kicad/patches/ la enlazan con los editores de placas y de esquemas.

add_library( ai_dock STATIC
    ai_dock.cpp
    ai_columns.cpp
    ai_opening.cpp
    ai_tabs.cpp
    ai_dock_theme.cpp
    ai_dock_widgets.cpp
    ai_activity.cpp
    ai_chat_panel.cpp
    ai_model_picker.cpp
    ai_rich_text.cpp
    ai_tools_panel.cpp
    ai_part_card.cpp
    ai_share_card.cpp
    ai_fab_page.cpp
    ai_firmware_page.cpp
    ai_modules_page.cpp
    ai_engine.cpp
    ai_problem_list.cpp
    ai_update_note.cpp
    ai_work_guard.cpp
    ai_float_card.cpp
    ai_research_board.cpp
    ai_work_view.cpp
    ai_result_view.cpp
    ai_glide.cpp
    ai_sound.cpp
    ai_ask_card.cpp
    ai_choice_menu.cpp
    ai_welcome.cpp
    ai_libraries_window.cpp
    ai_settings_menu.cpp
    ai_history_list.cpp
    ai_canvas_link.cpp
    )

set_target_properties( ai_dock PROPERTIES POSITION_INDEPENDENT_CODE ON )

target_include_directories( ai_dock PUBLIC ${CMAKE_CURRENT_SOURCE_DIR} )

target_link_libraries( ai_dock
    PUBLIC
        common
        kiplatform
        nlohmann_json
        nanosvg
        ${CAIRO_LIBRARIES}
        ${wxWidgets_LIBRARIES}
    )

if( WIN32 )
    target_link_libraries( ai_dock PRIVATE gdiplus dwmapi )
endif()

# Las cabeceras de Windows borran las palabras «near» y «far». Aquí también, para que una variable
# con ese nombre falle en la compilación rápida de Linux y no una hora después en la de Windows.
if( NOT WIN32 )
    target_compile_definitions( ai_dock PRIVATE near= far= )
endif()

# El motor de IA en Python (preparar.sh lo copia a motor/) se instala como el
# plugin de la API org.niko.kicad-ai, en la carpeta de plugins de KiCad: KiCad
# crea su entorno de Python con requirements.txt y el panel lo arranca.
if( EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/motor/kicad_ai/panel_bridge.py )
    install( DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}/motor/
             DESTINATION ${KICAD_PLUGINS}/org.niko.kicad-ai
             COMPONENT resources
             PATTERN "__pycache__" EXCLUDE
             PATTERN "*.pyc" EXCLUDE )
else()
    message( WARNING "KiCad AI: falta ai_dock/motor; usa kicad/preparar.sh para copiar el motor de IA." )
endif()

# Pruebas de la lógica sin interfaz (colores, contraste, ajuste de texto,
# estado de los paneles). No necesitan wxWidgets.
add_executable( ai_dock_logic_tests tests/test_ai_dock_logic.cpp )
target_include_directories( ai_dock_logic_tests PRIVATE ${CMAKE_CURRENT_SOURCE_DIR} )
add_test( NAME ai_dock_logic COMMAND ai_dock_logic_tests )
