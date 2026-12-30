/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_opening.h
 * Lo que se ve mientras KiCad carga un editor: el esquema o la placa trazándose. KiCad no atiende nada en ese rato, así
 * que lo dibuja un hilo aparte. Solo en Windows; en los demás sistemas no sale nada.
 */

#ifndef AI_OPENING_H
#define AI_OPENING_H

#include <memory>

#include <wx/gdicmn.h>
#include <wx/string.h>

#include <widgets/progress_reporter_base.h>

class wxTopLevelWindow;
class wxWindow;

namespace AI_DOCK
{

/// Sale en el centro de aOver y se va al destruirlo.
class OPENING
{
public:
    OPENING( wxWindow* aOver, bool aBoard, const wxString& aName );
    ~OPENING();

    OPENING( const OPENING& ) = delete;
    OPENING& operator=( const OPENING& ) = delete;

private:
    struct SHOW;
    std::unique_ptr<SHOW> m_show;
};


/**
 * Cambiar de conversación sin saltos: una foto de lo que se veía queda encima y se desvanece al destruirla, cuando
 * lo nuevo ya está pintado debajo.
 */
class FADE
{
public:
    /// aWhere, en la pantalla; aFrom, la ventana de Windows de la que se toma la foto: la misma, o la de otro KiCad.
    FADE( wxTopLevelWindow* aOver, const wxRect& aWhere, void* aFrom = nullptr );
    ~FADE();
    FADE( const FADE& ) = delete;
    FADE& operator=( const FADE& ) = delete;

private:
    struct SHOW;
    std::shared_ptr<SHOW> m_show;
};


/// En vez del cuadro «Cargando…» de KiCad: la carga avanza igual, sin una ventana delante.
class QUIET_PROGRESS : public PROGRESS_REPORTER_BASE
{
public:
    QUIET_PROGRESS() : PROGRESS_REPORTER_BASE( 1 ) {}
    void Hide() {}

private:
    bool updateUI() override { return true; }
};


/// Existe y se pinta, pero nadie la ve: ni en la pantalla ni en la barra de tareas. Fuera de Windows, minimizada.
void Veil( wxTopLevelWindow* aWindow, bool aHide );
bool Veiled( const wxWindow* aWindow );

/// La primera vez, sin ponerse delante ni quitar el foco: el editor en el que trabaja la IA para quien no lo mira.
void ShowVeiled( wxTopLevelWindow* aWindow );

/// Y al abrirla la persona, sale como cualquier otra.
void Unveil( wxTopLevelWindow* aWindow );

/**
 * Mete el editor de KiCad en aHost, sin marco, menús ni paneles: solo el dibujo y sus herramientas. Es el de verdad,
 * con sus teclas y su deshacer. Ya tiene que estar abierto, aunque nadie lo vea. Falso donde no se puede (fuera de
 * Windows).
 */
bool Nest( wxTopLevelWindow* aWindow, wxWindow* aHost );
bool Nested( const wxWindow* aWindow );
void FitNested( wxTopLevelWindow* aWindow, const wxRect& aWhere );

/// Vuelve a ser una ventana como las demás, con lo que tenía; queda abierta sin que nadie la vea (ver Unveil).
void Unnest( wxTopLevelWindow* aWindow );

/// No hay nadie mirándola: minimizada, escondida, cerrada o debajo de la bienvenida.
bool Unseen( const wxTopLevelWindow* aWindow );

} // namespace AI_DOCK

#endif // AI_OPENING_H
