/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_sch_placer.cpp
 * «Colocar en el esquema» de la pestaña Componentes. Se compila dentro del
 * editor de esquemas (el parche lo añade a eeschema) y se registra al cargarse.
 *
 * Usa el símbolo tal cual está en la biblioteca de la persona y lo deja en el
 * cursor con la misma herramienta de KiCad que «Añadir símbolo»: no copia el
 * símbolo a otra biblioteca ni crea ninguna.
 */

#include <ai_components_page.h>

#include <eeschema_settings.h>
#include <lib_id.h>
#include <lib_symbol.h>
#include <sch_draw_panel.h>
#include <sch_edit_frame.h>
#include <sch_symbol.h>
#include <tool/tool_manager.h>
#include <tools/sch_actions.h>

namespace AI_DOCK
{

namespace
{

PLACER MakePlacer( EDA_BASE_FRAME* aFrame )
{
    SCH_EDIT_FRAME* frame = dynamic_cast<SCH_EDIT_FRAME*>( aFrame );

    if( !frame )
        return nullptr;

    return [frame]( const wxString& aLibId, wxString& aError ) -> bool
    {
        LIB_ID libId;

        if( libId.Parse( aLibId ) >= 0 || !libId.IsValid() )
        {
            aError = wxString::Format( wxS( "«%s» no es un nombre de pieza válido." ), aLibId );
            return false;
        }

        LIB_SYMBOL* libSymbol = frame->GetLibSymbol( libId );

        if( !libSymbol )
        {
            aError = wxString::Format(
                    wxS( "KiCad no tiene la biblioteca «%s» en tu tabla de símbolos. Añádela en "
                         "Preferencias > Gestionar bibliotecas de símbolos." ),
                    libId.GetLibNickname().wx_str() );
            return false;
        }

        TOOL_MANAGER* toolMgr = frame->GetToolManager();

        if( !toolMgr )
        {
            aError = wxS( "El editor de esquemas no está listo para colocar piezas." );
            return false;
        }

        SCH_SYMBOL* symbol = new SCH_SYMBOL( *libSymbol, libId, &frame->GetCurrentSheet(), 1, 1 );
        symbol->SetParent( frame->GetScreen() );

        if( EESCHEMA_SETTINGS* cfg = frame->eeconfig(); cfg && cfg->m_AutoplaceFields.enable )
            symbol->AutoplaceFields( nullptr, AUTOPLACE_AUTO );

        frame->Raise();
        frame->GetCanvas()->SetFocus();
        toolMgr->PostAction( SCH_ACTIONS::placeSymbol,
                             SCH_ACTIONS::PLACE_SYMBOL_PARAMS{ symbol, true,
                                                               symbol->IsMultiUnit() } );
        return true;
    };
}


const bool g_registered = RegisterPlacer( wxS( "eeschema" ), &MakePlacer );

} // namespace

} // namespace AI_DOCK
