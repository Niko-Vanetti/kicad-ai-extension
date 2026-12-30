/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_float_card.h
 * Una tarjeta que flota sobre el dibujo: esquinas suaves, sombra y sin quitar nunca el foco.
 * El lienzo de KiCad es OpenGL y no deja ver a través de sus hijas, así que es una ventana aparte.
 */

#ifndef AI_FLOAT_CARD_H
#define AI_FLOAT_CARD_H

#include <functional>
#include <vector>

#include <wx/frame.h>
#include <wx/graphics.h>
#include <wx/timer.h>
#include <wx/weakref.h>

namespace AI_DOCK
{

class FLOAT_CARD : public wxFrame
{
public:
    /// aTick: cada cuánto se repinta, en milisegundos.
    FLOAT_CARD( wxWindow* aCanvas, int aTick );

    /// Entra subiendo un poco y apareciendo.
    void Appear();
    void Leave();

    /// Vuelve a quedar por encima de lo demás que flota, sin tomar el foco.
    void Front();

    /// El sitio en el que se coloca, en coordenadas del lienzo; sin esto, el lienzo entero.
    std::function<wxRect()> Where;

    /// Pedida, aunque ahora no se vea porque el editor está minimizado o en otra pestaña.
    bool Up() const { return m_up; }

protected:
    struct SPOT
    {
        wxRect2DDouble        box;
        std::function<void()> press;
    };

    /// Dónde va la tarjeta sin contar la sombra, dentro del lienzo.
    virtual wxRect Seat() = 0;

    /// Pinta el contenido; aBox es la tarjeta, ya con su fondo.
    virtual void Draw( wxGraphicsContext* aGc, const wxRect2DDouble& aBox ) = 0;

    /// Cada paso del reloj, antes de pintar.
    virtual void Tick() {}

    virtual double Radius() const { return FromDIP( 14 ); }

    /// Lo que se puede pulsar; lo rellena Draw.
    std::vector<SPOT> m_spots;

    bool Over( const wxRect2DDouble& aBox ) const { return m_mouse.x >= 0 && aBox.Contains( wxPoint2DDouble( m_mouse ) ); }

    wxWindow* Canvas() const { return m_canvas.get(); }
    wxRect    Area() const { return Where ? Where() : wxRect( m_canvas->GetClientSize() ); }

private:
    int  margin() const { return FromDIP( 25 ); }
    void step();
    void compose( const wxPoint& aAt, const wxSize& aSize, double aOpacity );

    wxWeakRef<wxWindow> m_canvas;
    wxTimer             m_timer;
    wxPoint             m_mouse{ -1, -1 };
    wxLongLong          m_since = 0;
    int                 m_tick;
    bool                m_up = false;
    wxImage             m_drawn;        ///< lo último pintado, donde el sistema mezcla la ventana él mismo
};


/// Fondo de lo que flota: un punto más claro que los paneles.
wxColour FloatFill();

/// Redondea las esquinas de una imagen, con el borde suave.
void RoundCorners( wxImage& aImage, double aRadius );

/// Texto con un brillo que lo recorre mientras se trabaja.
void DrawShimmer( wxGraphicsContext* aGc, const wxString& aText, const wxFont& aFont, double aX, double aY,
                  double aSeconds );

} // namespace AI_DOCK

#endif // AI_FLOAT_CARD_H
