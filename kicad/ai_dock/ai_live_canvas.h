/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_live_canvas.h
 * El lienzo de KiCad dentro de la ventana principal: el del editor de esquemas, el de placas y el del visor 3D, con su
 * misma rueda, sus colores y su cuadrícula, pero solo para mirar. Cada uno lo crea el módulo de KiCad que sabe
 * dibujarlo (KIFACE::CreateKiWindow), y trabaja con una lectura propia: nunca toca lo que haya abierto en un editor.
 */

#ifndef AI_LIVE_CANVAS_H
#define AI_LIVE_CANVAS_H

#include <functional>
#include <vector>

#include <wx/colour.h>
#include <wx/panel.h>
#include <wx/string.h>

class PROJECT;

namespace AI_DOCK
{

/// Con qué número se le pide cada lienzo a su módulo.
inline constexpr int LIVE_SHEET = 29401;
inline constexpr int LIVE_BOARD = 29402;
inline constexpr int LIVE_SOLID = 29403;

struct LIVE_SOURCE
{
    wxString              settings;     ///< copia del .kicad_pro: leerla no bloquea ni cambia el de verdad
    wxString              folder;       ///< la carpeta del proyecto
    wxString              file;         ///< el .kicad_sch principal o el .kicad_pcb
    wxString              stamp;        ///< si no cambia, vale lo que ya se leyó
    std::vector<wxString> path;         ///< de cuadro en cuadro hasta la hoja

    bool operator==( const LIVE_SOURCE& ) const = default;
};

struct LIVE_PART
{
    wxString ref;
    wxString value;
    wxString about;
};

/// Una capa de la placa, como en la lista del editor.
struct LIVE_LAYER
{
    int      id = 0;
    wxString name;
    wxColour colour;
    bool     copper = false;
    bool     used = false;          ///< de cobre y con pistas o vertidos
    bool     shown = true;
    bool     top = false;           ///< la que se ve por encima

    bool operator==( const LIVE_LAYER& ) const = default;
};


/// Cómo quedó una huella al abrirla en 3D.
enum class PART_SOLID
{
    SHOWN,
    NO_MODEL,       ///< la huella no trae modelo 3D
    MISSING         ///< no se encontró la huella
};


class LIVE_CANVAS : public wxPanel
{
public:
    using wxPanel::wxPanel;

    /// @param aKeep es lo mismo que se veía, con cambios: se sigue mirando el mismo sitio. Falso si no se puede leer.
    virtual bool Open( const LIVE_SOURCE& aFrom, bool aKeep ) = 0;
    virtual void Fit() = 0;

    /// En 3D, una sola pieza: la huella «biblioteca:nombre», con las bibliotecas de ese proyecto.
    virtual PART_SOLID OpenPart( const wxString& aFootprint, PROJECT& aProject ) { return PART_SOLID::MISSING; }
    virtual void Zoom( bool aIn ) = 0;

    /// En 3D, la placa por el otro lado.
    virtual void Flip() {}

    /// Las capas de la placa que tienen algo, con todas las de cobre primero.
    virtual std::vector<LIVE_LAYER> Layers() const { return {}; }
    virtual void                    ShowLayer( int aLayer, bool aShow ) {}
    virtual void                    TopLayer( int aLayer ) {}

    /**
     * Mientras se edita aquí mismo manda el editor de KiCad: las capas y los botones de ampliar son los suyos.
     * @param aEditor nulo cuando se deja de editar
     * @param aGo a qué hoja ir, o nulo para quedarse en la que está
     */
    virtual void Lead( wxWindow* aEditor, const LIVE_SOURCE* aGo ) {}

    /// Pone el editor donde estaba mirando la persona: KiCad lo encuadra a su manera nada más crearlo.
    virtual void Look() {}

    /// La hoja en la que está el editor, de cuadro en cuadro.
    virtual std::vector<wxString> Where() const { return {}; }

    std::function<void()>                         OnEdit;        ///< doble clic, o una tecla de las de editar
    std::function<void( const wxString& aSheet )> OnSheet;       ///< un clic en el cuadro de una hoja
    std::function<void( const LIVE_PART* )>       OnPart;        ///< un clic en una pieza, o en nada
    std::function<void()>                         OnUp;          ///< salir de la hoja, con el teclado
};


LIVE_CANVAS* NewSheetCanvas( wxWindow* aParent );
LIVE_CANVAS* NewBoardCanvas( wxWindow* aParent, bool aSolid );

} // namespace AI_DOCK

#endif // AI_LIVE_CANVAS_H
