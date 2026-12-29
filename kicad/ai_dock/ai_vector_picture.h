/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_vector_picture.h
 * Un dibujo que se puede ampliar sin que se emborrone: el SVG que exporta KiCad, o una imagen si no hay otra cosa.
 * Se pinta por trozos y en un hilo aparte: mover y ampliar no esperan a nadie.
 */

#ifndef AI_VECTOR_PICTURE_H
#define AI_VECTOR_PICTURE_H

#include "ai_sheet_logic.h"

#include <condition_variable>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <thread>
#include <vector>

#include <wx/image.h>
#include <wx/string.h>

struct NSVGimage;

namespace AI_DOCK
{

class PICTURE
{
public:
    /// Nada si el archivo no se entiende.
    static std::shared_ptr<const PICTURE> Load( const wxString& aFile );
    ~PICTURE();

    /// Lo dibujado, con algo de aire, en las unidades del archivo (milímetros en un SVG de KiCad).
    const SHEET_BOX& Box() const { return m_box; }
    const wxColour&  Paper() const { return m_paper; }

    /// Más allá de esta escala solo se verían cuadros.
    double MostScale() const { return m_pixels.empty() ? 60.0 : 1.5; }

    /// RGB de aSize píxeles: el punto (aX, aY) queda en la esquina y cada unidad mide aScale píxeles.
    std::vector<unsigned char> Draw( double aX, double aY, double aScale, const wxSize& aSize ) const;

private:
    PICTURE() = default;
    void drawVector( std::vector<unsigned char>& aOut, double aX, double aY, double aScale, const wxSize& aSize ) const;
    void drawPixels( std::vector<unsigned char>& aOut, double aX, double aY, double aScale, const wxSize& aSize ) const;

    NSVGimage*                 m_svg = nullptr;
    std::vector<unsigned char> m_pixels;
    wxSize                     m_size;
    SHEET_BOX                  m_box;
    wxColour                   m_paper{ 0xF5, 0xF4, 0xEF };
};


/// Pinta en su hilo y solo lo último que se le pidió.
class PICTURE_PAINTER
{
public:
    struct JOB
    {
        std::shared_ptr<const PICTURE> picture;
        double                         x = 0, y = 0, scale = 1;
        wxSize                         size;
    };

    /// aDone se llama desde el hilo que pinta.
    explicit PICTURE_PAINTER( std::function<void( const JOB&, std::vector<unsigned char> )> aDone );
    ~PICTURE_PAINTER();

    void Ask( JOB aJob );

private:
    void run();

    std::function<void( const JOB&, std::vector<unsigned char> )> m_done;
    std::mutex                                                    m_lock;
    std::condition_variable                                       m_wake;
    std::optional<JOB>                                            m_next;
    bool                                                          m_quit = false;
    std::thread                                                   m_thread;
};

} // namespace AI_DOCK

#endif // AI_VECTOR_PICTURE_H
