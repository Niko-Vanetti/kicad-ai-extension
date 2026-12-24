/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_rich_text.h
 * Texto con formato colocado en un ancho: títulos, listas, tablas y código de las respuestas.
 */

#ifndef AI_RICH_TEXT_H
#define AI_RICH_TEXT_H

#include "ai_dock_markdown.h"

#include <map>
#include <memory>
#include <tuple>
#include <vector>

#include <wx/colour.h>
#include <wx/gdicmn.h>
#include <wx/graphics.h>
#include <wx/string.h>

class wxWindow;

namespace AI_DOCK
{

/// Las letras del chat. Crear una cuesta, así que se guardan mientras valgan.
class RICH_FONTS
{
public:
    struct FACE
    {
        wxGraphicsFont font;
        double         ascent = 0;
        double         height = 0;
    };

    explicit RICH_FONTS( wxWindow* aWindow ) : m_window( aWindow ) {}

    /// Olvida las guardadas si cambió la letra de KiCad o la escala de la pantalla.
    /// Devuelve true si hay que colocar el texto otra vez.
    bool Check();

    /// aSize: 0 el texto normal, 1 a 3 los títulos de mayor a menor.
    const FACE& Face( unsigned aStyle, int aSize, const wxColour& aColour );

    double Measure( const wxString& aText, unsigned aStyle, int aSize );

    /// Contexto para medir, válido mientras no se llame a Check.
    wxGraphicsContext* Gc();

    int Dip( int aValue ) const;

private:
    wxWindow*                                          m_window;
    std::unique_ptr<wxGraphicsContext>                 m_gc;
    std::map<std::tuple<unsigned, int, wxUint32>, FACE> m_faces;
    wxString                                           m_stamp;
};


class RICH_TEXT
{
public:
    /// Un punto del texto: renglón y letra.
    struct SPOT
    {
        size_t row = 0;
        size_t col = 0;
    };

    /// El Markdown de una respuesta. aPartial: todavía está llegando.
    static RICH_TEXT Markdown( RICH_FONTS& aFonts, const wxString& aText, int aWidth, bool aPartial );

    /// Texto tal cual, sin formato.
    static RICH_TEXT Plain( RICH_FONTS& aFonts, const wxString& aText, int aWidth );

    bool   Empty() const { return m_rows.empty(); }
    int    Width() const { return m_width; }
    int    Height() const { return m_height; }
    size_t Rows() const { return m_rows.size(); }

    const wxString& Text( size_t aRow ) const { return m_rows[aRow].text; }

    /// Lo que había entre este renglón y el anterior, para copiarlo como se escribió.
    const wxString& Gap( size_t aRow ) const { return m_rows[aRow].gap; }

    void Paint( RICH_FONTS& aFonts, wxGraphicsContext* aGc, const wxPoint& aOrigin,
                const wxColour& aColour ) const;

    /// Marca de selección sobre las letras [aFrom, aTo) de un renglón, con la brocha puesta.
    void PaintRange( RICH_FONTS& aFonts, wxGraphicsContext* aGc, const wxPoint& aOrigin, size_t aRow,
                     size_t aFrom, size_t aTo ) const;

    /// Letra más cercana a un punto, y enlace que hay justo debajo. Desde el origen del texto.
    SPOT        SpotAt( RICH_FONTS& aFonts, const wxPoint& aPos ) const;
    std::string LinkAt( const wxPoint& aPos ) const;

private:
    struct SEGMENT
    {
        size_t      from = 0;
        size_t      len = 0;
        double      x = 0;
        double      width = 0;
        unsigned    style = STYLE_NORMAL;
        std::string url = {};
    };

    struct ROW
    {
        wxString             text = {};
        wxString             gap = {};
        double               x = 0;
        int                  y = 0;
        int                  height = 0;
        double               ascent = 0;
        int                  size = 0;
        bool                 quiet = false;     ///< cita: en gris
        bool                 code = false;      ///< de un bloque de código
        std::vector<SEGMENT> segments = {};
    };

    /// Lo que se dibuja detrás del texto.
    struct SHAPE
    {
        enum class KIND
        {
            PANEL,      ///< fondo con borde
            HEAD,       ///< fondo del encabezado de una tabla
            LINE,
            BAR         ///< raya de una cita
        };

        KIND   kind;
        wxRect rect;
    };

    ROW    makeRow( RICH_FONTS& aFonts, const TEXT_RUNS& aRuns, double aX, int aY, int aSize,
                    bool aCode = false ) const;
    double columnX( RICH_FONTS& aFonts, const ROW& aRow, size_t aCol ) const;

    /// Coloca unos trozos en aWidth desde (aX, aY) y devuelve el alto que ocupan.
    int place( RICH_FONTS& aFonts, const TEXT_RUNS& aRuns, double aX, int aY, double aWidth, int aSize,
               const wxString& aGap, bool aQuiet = false );
    int placeTable( RICH_FONTS& aFonts, const TEXT_BLOCK& aBlock, int aY, int aWidth,
                    const wxString& aGap );

    std::vector<ROW>   m_rows;
    std::vector<SHAPE> m_shapes;
    int                m_width = 0;
    int                m_height = 0;
};

} // namespace AI_DOCK

#endif // AI_RICH_TEXT_H
