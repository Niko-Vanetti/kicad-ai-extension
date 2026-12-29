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

#include <wx/string.h>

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

} // namespace AI_DOCK

#endif // AI_OPENING_H
