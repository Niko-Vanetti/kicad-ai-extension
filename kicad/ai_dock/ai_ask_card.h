/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_ask_card.h
 * Las preguntas de la IA, encima de la caja de texto: se contestan con un clic, una detrás de otra. También se puede
 * escribir otra cosa abajo, como siempre.
 */

#ifndef AI_ASK_CARD_H
#define AI_ASK_CARD_H

#include <functional>
#include <vector>

#include <wx/window.h>

class wxTextCtrl;

namespace AI_DOCK
{

struct ASK_QUESTION
{
    struct OPTION
    {
        wxString label;
        wxString about;
    };

    wxString            text;
    std::vector<OPTION> options;        ///< la primera es la que recomienda
};


class ASK_CARD : public wxWindow
{
public:
    explicit ASK_CARD( wxWindow* aParent );

    /// Sin preguntas no ocupa sitio. aFixed: solo vale una de las opciones (un permiso).
    void SetQuestions( std::vector<ASK_QUESTION> aQuestions, bool aFixed = false );

    /// Contestadas todas, el mensaje que se manda.
    std::function<void( const wxString& )> OnAnswer;

private:
    struct SPOT
    {
        wxRect box;
        int    option;          ///< o ANY: la que quiera la IA; OTHER: la escribe la persona
    };

    static constexpr int ANY = -2;
    static constexpr int OTHER = -3;

    /// Pinta, o solo mide si no hay dónde; devuelve el alto.
    int  draw( wxDC& aDC, bool aPaint );
    void fit();
    void onMouse( wxMouseEvent& aEvent );
    void pick( int aOption );
    void write( bool aOn );             ///< abre o cierra la caja de «Otra opción»
    void answer( const wxString& aText );

    std::vector<ASK_QUESTION> m_questions;
    std::vector<wxString>     m_answers;
    std::vector<SPOT>         m_spots;
    int                       m_hover = -1;
    bool                      m_fixed = false;
    wxTextCtrl*               m_other = nullptr;
};

} // namespace AI_DOCK

#endif // AI_ASK_CARD_H
