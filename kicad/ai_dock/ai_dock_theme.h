/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_dock_theme.h
 * Colores, letras y dibujo común de los paneles de KiCad AI.
 */

#ifndef AI_DOCK_THEME_H
#define AI_DOCK_THEME_H

#include "ai_dock_logic.h"

#include <wx/colour.h>
#include <wx/font.h>
#include <wx/graphics.h>
#include <wx/string.h>

class wxWindow;

namespace AI_DOCK
{

/// Texto de la interfaz. Los paneles están en español por ahora.
inline wxString T( const char* aUtf8 )
{
    return wxString::FromUTF8( aUtf8 );
}


inline wxColour ToWx( const COLOR_RGB& aColor )
{
    return wxColour( aColor.r, aColor.g, aColor.b );
}


inline COLOR_RGB FromWx( const wxColour& aColor )
{
    return COLOR_RGB{ aColor.Red(), aColor.Green(), aColor.Blue() };
}


/**
 * Tema de los paneles. Se calcula a partir del fondo de la ventana de KiCad
 * cada vez que el sistema cambia entre claro y oscuro.
 */
class THEME
{
public:
    /// Tema actual (se crea la primera vez que se pide).
    static const THEME& Get();

    /// Recalcula el tema, por ejemplo tras wxEVT_SYS_COLOUR_CHANGED.
    static void Refresh();

    const PALETTE& Palette() const { return m_palette; }

    wxColour Well() const { return ToWx( m_palette.well ); }
    wxColour Bg0() const { return ToWx( m_palette.bg0 ); }
    wxColour Bg1() const { return ToWx( m_palette.bg1 ); }
    wxColour Bg2() const { return ToWx( m_palette.bg2 ); }
    wxColour Bg3() const { return ToWx( m_palette.bg3 ); }
    wxColour Line() const { return ToWx( m_palette.line ); }
    wxColour Text() const { return ToWx( m_palette.text ); }
    wxColour Muted() const { return ToWx( m_palette.muted ); }
    wxColour Dim() const { return ToWx( m_palette.dim ); }
    wxColour Accent() const { return ToWx( m_palette.accent ); }
    wxColour OnAccent() const { return ToWx( m_palette.onAccent ); }
    wxColour Ok() const { return ToWx( m_palette.ok ); }
    wxColour Warn() const { return ToWx( m_palette.warn ); }
    wxColour Error() const { return ToWx( m_palette.error ); }
    wxColour UserBubble() const { return ToWx( m_palette.userBubble ); }
    wxColour Channel1() const { return ToWx( m_palette.channel1 ); }
    wxColour Channel2() const { return ToWx( m_palette.channel2 ); }

    /// Letra normal de la interfaz (la misma que usa KiCad en sus paneles).
    wxFont Font() const;

    /// Letra pequeña para etiquetas de sección y unidades.
    wxFont SmallFont() const;

    /// Letra seminegrita para títulos.
    wxFont BoldFont() const;

    /// Letra de ancho fijo para lecturas numéricas.
    wxFont MonoFont() const;

private:
    THEME();

    PALETTE m_palette;
};


/// Pinta fondo y texto del tema en una ventana y en sus hijas.
void ApplyTheme( wxWindow* aWindow );


/// Donde wxWidgets usa GTK, wxRect2DDouble no se hace solo desde un wxRect.
inline wxRect2DDouble Rect2D( const wxRect& aRect )
{
    return wxRect2DDouble( aRect.x, aRect.y, aRect.width, aRect.height );
}


/// Rectángulo redondeado relleno, con borde opcional.
void FillRoundRect( wxGraphicsContext* aGc, const wxRect2DDouble& aRect, double aRadius,
                    const wxColour& aFill, const wxColour& aBorder = wxNullColour );


/// Íconos simples dibujados con trazos, para no depender de imágenes.
enum class ICON
{
    NONE,
    SPARKLE,    ///< una sugerencia de la IA
    TRACE,      ///< marca de Trace PCB: el infinito trazado como una pista, con su vía
    SEND,       ///< enviar mensaje
    ARROW_DOWN, ///< bajar al final de la conversación
    ATTACH,     ///< adjuntar archivo
    NEW_CHAT,   ///< conversación nueva
    PLAY,
    PAUSE,
    STEP,
    RESET,
    CHEVRON_DOWN,
    PROBE_PLUS,  ///< punta + del multímetro
    PROBE_MINUS, ///< punta − del multímetro
    CLOSE,
    STOP,
    WAVE_SINE,
    WAVE_TRIANGLE,
    WAVE_SQUARE,
    LEVEL,         ///< tensión continua
    SWITCH_OPEN,
    SWITCH_CLOSED,
    COPY,
    CHECK,
    PLUS,
    SEARCH,
    FOLDER_PLUS,
    MORE,          ///< tres puntos
    BOOK,          ///< aprender
    BOX,           ///< un producto
    BULB,          ///< un proyecto propio
    CHIP,          ///< trabajo profesional
    PANEL,         ///< el panel de la derecha
    WINDOW,        ///< otra ventana: el editor
    SHEETS,        ///< varias hojas
    BLOCKS,        ///< bloques en una hoja
    FOLDER,
    PENCIL,        ///< cambiar el nombre
    TRASH,
    EYE,           ///< se ve
    EYE_OFF,       ///< escondida
    BLANK,         ///< una hoja sin nada
    STAR,
    STAR_ON,       ///< de las favoritas
    SLIDERS,       ///< ajustes de una lista
    CHEVRON_RIGHT,
    CHEVRON_LEFT
};


void DrawIcon( wxGraphicsContext* aGc, ICON aIcon, const wxRect2DDouble& aBox,
               const wxColour& aColor );


/// La marca de Trace PCB en un instante de su animación; el ícono TRACE es la marca completa.
void DrawTraceMark( wxGraphicsContext* aGc, const wxRect2DDouble& aBox, const wxColour& aColor,
                    const TRACE_FRAME& aFrame = TRACE_FRAME() );

} // namespace AI_DOCK

#endif // AI_DOCK_THEME_H
