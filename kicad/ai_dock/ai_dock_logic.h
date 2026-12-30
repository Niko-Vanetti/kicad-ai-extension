/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 *
 * This program is free software: you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the
 * Free Software Foundation, either version 3 of the License, or (at your
 * option) any later version.
 *
 * This program is distributed in the hope that it will be useful, but
 * WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU General
 * Public License for more details.
 *
 * You should have received a copy of the GNU General Public License along
 * with this program. If not, see <https://www.gnu.org/licenses/>.
 */

/**
 * @file ai_dock_logic.h
 * Lógica pura de los paneles (sin wxWidgets) para poder probarla sola:
 * la paleta de colores que se deriva del fondo de KiCad y el corte de texto
 * en líneas para las burbujas del chat.
 */

#ifndef AI_DOCK_LOGIC_H
#define AI_DOCK_LOGIC_H

#include "ai_dock_markdown.h"

#include <sstream>
#include <array>
#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstring>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <map>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace AI_DOCK
{

struct COLOR_RGB
{
    uint8_t r = 0;
    uint8_t g = 0;
    uint8_t b = 0;

    bool operator==( const COLOR_RGB& aOther ) const
    {
        return r == aOther.r && g == aOther.g && b == aOther.b;
    }
};


inline COLOR_RGB Hex( uint32_t aValue )
{
    return COLOR_RGB{ static_cast<uint8_t>( ( aValue >> 16 ) & 0xFF ),
                static_cast<uint8_t>( ( aValue >> 8 ) & 0xFF ),
                static_cast<uint8_t>( aValue & 0xFF ) };
}


/// Mezcla lineal de dos colores; aT = 0 devuelve aA, aT = 1 devuelve aB.
inline COLOR_RGB Mix( const COLOR_RGB& aA, const COLOR_RGB& aB, double aT )
{
    aT = std::clamp( aT, 0.0, 1.0 );

    auto ch = [aT]( uint8_t a, uint8_t b )
    {
        return static_cast<uint8_t>( std::lround( a + ( b - a ) * aT ) );
    };

    return COLOR_RGB{ ch( aA.r, aB.r ), ch( aA.g, aB.g ), ch( aA.b, aB.b ) };
}


/// Luminancia relativa según WCAG 2.x.
inline double RelativeLuminance( const COLOR_RGB& aColor )
{
    auto lin = []( uint8_t c )
    {
        double s = c / 255.0;
        return s <= 0.04045 ? s / 12.92 : std::pow( ( s + 0.055 ) / 1.055, 2.4 );
    };

    return 0.2126 * lin( aColor.r ) + 0.7152 * lin( aColor.g ) + 0.0722 * lin( aColor.b );
}


/// Contraste WCAG entre dos colores (de 1 a 21).
inline double ContrastRatio( const COLOR_RGB& aA, const COLOR_RGB& aB )
{
    double la = RelativeLuminance( aA );
    double lb = RelativeLuminance( aB );

    if( la < lb )
        std::swap( la, lb );

    return ( la + 0.05 ) / ( lb + 0.05 );
}


inline bool IsDark( const COLOR_RGB& aColor )
{
    return RelativeLuminance( aColor ) < 0.18;
}



/**
 * Acerca aColor al blanco (o al negro) hasta que tenga al menos aMinRatio de
 * contraste con todos los fondos de aBackgrounds.
 */
inline COLOR_RGB EnsureContrast( COLOR_RGB aColor, const std::vector<COLOR_RGB>& aBackgrounds, double aMinRatio,
                           bool aTowardWhite )
{
    const COLOR_RGB target = aTowardWhite ? Hex( 0xFFFFFF ) : Hex( 0x000000 );

    auto worst = [&]( const COLOR_RGB& aCandidate )
    {
        double w = 21.0;

        for( const COLOR_RGB& bg : aBackgrounds )
            w = std::min( w, ContrastRatio( aCandidate, bg ) );

        return w;
    };

    for( int step = 0; step <= 40 && worst( aColor ) < aMinRatio; ++step )
        aColor = Mix( aColor, target, 0.08 );

    return aColor;
}

/**
 * Colores de los paneles. Los fondos salen del fondo real de la ventana de
 * KiCad, así el panel se ve como Propiedades o Apariencia y no como una
 * ventana aparte con controles blancos.
 */
struct PALETTE
{
    bool dark = true;

    COLOR_RGB well;       ///< fondo de página, detrás de las tarjetas
    COLOR_RGB bg0;        ///< fondo del panel (igual al de KiCad)
    COLOR_RGB bg1;        ///< cabeceras y barras
    COLOR_RGB bg2;        ///< tarjetas y burbujas de la IA
    COLOR_RGB bg3;        ///< cajas de texto y botón al pasar el ratón
    COLOR_RGB line;       ///< bordes finos
    COLOR_RGB text;       ///< texto principal
    COLOR_RGB muted;      ///< texto secundario
    COLOR_RGB dim;        ///< texto de ayuda dentro de cajas vacías
    COLOR_RGB accent;     ///< botón principal y selección
    COLOR_RGB onAccent;   ///< texto sobre el botón principal
    COLOR_RGB ok;         ///< aprobar, todo bien
    COLOR_RGB warn;       ///< aviso
    COLOR_RGB error;      ///< error, sonda negativa del multímetro
    COLOR_RGB userBubble; ///< burbuja de los mensajes del usuario
    COLOR_RGB channel1;   ///< sonda 1 del osciloscopio
    COLOR_RGB channel2;   ///< sonda 2 del osciloscopio
};


/**
 * Arma la paleta a partir del fondo de la ventana de KiCad.
 *
 * Con fondo oscuro (el tema oscuro de Windows o de GTK) los niveles suben un
 * poco de brillo sobre ese fondo; con fondo claro bajan. Los colores de acento
 * son fijos para que el verde de "Aprobar" o el rojo de un error signifiquen
 * siempre lo mismo.
 */
inline PALETTE MakePalette( const COLOR_RGB& aWindowBackground )
{
    PALETTE p;
    p.dark = IsDark( aWindowBackground );

    const COLOR_RGB white = Hex( 0xFFFFFF );
    const COLOR_RGB black = Hex( 0x000000 );

    p.bg0 = aWindowBackground;

    if( p.dark )
    {
        p.well       = Mix( p.bg0, black, 0.300 );
        p.bg1        = Mix( p.bg0, white, 0.020 );
        p.bg2        = Mix( p.bg0, white, 0.045 );
        p.bg3        = Mix( p.bg0, white, 0.075 );
        p.line       = Mix( p.bg0, white, 0.120 );
        p.text       = Hex( 0xD6D6D6 );
        p.muted      = Hex( 0x9B9BA0 );
        p.dim        = Hex( 0x8A8A90 );
        p.accent     = Hex( 0x1F6FCC );
        p.onAccent   = Hex( 0xFFFFFF );
        p.ok         = Hex( 0x3FB950 );
        p.warn       = Hex( 0xE3A33B );
        p.error      = Hex( 0xF05252 );
        p.userBubble = Hex( 0x2C4A6E );
        p.channel1   = Hex( 0xF2D33C );
        p.channel2   = Hex( 0x36C5D9 );
    }
    else
    {
        p.well       = Mix( p.bg0, black, 0.070 );
        p.bg1        = Mix( p.bg0, black, 0.025 );
        p.bg2        = RelativeLuminance( p.bg0 ) > 0.85 ? Mix( p.bg0, black, 0.030 )
                                                             : Mix( p.bg0, white, 0.60 );
        p.bg3        = Mix( p.bg0, black, 0.050 );
        p.line       = Mix( p.bg0, black, 0.160 );
        p.text       = Hex( 0x1F1F22 );
        p.muted      = Hex( 0x55555C );
        p.dim        = Hex( 0x6A6A72 );
        p.accent     = Hex( 0x1A6FD1 );
        p.onAccent   = Hex( 0xFFFFFF );
        p.ok         = Hex( 0x1F7A33 );
        p.warn       = Hex( 0x9A5F00 );
        p.error      = Hex( 0xC62828 );
        p.userBubble = Hex( 0xDBE8F7 );
        p.channel1   = Hex( 0x9A7700 );
        p.channel2   = Hex( 0x00838F );
    }

    // Los grises de texto se ajustan al fondo real: en un tema muy claro o
    // poco común siguen siendo legibles.
    const std::vector<COLOR_RGB> panels{ p.well, p.bg0, p.bg1, p.bg2, p.bg3 };
    const bool             towardWhite = p.dark;

    p.text  = EnsureContrast( p.text, panels, 7.0, towardWhite );
    p.muted = EnsureContrast( p.muted, panels, 4.6, towardWhite );
    p.dim   = EnsureContrast( p.dim, panels, 4.6, towardWhite );
    p.line  = EnsureContrast( p.line, { p.bg0 }, 1.3, towardWhite );

    for( COLOR_RGB* status : { &p.ok, &p.warn, &p.error, &p.channel1, &p.channel2 } )
        *status = EnsureContrast( *status, panels, 3.0, towardWhite );

    return p;
}


/// Lo que lleva un paso de la IA: «4 s», «1 min 05 s». Vacío si fue tan corto que no aporta.
inline std::string StepTime( double aSeconds )
{
    if( !( aSeconds >= 1.0 ) )
        return "";

    const long total = static_cast<long>( aSeconds );

    if( total < 60 )
        return std::to_string( total ) + " s";

    const std::string rest = std::to_string( total % 60 );
    return std::to_string( total / 60 ) + " min " + ( rest.size() < 2 ? "0" : "" ) + rest + " s";
}


/// Nombre de una red como lo escribe KiCad: el simulador cambia «Net-(D1-A)» por «Net-_D1-A_».
inline std::string NetLabel( const std::string& aNet )
{
    // La corriente de una pieza por una de sus redes: «U1|/OUT».
    if( const size_t bar = aNet.find( '|' ); bar != std::string::npos )
        return aNet.substr( 0, bar ) + " · " + NetLabel( aNet.substr( bar + 1 ) );

    const size_t start = aNet.find( "Net-_" );

    if( start == std::string::npos || aNet.back() != '_' || aNet.size() < start + 7 )
        return aNet;

    std::string net = aNet;
    net[start + 4] = '(';
    net.back() = ')';
    return net;
}


/// Mando de una barra de desplazamiento; alto 0 si todo el contenido cabe.
struct SCROLL_THUMB
{
    int y = 0;
    int height = 0;
};


/// Sitio del mando en una pista que empieza en aTop y mide aTrack.
inline SCROLL_THUMB ScrollThumb( int aTop, int aTrack, int aView, int aContent, int aPos,
                                 int aMinHeight )
{
    SCROLL_THUMB thumb;

    if( aTrack <= 0 || aView <= 0 || aContent <= aView )
        return thumb;

    const double share = static_cast<double>( aView ) / aContent;
    thumb.height = std::min( aTrack, std::max( aMinHeight, static_cast<int>( aTrack * share ) ) );

    const double done = std::clamp( static_cast<double>( aPos ) / ( aContent - aView ), 0.0, 1.0 );
    thumb.y = aTop + static_cast<int>( std::lround( done * ( aTrack - thumb.height ) ) );
    return thumb;
}


/// Al revés: desplazamiento que deja el mando en aThumbY.
inline int ScrollFromThumb( int aThumbY, int aTop, int aTrack, int aThumbHeight, int aView,
                            int aContent )
{
    const int room = aTrack - aThumbHeight;

    if( room <= 0 || aContent <= aView )
        return 0;

    const double done = std::clamp( static_cast<double>( aThumbY - aTop ) / room, 0.0, 1.0 );
    return static_cast<int>( std::lround( done * ( aContent - aView ) ) );
}


/**
 * Estado de los paneles de KiCad AI que se guarda aparte del diseño de KiCad.
 *
 * El diseño de paneles de KiCad (la «perspectiva» de wxAUI) se comparte con el
 * KiCad oficial, que no conoce estos paneles; si el oficial guarda el diseño,
 * wxWidgets 3.2 oculta al cargarlo los paneles que no aparecen en él. Por eso
 * KiCad AI recuerda en su propio archivo si cada panel estaba abierto.
 *
 * Formato: una línea «clave=0|1» por panel, por ejemplo «pcbnew.asistente=1».
 * Las líneas vacías, las que empiezan por «#» y las mal formadas se ignoran.
 */
using PANE_STATE = std::map<std::string, bool>;


inline PANE_STATE ParsePaneState( const std::string& aText )
{
    PANE_STATE state;
    size_t     pos = 0;

    while( pos <= aText.size() )
    {
        size_t      end = aText.find( '\n', pos );
        std::string line = aText.substr( pos, end == std::string::npos ? std::string::npos
                                                                       : end - pos );
        pos = end == std::string::npos ? aText.size() + 1 : end + 1;

        // Quita espacios y el \r de los archivos guardados en Windows.
        auto isSpace = []( char c ) { return c == ' ' || c == '\t' || c == '\r'; };

        while( !line.empty() && isSpace( line.back() ) )
            line.pop_back();

        size_t first = 0;

        while( first < line.size() && isSpace( line[first] ) )
            ++first;

        line.erase( 0, first );

        if( line.empty() || line[0] == '#' )
            continue;

        size_t eq = line.find( '=' );

        if( eq == std::string::npos || eq == 0 || eq + 2 != line.size() )
            continue;

        char value = line[eq + 1];

        if( value != '0' && value != '1' )
            continue;

        state[line.substr( 0, eq )] = value == '1';
    }

    return state;
}


inline std::string SerializePaneState( const PANE_STATE& aState )
{
    std::string out = "# Paneles de KiCad AI abiertos (1) o cerrados (0)\n";

    for( const auto& [key, shown] : aState )
    {
        // Una clave con '=' o saltos de línea no se podría volver a leer.
        if( key.empty() || key.find_first_of( "=\n\r#" ) != std::string::npos )
            continue;

        out += key + "=" + ( shown ? "1" : "0" ) + "\n";
    }

    return out;
}


/**
 * Tipos de problema que señala la IA sobre el lienzo. Cada uno tiene su color
 * fijo, el mismo en la lista del asistente y en la zona o la marca del lienzo
 * (ver docs/DISENO_INTERFAZ.md).
 */
enum class ISSUE_KIND
{
    FAULT,  ///< rojo: error eléctrico o de fabricación
    SIGNAL, ///< amarillo: problema de señal
    PART,   ///< verde: falta una pieza recomendada
    TIP     ///< azul: mejora opcional
};


/// Color del tipo de problema. No depende del tema: va sobre el lienzo.
inline COLOR_RGB IssueColour( ISSUE_KIND aKind )
{
    switch( aKind )
    {
    case ISSUE_KIND::FAULT:  return Hex( 0xFF4D4D );
    case ISSUE_KIND::SIGNAL: return Hex( 0xFFD23F );
    case ISSUE_KIND::PART:   return Hex( 0x3DDC84 );
    case ISSUE_KIND::TIP:    return Hex( 0x5AA9FF );
    }

    return Hex( 0xFFD23F );
}


/// Contorno oscuro que acompaña a la zona para que se vea sobre cualquier cobre.
inline COLOR_RGB IssueOutline()
{
    return Hex( 0x000000 );
}


/// Tipo de problema a partir de la categoría del motor ("error", "senal"...).
inline ISSUE_KIND IssueKindFromCategory( const std::string& aCategory )
{
    if( aCategory == "error" )
        return ISSUE_KIND::FAULT;

    if( aCategory == "pieza" )
        return ISSUE_KIND::PART;

    if( aCategory == "mejora" )
        return ISSUE_KIND::TIP;

    return ISSUE_KIND::SIGNAL;
}


/// Nombre corto del tipo, para la lista y la ventanita del lienzo (UTF-8).
inline const char* IssueKindName( ISSUE_KIND aKind )
{
    switch( aKind )
    {
    case ISSUE_KIND::FAULT:  return "Error";
    case ISSUE_KIND::SIGNAL: return "Señal";
    case ISSUE_KIND::PART:   return "Falta una pieza";
    case ISSUE_KIND::TIP:    return "Mejora";
    }

    return "Señal";
}


/// Zona de un problema en mm de la placa (x0,y0 arriba a la izquierda).
struct PROBLEM_AREA
{
    double x0 = 0, y0 = 0, x1 = 0, y1 = 0;

    bool IsEmpty() const { return x1 <= x0 || y1 <= y0; }

    bool Contains( double aX, double aY, double aMargin = 0 ) const
    {
        return aX >= x0 - aMargin && aX <= x1 + aMargin && aY >= y0 - aMargin
               && aY <= y1 + aMargin;
    }

    double Size() const { return ( x1 - x0 ) * ( y1 - y0 ); }
};


/// Una medida que respalda el problema: «Separación 0,10 mm», con su origen.
struct PROBLEM_EVIDENCE
{
    std::string label;
    std::string text;
    std::string source;
};


/// Un problema de la placa tal como lo da el motor (kicad_ai/problems.py).
struct PROBLEM
{
    std::string                   id;
    ISSUE_KIND                    kind = ISSUE_KIND::SIGNAL;
    std::string                   title;
    std::string                   summary;
    std::string                   detail;
    std::string                   place;
    std::string                   layer;
    std::string                   source;
    std::string                   search; ///< lo que se pide a la IA al pulsar «Buscar»
    std::string                   nearRef;
    std::string                   nearPad;
    double                        x = 0; ///< mm
    double                        y = 0; ///< mm
    PROBLEM_AREA                  area;
    std::vector<std::string>      nets;
    std::vector<PROBLEM_EVIDENCE> evidence;
};


/// Cuántos problemas hay de cada tipo, en el orden de ISSUE_KIND.
inline std::vector<int> CountByKind( const std::vector<PROBLEM>& aProblems )
{
    std::vector<int> counts( 4, 0 );

    for( const PROBLEM& p : aProblems )
        counts[static_cast<int>( p.kind )]++;

    return counts;
}


/**
 * Qué marca hay bajo el ratón. Cada marca es una zona (placa) o un círculo
 * (esquemático); se devuelve la más pequeña que contiene el punto, para que una
 * zona pequeña dentro de otra grande se pueda señalar. -1 si no hay ninguna.
 */
struct MARK_SHAPE
{
    PROBLEM_AREA box;         ///< zona, si la marca es una zona
    double       cx = 0;      ///< centro del círculo, si es un círculo
    double       cy = 0;
    double       radius = 0;  ///< 0 si es una zona
};


/// Un círculo con «!» del esquemático, en unidades del lienzo.
struct MARK_POINT
{
    double     x = 0;
    double     y = 0;
    int        problem = -1;
    ISSUE_KIND kind = ISSUE_KIND::SIGNAL;
};


/// Varios avisos que en pantalla quedarían encimados: se dibujan como uno solo.
struct MARK_CLUSTER
{
    double           x = 0;
    double           y = 0;
    ISSUE_KIND       kind = ISSUE_KIND::SIGNAL; ///< el más importante del grupo
    std::vector<int> problems;                  ///< sin repetir, del más importante al menos

    bool Has( int aProblem ) const
    {
        return std::find( problems.begin(), problems.end(), aProblem ) != problems.end();
    }
};


/**
 * Junta los avisos que están a menos de aRadius. Dos grupos quedan siempre separados al
 * menos esa distancia. Con el radio en píxeles pasados al lienzo, al acercar el zoom los
 * grupos se separan solos.
 */
inline std::vector<MARK_CLUSTER> ClusterMarks( const std::vector<MARK_POINT>& aPoints,
                                               double aRadius )
{
    struct GROUP
    {
        double                                  x, y;
        std::vector<std::pair<ISSUE_KIND, int>> members;
    };

    std::vector<GROUP> groups;

    for( const MARK_POINT& p : aPoints )
    {
        GROUP* best = nullptr;
        double bestDist = aRadius * aRadius;

        for( GROUP& g : groups )
        {
            const double dx = p.x - g.x;
            const double dy = p.y - g.y;
            const double dist = dx * dx + dy * dy;

            if( dist < bestDist || ( !best && dist == 0 ) )
            {
                best = &g;
                bestDist = dist;
            }
        }

        if( !best )
        {
            groups.push_back( { p.x, p.y, {} } );
            best = &groups.back();
        }

        best->members.emplace_back( p.kind, p.problem );
    }

    std::vector<MARK_CLUSTER> out;

    for( GROUP& g : groups )
    {
        // ISSUE_KIND va del más importante (error) al menos (mejora).
        std::sort( g.members.begin(), g.members.end() );

        MARK_CLUSTER cluster;
        cluster.x = g.x;
        cluster.y = g.y;
        cluster.kind = g.members.front().first;

        for( const auto& [kind, problem] : g.members )
        {
            if( !cluster.Has( problem ) )
                cluster.problems.push_back( problem );
        }

        out.push_back( std::move( cluster ) );
    }

    return out;
}


/// Número del grupo tal como cabe en la insignia.
inline std::string ClusterBadge( size_t aCount )
{
    return aCount < 2 ? std::string() : aCount > 99 ? std::string( "99+" ) : std::to_string( aCount );
}


inline int HitMark( const std::vector<MARK_SHAPE>& aMarks, double aX, double aY, double aMargin )
{
    int    best = -1;
    double bestSize = 0;

    for( size_t i = 0; i < aMarks.size(); ++i )
    {
        const MARK_SHAPE& m = aMarks[i];
        bool              hit = false;
        double            size = 0;

        if( m.radius > 0 )
        {
            double dx = aX - m.cx;
            double dy = aY - m.cy;
            double r = m.radius + aMargin;
            hit = dx * dx + dy * dy <= r * r;
            size = m.radius * m.radius * 4;
        }
        else if( !m.box.IsEmpty() )
        {
            hit = m.box.Contains( aX, aY, aMargin );
            size = m.box.Size();
        }

        if( hit && ( best < 0 || size < bestSize ) )
        {
            best = static_cast<int>( i );
            bestSize = size;
        }
    }

    return best;
}


/// Tecla que, con el clic, abre la recomendación de una marca del lienzo.
enum class CLICK_KEY
{
    ALT,
    CTRL,
    SHIFT
};


inline CLICK_KEY ParseClickKey( const std::string& aText )
{
    if( aText == "ctrl" )
        return CLICK_KEY::CTRL;

    if( aText == "mayus" || aText == "shift" )
        return CLICK_KEY::SHIFT;

    return CLICK_KEY::ALT;
}


/// Un mensaje del historial local de KiCad: «PCB Save», o «Pre-restore backup: 2 files changed» y un archivo por línea.
inline std::string HistoryKind( const std::string& aMessage )
{
    return aMessage.substr( 0, aMessage.find_first_of( ":\n" ) );
}


inline bool HistoryIsAutomatic( const std::string& aMessage )
{
    return HistoryKind( aMessage ) == "Autosave";
}


/// Lo mismo, en palabras de la persona.
inline std::string HistoryTitle( const std::string& aMessage )
{
    const std::string kind = HistoryKind( aMessage );
    auto              ends = [&]( const std::string& aTail )
    { return kind.size() >= aTail.size() && kind.compare( kind.size() - aTail.size(), aTail.size(), aTail ) == 0; };

    if( kind == "Autosave" )
        return "Guardado automático";

    if( kind == "PCB Save" )
        return "Guardaste la placa";

    if( kind == "SCH Save" )
        return "Guardaste el esquema";

    if( kind == "Close" )
        return "Al cerrar el proyecto";

    if( kind == "Newer files on disk" )
        return "Archivos cambiados fuera de KiCad";

    if( kind == "Pre-restore backup" )
        return "Antes de volver a otra versión";

    if( kind.rfind( "Restored from", 0 ) == 0 )
        return "Volviste a una versión anterior";

    if( kind == "Declined restore" )
        return "Cambios que no se recuperaron";

    if( ends( " Save" ) )
        return "Guardaste el proyecto";

    return kind.empty() ? "Versión guardada" : kind;
}


/// Los archivos que cambiaron, sin sus cuentas de líneas: «Dron.kicad_pcb, sensores.kicad_sch».
inline std::string HistoryFiles( const std::string& aMessage )
{
    std::string out;

    for( size_t at = aMessage.find( '\n' ); at != std::string::npos; )
    {
        const size_t next = aMessage.find( '\n', at + 1 );
        std::string  line = aMessage.substr( at + 1, next == std::string::npos ? next : next - at - 1 );
        at = next;

        if( const size_t dot = line.find( ".kicad_" ); dot != std::string::npos )
        {
            line = line.substr( 0, line.find_first_of( " \t\r", dot ) );
            line.erase( 0, line.find_first_not_of( " \t" ) );
            out += ( out.empty() ? "" : ", " ) + line;
        }
    }

    return out;
}


inline std::string ClickKeyId( CLICK_KEY aKey )
{
    switch( aKey )
    {
    case CLICK_KEY::CTRL:  return "ctrl";
    case CLICK_KEY::SHIFT: return "mayus";
    case CLICK_KEY::ALT:   break;
    }

    return "alt";
}


/// Nombre de la tecla para la interfaz (UTF-8).
inline const char* ClickKeyName( CLICK_KEY aKey )
{
    switch( aKey )
    {
    case CLICK_KEY::CTRL:  return "Ctrl";
    case CLICK_KEY::SHIFT: return "Mayús";
    case CLICK_KEY::ALT:   break;
    }

    return "Alt";
}


/**
 * Corta un texto en líneas que caben en aMaxWidth.
 *
 * aMeasure devuelve el ancho en píxeles de un trozo de texto (en la app lo
 * mide wxDC::GetTextExtent; en las pruebas, una función simple). Respeta los
 * saltos de línea del texto y corta palabras más largas que una línea.
 * El texto es UTF-8; nunca corta en medio de un carácter.
 */
inline std::vector<std::string> WrapText( const std::string& aText, int aMaxWidth,
                                          const std::function<int( const std::string& )>& aMeasure )
{
    std::vector<std::string> lines;

    if( aMaxWidth <= 0 )
    {
        lines.push_back( aText );
        return lines;
    }

    // Avanza al inicio del siguiente carácter UTF-8.
    auto nextChar = [&aText]( size_t aPos )
    {
        size_t i = aPos + 1;

        while( i < aText.size() && ( static_cast<unsigned char>( aText[i] ) & 0xC0 ) == 0x80 )
            ++i;

        return i;
    };

    size_t start = 0;

    while( start <= aText.size() )
    {
        size_t end = aText.find( '\n', start );

        if( end == std::string::npos )
            end = aText.size();

        std::string paragraph = aText.substr( start, end - start );
        std::string current;
        size_t      pos = 0;

        if( paragraph.empty() )
            lines.emplace_back();

        while( pos < paragraph.size() )
        {
            size_t wordEnd = paragraph.find( ' ', pos );

            if( wordEnd == std::string::npos )
                wordEnd = paragraph.size();

            std::string word = paragraph.substr( pos, wordEnd - pos );
            std::string candidate = current.empty() ? word : current + " " + word;

            if( aMeasure( candidate ) <= aMaxWidth )
            {
                current = candidate;
            }
            else if( !current.empty() && aMeasure( word ) <= aMaxWidth )
            {
                lines.push_back( current );
                current = word;
            }
            else
            {
                // La palabra sola no cabe: se corta por caracteres.
                if( !current.empty() )
                {
                    lines.push_back( current );
                    current.clear();
                }

                std::string piece;
                size_t      i = 0;

                while( i < word.size() )
                {
                    size_t      n = nextChar( i ) - i;
                    std::string grown = piece + word.substr( i, n );

                    if( !piece.empty() && aMeasure( grown ) > aMaxWidth )
                    {
                        lines.push_back( piece );
                        piece = word.substr( i, n );
                    }
                    else
                    {
                        piece = grown;
                    }

                    i += n;
                }

                current = piece;
            }

            pos = wordEnd + 1;
        }

        if( !current.empty() )
            lines.push_back( current );

        if( end == aText.size() )
            break;

        start = end + 1;
    }

    return lines;
}

/**
 * Cuántos controles opcionales hay que ocultar para que una barra quepa.
 *
 * @param aAvailable ancho disponible.
 * @param aRequired ancho que pide la barra con todo visible.
 * @param aDropWidths ancho que libera cada control opcional, en el orden en que se ocultan.
 * @return número de controles a ocultar, empezando por el primero de aDropWidths.
 */
inline int CountItemsToHide( int aAvailable, int aRequired, const std::vector<int>& aDropWidths )
{
    int hide = 0;

    while( aRequired > aAvailable && hide < static_cast<int>( aDropWidths.size() ) )
        aRequired -= aDropWidths[hide++];

    return hide;
}

/**
 * Alto del panel inferior para que el lienzo no quede en una rendija.
 *
 * @param aTotal alto que se reparten el lienzo y el panel.
 * @param aMinCanvas alto que se le deja al lienzo mientras se pueda.
 * @param aMinPanel alto mínimo del panel.
 * @param aWanted alto que tenía el panel con sitio de sobra.
 */
inline int FitPanelHeight( int aTotal, int aMinCanvas, int aMinPanel, int aWanted )
{
    return std::max( std::min( aMinPanel, aWanted ), std::min( aWanted, aTotal - aMinCanvas ) );
}

/**
 * Junta en líneas completas lo que llega del motor de IA por la tubería, que
 * puede cortar una línea en cualquier punto (incluso en medio de una letra
 * UTF-8). Devuelve solo las líneas terminadas en «\n», sin el «\r» final.
 * Una línea más larga que el límite se descarta entera, para que un motor
 * roto no llene la memoria.
 */
class LINE_BUFFER
{
public:
    explicit LINE_BUFFER( size_t aMaxLine = 8 * 1024 * 1024 ) : m_maxLine( aMaxLine ) {}

    std::vector<std::string> Feed( const std::string& aChunk )
    {
        std::vector<std::string> lines;

        for( char c : aChunk )
        {
            if( c == '\n' )
            {
                if( !m_dropping )
                {
                    if( !m_pending.empty() && m_pending.back() == '\r' )
                        m_pending.pop_back();

                    lines.push_back( std::move( m_pending ) );
                }

                m_pending.clear();
                m_dropping = false;
                continue;
            }

            if( m_dropping )
                continue;

            if( m_pending.size() >= m_maxLine )
            {
                m_pending.clear();
                m_dropping = true;
                ++m_dropped;
                continue;
            }

            m_pending.push_back( c );
        }

        return lines;
    }

    /// Lo que queda sin terminar (por ejemplo, al cerrarse el motor).
    const std::string& Pending() const { return m_pending; }

    /// Cuántas líneas se descartaron por largas.
    int Dropped() const { return m_dropped; }

    void Clear()
    {
        m_pending.clear();
        m_dropping = false;
    }

private:
    size_t      m_maxLine;
    std::string m_pending;
    bool        m_dropping = false;
    int         m_dropped = 0;
};


/**
 * Ajustes sencillos del asistente en un archivo de texto «clave=valor», por
 * ejemplo «proveedor=openai» y «modelo=gpt-5». Las claves no llevan «=» ni
 * saltos de línea; los valores no llevan saltos de línea. Las claves de API
 * nunca van aquí: se guardan en el almacén seguro del sistema.
 */
using KEY_VALUES = std::map<std::string, std::string>;


inline KEY_VALUES ParseKeyValues( const std::string& aText )
{
    KEY_VALUES values;
    size_t     pos = 0;

    while( pos < aText.size() )
    {
        size_t      end = aText.find( '\n', pos );
        std::string line = aText.substr( pos, end == std::string::npos ? std::string::npos
                                                                       : end - pos );
        pos = end == std::string::npos ? aText.size() : end + 1;

        if( !line.empty() && line.back() == '\r' )
            line.pop_back();

        if( line.empty() || line[0] == '#' )
            continue;

        size_t eq = line.find( '=' );

        if( eq == std::string::npos || eq == 0 )
            continue;

        values[line.substr( 0, eq )] = line.substr( eq + 1 );
    }

    return values;
}


inline std::string SerializeKeyValues( const KEY_VALUES& aValues, const std::string& aComment )
{
    std::string out;

    if( !aComment.empty() )
        out += "# " + aComment + "\n";

    for( const auto& [key, value] : aValues )
    {
        if( key.empty() || key[0] == '#' || key.find_first_of( "=\n\r" ) != std::string::npos
            || value.find_first_of( "\n\r" ) != std::string::npos )
        {
            continue;
        }

        out += key + "=" + value + "\n";
    }

    return out;
}

// ------------------------------------------------------------------ simulador

/// Una curva del simulador, ya reducida por el motor.
struct SIM_TRACE
{
    std::string         name;
    std::string         unit;     ///< V, A o dB
    std::vector<double> x;
    std::vector<double> y;
    bool                visible = true;
};


/// Un valor del punto de operación (multímetro).
struct SIM_VALUE
{
    std::string name;
    std::string unit;
    double      value = 0.0;
};


/// Una sonda clavada en el esquema: mide el voltaje de una red o la corriente de una pieza.
struct SIM_PROBE
{
    std::string net;              ///< la red; si mide corriente, la pieza («R1») o la pieza y
                                  ///< la red por la que entra («U1|/OUT»)
    size_t      channel = 0;      ///< color de su curva
    char        tip = 'o';        ///< 'o' voltaje, 'a' corriente, '+' y '-' del multímetro, 'u' cable
                                  ///< USB y 's' adaptador USB-serie, que van en un conector
    bool        placed = false;   ///< la persona la soltó en (x, y)
    double      x = 0.0;
    double      y = 0.0;
    bool        hidden = false;   ///< su curva no se dibuja

    bool Current() const { return tip == 'a'; }
    bool Cable() const { return tip == 'u' || tip == 's'; }

    /// Va en una pieza, no en un cable del esquema.
    bool OnPart() const { return Current() || Cable(); }

    /// De una sonda de corriente, la pieza y la red (vacía si solo tiene un camino).
    std::string Part() const { return net.substr( 0, net.find( '|' ) ); }

    std::string Through() const
    {
        const size_t bar = net.find( '|' );
        return bar == std::string::npos ? std::string() : net.substr( bar + 1 );
    }
};


/// El nombre de una red sin lo que cambia entre el esquema, la placa y el simulador.
inline std::string PlainNet( const std::string& aNet )
{
    std::string out;

    for( char c : aNet )
    {
        if( c == '{' || c == '}' || ( c == '/' && out.empty() ) )
            continue;

        if( c >= 'A' && c <= 'Z' )
            c = static_cast<char>( c - 'A' + 'a' );

        out += std::strchr( "%(),[]<>~ ", c ) && c ? '_' : c;
    }

    return out;
}


inline bool SameNet( const std::string& aOne, const std::string& aOther )
{
    return PlainNet( aOne ) == PlainNet( aOther );
}


/// Masa: es la referencia, así que medirla siempre da 0 V.
inline bool IsGroundNet( const std::string& aNet )
{
    const std::string net = PlainNet( aNet );
    return net == "0" || net == "gnd" || net == "gnda" || net == "gndd";
}


/// Punto de un cable más cercano a donde está el ratón, y a qué distancia queda.
struct SEGMENT_HIT
{
    double x = 0.0;
    double y = 0.0;
    double distance = 0.0;
};


inline SEGMENT_HIT NearestOnSegment( double aX, double aY, double aX0, double aY0, double aX1,
                                     double aY1 )
{
    const double dx = aX1 - aX0, dy = aY1 - aY0;
    const double length2 = dx * dx + dy * dy;
    const double t = length2 > 0
                             ? std::clamp( ( ( aX - aX0 ) * dx + ( aY - aY0 ) * dy ) / length2, 0.0, 1.0 )
                             : 0.0;
    const double x = aX0 + t * dx, y = aY0 + t * dy;
    return { x, y, std::hypot( aX - x, aY - y ) };
}


/// El dibujo de una pieza con partes que se mueven, en milímetros y con la Y hacia arriba.
struct PART_DRAWING
{
    using POINT = std::pair<double, double>;

    struct STROKE
    {
        std::vector<POINT> from;
        std::vector<POINT> to;           ///< vacío: no se mueve
        double             width = 0.0;  ///< 0: el grosor normal
        bool               pin = false;

        /// Los puntos a mitad de camino: 0 como está dibujado, 1 en la otra posición.
        std::vector<POINT> At( double aTravel ) const
        {
            std::vector<POINT> out = from;

            for( size_t i = 0; i < out.size() && i < to.size(); ++i )
            {
                out[i].first += ( to[i].first - from[i].first ) * aTravel;
                out[i].second += ( to[i].second - from[i].second ) * aTravel;
            }

            return out;
        }
    };

    struct CIRCLE
    {
        POINT  center;
        double radius = 0.0;
        double width = 0.0;
    };

    std::vector<STROKE> strokes;
    std::vector<CIRCLE> circles;
    bool                filled = false;  ///< el cuerpo tiene fondo de color
};


/// Un interruptor, pulsador o relé de la simulación viva, para verlo moverse en el esquema.
struct SIM_SWITCH
{
    std::string ref;
    bool        closed = false;
    bool        momentary = false; ///< pulsador
    bool        rest = false;      ///< cómo está dibujado: true si suelto ya conduce
    bool        relay = false;     ///< lo mueve su bobina, no el ratón
    std::map<int, PART_DRAWING> units{}; ///< su dibujo, por unidad del símbolo

    /// Si la pieza está en su otra posición: apretada, cambiada o atraída.
    bool Moved() const { return closed != rest; }
};


/// Las piezas que se quemaron en la simulación viva y hace cuánto, para animar la explosión.
class BLASTS
{
public:
    static constexpr double FLASH_S = 0.22; ///< fogonazo
    static constexpr double SPARK_S = 0.8;  ///< chispas
    static constexpr double LAST_S = 3.0;   ///< humo; después queda la marca

    /// Las quemadas ahora. Las que ya estaban no vuelven a explotar.
    void Set( const std::vector<std::string>& aRefs, double aWall )
    {
        std::map<std::string, double> since;

        for( const std::string& ref : aRefs )
        {
            const auto it = m_since.find( ref );
            since[ref] = it == m_since.end() ? aWall : it->second;
        }

        m_since = std::move( since );
    }

    const std::map<std::string, double>& All() const { return m_since; }

    bool Moving( double aWall ) const
    {
        return std::any_of( m_since.begin(), m_since.end(),
                            [aWall]( const auto& b ) { return aWall - b.second < LAST_S; } );
    }

private:
    std::map<std::string, double> m_since;
};


/// La palanca de cada pieza va y viene en unas centésimas de segundo, no de golpe.
class CONTACT_TRAVEL
{
public:
    static constexpr double TRAVEL_S = 0.11;

    /// Hacia dónde va; la primera vez aparece ya en su sitio.
    void Send( const std::string& aRef, bool aMoved, double aWall )
    {
        const double goal = aMoved ? 1.0 : 0.0;
        auto         it = m_moves.find( aRef );

        if( it == m_moves.end() )
            m_moves[aRef] = { goal, goal, aWall - TRAVEL_S };
        else if( it->second.goal != goal )
            it->second = { At( aRef, aWall ), goal, aWall };
    }

    /// 0: como está dibujada; 1: en la otra posición.
    double At( const std::string& aRef, double aWall ) const
    {
        auto it = m_moves.find( aRef );

        if( it == m_moves.end() )
            return 0.0;

        const double t = std::clamp( ( aWall - it->second.since ) / TRAVEL_S, 0.0, 1.0 );
        const double eased = t * t * ( 3.0 - 2.0 * t );
        return it->second.from + ( it->second.goal - it->second.from ) * eased;
    }

    bool Moving( double aWall ) const
    {
        return std::any_of( m_moves.begin(), m_moves.end(),
                            [aWall]( const auto& m )
                            {
                                return m.second.from != m.second.goal
                                       && aWall - m.second.since < TRAVEL_S;
                            } );
    }

    void Clear() { m_moves.clear(); }

private:
    struct MOVE
    {
        double from = 0.0;
        double goal = 0.0;
        double since = 0.0;
    };

    std::map<std::string, MOVE> m_moves;
};


/**
 * El dedo sobre un interruptor. Un clic lo cambia y así se queda. Un pulsador que se
 * mantiene apretado vuelve a su sitio al soltarlo, como el de verdad.
 */
class SWITCH_FINGER
{
public:
    static constexpr double HOLD_S = 0.35; ///< desde aquí ya no es un clic

    /// Aprieta; devuelve cómo queda el contacto.
    bool Press( const SIM_SWITCH& aSwitch, double aWall )
    {
        m_ref = aSwitch.ref;
        m_momentary = aSwitch.momentary;
        m_before = aSwitch.closed;
        m_wall = aWall;
        return !aSwitch.closed;
    }

    /// Suelta; true si hay que devolver el contacto a Before().
    bool Release( double aWall )
    {
        const bool back = !m_ref.empty() && m_momentary && aWall - m_wall >= HOLD_S;
        m_ref.clear();
        return back;
    }

    bool               Down() const { return !m_ref.empty(); }
    bool               Before() const { return m_before; }
    const std::string& Ref() const { return m_ref; }

private:
    std::string m_ref;
    bool        m_momentary = false;
    bool        m_before = false;
    double      m_wall = 0.0;
};


/// Las sondas que puso la persona. Nunca hay dos midiendo lo mismo.
class PROBE_SET
{
public:
    const std::vector<SIM_PROBE>& All() const { return m_probes; }
    std::vector<SIM_PROBE>&       All() { return m_probes; }

    int Find( const SIM_PROBE& aProbe ) const
    {
        for( size_t i = 0; i < m_probes.size(); ++i )
        {
            if( m_probes[i].Current() == aProbe.Current() && SameNet( m_probes[i].net, aProbe.net ) )
                return static_cast<int>( i );
        }

        return -1;
    }

    /// Pone una sonda nueva (aIndex -1) o cambia de sitio la aIndex.
    void Put( int aIndex, SIM_PROBE aProbe )
    {
        const int same = Find( aProbe );

        if( aIndex < 0 || aIndex >= static_cast<int>( m_probes.size() ) )
        {
            if( same < 0 )
                m_probes.push_back( std::move( aProbe ) );
            else
                m_probes[same] = std::move( aProbe );

            return;
        }

        m_probes[aIndex] = std::move( aProbe );

        if( same >= 0 && same != aIndex )
            m_probes.erase( m_probes.begin() + same );
    }

    void Remove( int aIndex )
    {
        if( aIndex >= 0 && aIndex < static_cast<int>( m_probes.size() ) )
            m_probes.erase( m_probes.begin() + aIndex );
    }

    /// Hay sondas puestas y ninguna se dibuja.
    bool AllHidden() const
    {
        return !m_probes.empty()
               && std::all_of( m_probes.begin(), m_probes.end(),
                               []( const SIM_PROBE& p ) { return p.hidden; } );
    }

    /// Como las pide el motor: «/out» o «i(R1)».
    std::vector<std::string> Requests() const
    {
        std::vector<std::string> out;

        for( const SIM_PROBE& p : m_probes )
            out.push_back( p.Current() ? "i(" + p.net + ")" : p.net );

        return out;
    }

private:
    std::vector<SIM_PROBE> m_probes;
};


/// Lo que devuelve la orden «simulate» del motor.
struct SIM_RESULT
{
    std::string              kind;       ///< tran, op o ac
    std::string              analysis;   ///< la línea de SPICE que se corrió
    std::string              title;
    std::string              bench;      ///< banco .sim.json usado, si hubo
    std::string              xName;
    std::string              xUnit;
    bool                     xLog = false;
    std::vector<SIM_TRACE>   traces;
    std::vector<SIM_VALUE>   values;
    std::vector<std::string> nets;       ///< redes que se pueden sondear
    std::vector<std::string> currents;   ///< de esas, las que son corriente de una pieza
    std::vector<std::string> missing;    ///< sondas pedidas que no existen

    /// La curva de una sonda; -1 si todavía no hay.
    int TraceOf( const SIM_PROBE& aProbe ) const
    {
        for( size_t i = 0; i < traces.size(); ++i )
        {
            const bool current = traces[i].unit == "A"
                                 || std::find( currents.begin(), currents.end(), traces[i].name )
                                            != currents.end();

            if( current == aProbe.Current() && SameNet( traces[i].name, aProbe.net ) )
                return static_cast<int>( i );
        }

        return -1;
    }

    bool Empty() const { return traces.empty() && values.empty(); }
};


/**
 * Escribe un valor con prefijo del SI y coma decimal: 0.00125 s → «1,25 ms».
 * Los decibelios y los grados van sin prefijo.
 */
inline std::string FormatEng( double aValue, const std::string& aUnit, int aDigits = 3 )
{
    const std::string sep = aUnit.empty() ? "" : " ";

    if( !std::isfinite( aValue ) )
        return "—";

    auto trim = []( std::string aText )
    {
        if( aText.find( '.' ) != std::string::npos )
        {
            while( !aText.empty() && aText.back() == '0' )
                aText.pop_back();

            if( !aText.empty() && aText.back() == '.' )
                aText.pop_back();
        }

        for( char& c : aText )
        {
            if( c == '.' )
                c = ',';
        }

        if( aText == "-0" )
            aText = "0";

        return aText;
    };

    auto fixed = [&]( double aNumber, int aDecimals )
    {
        char buf[64];
        std::snprintf( buf, sizeof( buf ), "%.*f", std::max( 0, aDecimals ), aNumber );
        return trim( buf );
    };

    if( aUnit == "dB" || aUnit == "°" )
        return fixed( aValue, std::abs( aValue ) >= 100 ? 0 : 1 ) + sep + aUnit;

    // Lo que queda por debajo de 1 f es ruido numérico de ngspice.
    if( std::abs( aValue ) < 1e-15 )
        return "0" + sep + aUnit;

    static const char* prefixes[] = { "f", "p", "n", "µ", "m", "", "k", "M", "G", "T" };
    int exp3 = static_cast<int>( std::floor( std::log10( std::abs( aValue ) ) / 3.0 ) );
    exp3 = std::clamp( exp3, -5, 4 );

    double mantissa = aValue / std::pow( 10.0, 3 * exp3 );
    int    decimals = aDigits - 1 - static_cast<int>( std::floor( std::log10( std::abs( mantissa ) ) ) );

    // 999,96 redondea a 1000: pasa al prefijo siguiente.
    char probe[64];
    std::snprintf( probe, sizeof( probe ), "%.*f", std::max( 0, decimals ), std::abs( mantissa ) );

    if( std::atof( probe ) >= 1000.0 && exp3 < 4 )
    {
        ++exp3;
        mantissa /= 1000.0;
        decimals = aDigits - 1;
    }

    return fixed( mantissa, decimals ) + sep + prefixes[exp3 + 5] + aUnit;
}


/// Marcas «redondas» (1, 2 o 5 por potencia de diez) entre aLo y aHi.
inline std::vector<double> NiceTicks( double aLo, double aHi, int aMaxTicks )
{
    std::vector<double> ticks;

    if( !std::isfinite( aLo ) || !std::isfinite( aHi ) || aHi <= aLo || aMaxTicks < 1 )
        return ticks;

    const double raw = ( aHi - aLo ) / aMaxTicks;
    const double mag = std::pow( 10.0, std::floor( std::log10( raw ) ) );
    const double res = raw / mag;
    const double step = ( res <= 1.0 ? 1.0 : res <= 2.0 ? 2.0 : res <= 5.0 ? 5.0 : 10.0 ) * mag;

    for( double v = std::ceil( aLo / step - 1e-9 ) * step; v <= aHi + step * 1e-9; v += step )
        ticks.push_back( std::abs( v ) < step * 1e-9 ? 0.0 : v );

    return ticks;
}


/// Décadas (1, 10, 100...) dentro de un eje logarítmico.
inline std::vector<double> LogTicks( double aLo, double aHi )
{
    std::vector<double> ticks;

    if( !( aLo > 0 ) || !( aHi > aLo ) )
        return ticks;

    for( double d = std::pow( 10.0, std::ceil( std::log10( aLo ) - 1e-9 ) ); d <= aHi * ( 1 + 1e-9 );
         d *= 10.0 )
    {
        ticks.push_back( d );
    }

    return ticks;
}


struct PLOT_RANGE
{
    double lo = 0.0;
    double hi = 1.0;
};


/// Rango del eje Y con un poco de aire; una línea plana queda en el centro.
inline PLOT_RANGE PadRange( double aMin, double aMax )
{
    if( !std::isfinite( aMin ) || !std::isfinite( aMax ) || aMin > aMax )
        return { -1.0, 1.0 };

    const double span = aMax - aMin;

    if( span <= 1e-12 * std::max( 1.0, std::abs( aMax ) ) )
    {
        const double c = ( aMin + aMax ) / 2.0;
        const double half = c == 0.0 ? 1.0 : std::abs( c ) * 0.1;
        return { c - half, c + half };
    }

    return { aMin - span * 0.08, aMax + span * 0.08 };
}


/**
 * No amplía el ruido: con todo a 0 V, los microvoltios de fuga llenaban la pantalla como si
 * hubiera señal. El eje abarca al menos el 2 % del pico guardado, y 1 mV si se miden voltios.
 */
inline std::pair<double, double> NoiseFloor( double aMin, double aMax, double aPeak,
                                             const std::string& aUnit )
{
    const double least = std::max( 0.02 * aPeak, aUnit == "V" ? 1e-3 : 0.0 );

    if( !( aMax - aMin < least ) )
        return { aMin, aMax };

    // Cerca de cero el cero se queda en su sitio; lejos, la señal queda en el centro.
    if( aMin >= 0.0 && aMax <= least )
        return { 0.0, least };

    if( aMax <= 0.0 && aMin >= -least )
        return { -least, 0.0 };

    const double c = ( aMin + aMax ) / 2.0;
    return { c - least / 2.0, c + least / 2.0 };
}


/// Valor de una curva en aX, interpolando entre los puntos vecinos.
inline double InterpolateAt( const std::vector<double>& aX, const std::vector<double>& aY, double aAt )
{
    const size_t n = std::min( aX.size(), aY.size() );

    if( n == 0 )
        return std::nan( "" );

    if( aAt <= aX.front() )
        return aY.front();

    if( aAt >= aX[n - 1] )
        return aY[n - 1];

    auto   it = std::upper_bound( aX.begin(), aX.begin() + n, aAt );
    size_t i = static_cast<size_t>( it - aX.begin() );
    double x0 = aX[i - 1], x1 = aX[i];
    double t = x1 > x0 ? ( aAt - x0 ) / ( x1 - x0 ) : 0.0;
    return aY[i - 1] + ( aY[i] - aY[i - 1] ) * t;
}


/// Una medida escrita por la persona: «2,2k», «10 kHz», «500m», «3.3 V». NaN si no se entiende.
inline double ParseEng( const std::string& aText )
{
    std::string text;

    for( char c : aText )
    {
        if( c != ' ' )
            text += c == ',' ? '.' : c;
    }

    // El prefijo mega se escribe M; en SPICE «m» es mili y aquí también.
    static const std::pair<const char*, double> prefixes[] = {
        { "meg", 1e6 }, { "Meg", 1e6 }, { "MEG", 1e6 }, { "\xC2\xB5", 1e-6 }, { "\xCE\xBC", 1e-6 },
        { "p", 1e-12 }, { "n", 1e-9 },  { "u", 1e-6 },  { "m", 1e-3 },         { "k", 1e3 },
        { "K", 1e3 },   { "M", 1e6 },   { "G", 1e9 },
    };

    size_t i = 0;
    bool   negative = false;
    double value = 0.0;
    double place = 0.0;
    int    digits = 0;

    if( i < text.size() && ( text[i] == '-' || text[i] == '+' ) )
        negative = text[i++] == '-';

    // A mano: strtod depende del idioma del sistema.
    for( ; i < text.size() && ( ( text[i] >= '0' && text[i] <= '9' ) || text[i] == '.' ); ++i )
    {
        if( text[i] == '.' )
        {
            if( place > 0.0 )
                return std::nan( "" );

            place = 1.0;
            continue;
        }

        ++digits;
        value = value * 10.0 + ( text[i] - '0' );
        place *= 10.0;
    }

    if( !digits )
        return std::nan( "" );

    if( place > 0.0 )
        value /= place;

    std::string rest = text.substr( i );

    for( const auto& [name, factor] : prefixes )
    {
        if( rest.rfind( name, 0 ) == 0 )
        {
            value *= factor;
            rest.erase( 0, std::string( name ).size() );
            break;
        }
    }

    if( !rest.empty() && rest != "Hz" && rest != "hz" && rest != "V" && rest != "v" && rest != "s"
        && rest != "A" )
    {
        return std::nan( "" );
    }

    return negative ? -value : value;
}


/// Como InterpolateAt, pero antes de que empiece la curva no hay valor (NaN).
inline double SampleAt( const std::vector<double>& aX, const std::vector<double>& aY, double aAt )
{
    return aX.empty() || aAt < aX.front() ? std::nan( "" ) : InterpolateAt( aX, aY, aAt );
}


/// Los índices [primero, último) de lo que cae entre aFrom y aTo, con un punto de más por cada
/// lado para que la línea llegue al borde. aX va en orden.
inline std::pair<size_t, size_t> VisibleSpan( const std::vector<double>& aX, double aFrom,
                                              double aTo )
{
    const size_t first = std::lower_bound( aX.begin(), aX.end(), aFrom ) - aX.begin();
    const size_t last = std::upper_bound( aX.begin(), aX.end(), aTo ) - aX.begin();
    return { first > 0 ? first - 1 : 0, std::min( aX.size(), last + 1 ) };
}


/// Qué trozo de la señal viva se mira: el presente o un momento anterior.
class HISTORY_VIEW
{
public:
    bool   Active() const { return std::isfinite( m_right ); }
    void   Clear() { m_right = std::nan( "" ); }

    /// El borde derecho de la pantalla.
    double Right( double aNow ) const { return Active() ? m_right : aNow; }

    /// Lleva el borde derecho a aRight, sin pasar de lo guardado (desde aOldest); al llegar al
    /// presente vuelve a seguirlo.
    void MoveTo( double aRight, double aOldest, double aSpan, double aNow )
    {
        m_right = std::max( aRight, aOldest + aSpan );

        if( !std::isfinite( m_right ) || m_right >= aNow )
            Clear();
    }

private:
    double m_right = std::nan( "" );
};


/// Los puntos que hace falta dibujar en aColumns columnas: de cada una, el mínimo y el máximo.
inline std::vector<size_t> PlotPoints( const std::vector<double>& aX, const std::vector<double>& aY,
                                       double aFrom, double aTo, int aColumns )
{
    std::vector<size_t> out;
    const size_t        n = std::min( aX.size(), aY.size() );

    if( n == 0 || !( aTo > aFrom ) || aColumns < 1 )
        return out;

    auto [first, last] = VisibleSpan( aX, aFrom, aTo );
    last = std::min( n, last );

    if( last - first <= static_cast<size_t>( 2 * aColumns ) )
    {
        for( size_t i = first; i < last; ++i )
            out.push_back( i );

        return out;
    }

    for( size_t i = first; i < last; )
    {
        const double column = std::floor( ( aX[i] - aFrom ) / ( aTo - aFrom ) * aColumns );
        size_t       lo = i, hi = i;

        for( ; i < last && std::floor( ( aX[i] - aFrom ) / ( aTo - aFrom ) * aColumns ) == column; ++i )
        {
            if( aY[i] < aY[lo] )
                lo = i;

            if( aY[i] > aY[hi] )
                hi = i;
        }

        out.push_back( std::min( lo, hi ) );

        if( lo != hi )
            out.push_back( std::max( lo, hi ) );
    }

    return out;
}


/**
 * El rango vertical de una señal que se mueve: crece en cuanto hace falta y solo encoge si la
 * señal se queda muy por debajo, para que la pantalla no tiemble.
 */
inline PLOT_RANGE SteadyRange( const PLOT_RANGE& aBefore, double aMin, double aMax )
{
    const bool   fits = aMin >= aBefore.lo && aMax <= aBefore.hi;
    const double span = aBefore.hi - aBefore.lo;

    if( fits && aMax - aMin >= 0.5 * span )
        return aBefore;

    return PadRange( aMin, aMax );
}


/**
 * El presente de la pantalla viva. Los datos llegan a tandas; este reloj avanza sin saltos
 * entre una y otra, un poco por detrás de lo último, al ritmo al que de verdad se calcula.
 */
class LIVE_CLOCK
{
public:
    /// Ritmo que se pide: segundos de señal por segundo de reloj.
    void SetRate( double aRate )
    {
        if( aRate == m_asked )
            return;

        m_asked = m_rate = aRate;
        m_markWall = -1.0;
    }

    void SetPaused( bool aPaused )
    {
        m_paused = aPaused;
        m_markWall = -1.0;
    }

    /// Llegó señal hasta aLatest.
    void Push( double aLatest, double aWall )
    {
        if( aLatest < m_latest )
            m_shown = aLatest; // empezó otra simulación

        m_latest = aLatest;

        if( m_markWall < 0.0 || aLatest < m_mark )
        {
            m_markWall = aWall;
            m_mark = aLatest;
        }
        else if( aWall - m_markWall >= 0.3 )
        {
            const double measured = ( aLatest - m_mark ) / ( aWall - m_markWall );

            if( measured > 0.0 )
                m_rate = 0.5 * m_rate + 0.5 * measured;

            m_markWall = aWall;
            m_mark = aLatest;
        }
    }

    /// Hasta dónde se enseña la señal en este instante; nunca retrocede ni adelanta a los datos.
    double At( double aWall )
    {
        const double dt = m_wall < 0.0 ? 0.0 : std::clamp( aWall - m_wall, 0.0, 0.1 );
        m_wall = aWall;

        if( m_paused || m_rate <= 0.0 )
            return m_shown = m_latest;

        const double behind = m_latest - DELAY_S * m_rate - m_shown;

        if( behind > 0.6 * m_rate )
            m_shown = m_latest - DELAY_S * m_rate; // muy atrás: al presente
        else
            m_shown += m_rate * dt * ( 1.0 + std::clamp( behind / m_rate * 2.0, -0.4, 0.4 ) );

        return m_shown = std::min( m_shown, m_latest );
    }

private:
    static constexpr double DELAY_S = 0.15; ///< margen para que nunca falte señal

    double m_asked = 0.0;
    double m_rate = 0.0;
    double m_latest = 0.0;
    double m_shown = 0.0;
    double m_wall = -1.0;
    double m_mark = 0.0;
    double m_markWall = -1.0;
    bool   m_paused = false;
};


/// Lecturas de una curva: lo que mostraría un multímetro y un frecuencímetro.
struct TRACE_STATS
{
    double min = 0.0;
    double max = 0.0;
    double mean = 0.0;   ///< media en el tiempo (CC)
    double rms = 0.0;    ///< valor eficaz
    double freq = 0.0;   ///< 0 si la señal no se repite
};


inline TRACE_STATS ComputeStats( const std::vector<double>& aX, const std::vector<double>& aY )
{
    TRACE_STATS  s;
    const size_t n = std::min( aX.size(), aY.size() );

    if( n == 0 )
        return s;

    s.min = *std::min_element( aY.begin(), aY.begin() + n );
    s.max = *std::max_element( aY.begin(), aY.begin() + n );

    const double duration = aX[n - 1] - aX[0];

    if( n == 1 || duration <= 0 )
    {
        s.mean = aY[0];
        s.rms = std::abs( aY[0] );
        return s;
    }

    double area = 0.0, area2 = 0.0;

    for( size_t i = 1; i < n; ++i )
    {
        const double dt = aX[i] - aX[i - 1];
        area += dt * ( aY[i] + aY[i - 1] ) / 2.0;
        area2 += dt * ( aY[i] * aY[i] + aY[i - 1] * aY[i - 1] ) / 2.0;
    }

    s.mean = area / duration;
    s.rms = std::sqrt( std::max( 0.0, area2 / duration ) );

    // Frecuencia: subidas por el nivel medio con un poco de histéresis.
    const double amplitude = s.max - s.min;

    if( amplitude <= 1e-9 * std::max( 1.0, std::abs( s.max ) ) )
        return s;

    const double mid = ( s.max + s.min ) / 2.0;
    const double low = mid - amplitude * 0.1;
    const double high = mid + amplitude * 0.1;
    bool         armed = aY[0] < low;
    double       first = 0.0, last = 0.0;
    int          rises = 0;

    for( size_t i = 1; i < n; ++i )
    {
        if( aY[i] < low )
        {
            armed = true;
        }
        else if( armed && aY[i] >= high )
        {
            armed = false;
            const double t = aX[i];
            first = rises == 0 ? t : first;
            last = t;
            ++rises;
        }
    }

    if( rises >= 2 && last > first )
        s.freq = ( rises - 1 ) / ( last - first );

    return s;
}

// ------------------------------------------------------------- componentes

/// Una pieza encontrada en las bibliotecas del usuario (respuesta «components»).
struct COMPONENT_HIT
{
    std::string libId;
    std::string lib;
    std::string name;
    std::string value;
    std::string description;
    std::string footprint;
    std::string fpFilters;   ///< los filtros de huella del símbolo, separados por espacios
    std::string datasheet;
    std::string source;   ///< "kicad", "extensión", "tuya" o "proyecto"
    std::string sim;      ///< "simbolo", "ia" o vacío
};


/// Lo que se lee en la fila «Huella» de la ficha: la huella fija, o qué huellas
/// acepta el símbolo cuando la deja libre (como hacen casi todos los de KiCad).
inline std::string FootprintSummary( const std::string& aFootprint,
                                     const std::string& aFilters )
{
    if( !aFootprint.empty() )
        return aFootprint;

    std::vector<std::string> filters;
    std::string              word;

    for( char c : aFilters + " " )
    {
        if( c == ' ' || c == '\t' )
        {
            if( !word.empty() )
                filters.push_back( word );

            word.clear();
        }
        else
        {
            word += c;
        }
    }

    if( filters.empty() )
        return "Sin huella: la eliges al asignar huellas";

    std::string out = "Libre; acepta ";
    const size_t shown = std::min<size_t>( filters.size(), 4 );

    for( size_t i = 0; i < shown; ++i )
        out += ( i ? ", " : "" ) + filters[i];

    if( filters.size() > shown )
        out += " y " + std::to_string( filters.size() - shown ) + " más";

    return out;
}


/// Color del punto de cada resultado según de dónde viene la biblioteca.
inline COLOR_RGB SourceColour( const std::string& aSource )
{
    if( aSource == "proyecto" )
        return Hex( 0xFFD23F );

    if( aSource == "tuya" )
        return Hex( 0x3DDC84 );

    if( aSource == "extensión" )
        return Hex( 0xC792EA );

    return Hex( 0x5AA9FF );
}


/// De dónde viene la biblioteca, dicho para la ficha.
inline std::string SourceName( const std::string& aSource )
{
    if( aSource == "proyecto" )
        return "biblioteca de este proyecto";

    if( aSource == "tuya" )
        return "biblioteca tuya";

    if( aSource == "extensión" )
        return "biblioteca de una extensión";

    return "biblioteca oficial de KiCad";
}


/// Si la pieza ya se puede simular, en palabras.
inline std::string SimStatusText( const std::string& aSim )
{
    if( aSim == "simbolo" )
        return "Se simula con el modelo que trae el símbolo";

    if( aSim == "ia" )
        return "Se simula con un modelo creado desde su datasheet";

    return "Su modelo se prepara solo al simular";
}


/// Lo que se escribe en el buscador de símbolos, en inglés: así están las bibliotecas de KiCad. Vale con el principio
/// de la palabra, porque se busca mientras se escribe.
inline std::string EnglishQuery( const std::string& aQuery )
{
    static const std::vector<std::pair<std::string, std::string>> words = {
        { "diodo", "diode" }, { "resistencia", "resistor" }, { "condensador", "capacitor" }, { "bobina", "inductor" },
        { "conector", "connector" }, { "regulador", "regulator" }, { "cristal", "crystal" }, { "oscilador", "oscillator" },
        { "interruptor", "switch" }, { "pulsador", "push button" }, { "boton", "button" }, { "fusible", "fuse" }, { "rele", "relay" },
        { "transformador", "transformer" }, { "amplificador", "amplifier" }, { "operacional", "operational" },
        { "microcontrolador", "microcontroller" }, { "memoria", "memory" }, { "proteccion", "protection" }, { "puente", "bridge" },
        { "rectificador", "rectifier" }, { "zumbador", "buzzer" }, { "altavoz", "speaker" }, { "bateria", "battery" },
        { "pantalla", "display" }, { "antena", "antenna" }, { "ferrita", "ferrite" }, { "convertidor", "converter" },
        { "temperatura", "temperature" }, { "corriente", "current" }, { "voltaje", "voltage" }, { "tension", "voltage" },
        { "canal", "channel" }, { "potenciometro", "potentiometer" }, { "comparador", "comparator" }, { "polarizado", "polarized" },
        { "negativo", "negative" }, { "positivo", "positive" }, { "ajustable", "adjustable" }, { "doble", "dual" } };
    static const std::vector<std::pair<std::string, std::string>> accents = {
        { "á", "a" }, { "é", "e" }, { "í", "i" }, { "ó", "o" }, { "ú", "u" }, { "Á", "a" }, { "É", "e" }, { "Í", "i" }, { "Ó", "o" }, { "Ú", "u" } };

    std::string text = aQuery, out, word;

    for( const auto& [from, to] : accents )
    {
        for( size_t at = text.find( from ); at != std::string::npos; at = text.find( from ) )
            text.replace( at, from.size(), to );
    }

    for( char c : text + " " )
    {
        if( c != ' ' )
        {
            word += c;
            continue;
        }

        std::string low;

        for( char w : word )
            low += w >= 'A' && w <= 'Z' ? static_cast<char>( w + 32 ) : w;

        // El plural también, y lo que solo une dos palabras sobra.
        const std::string one = low.size() > 4 && low.ends_with( "es" ) ? low.substr( 0, low.size() - 2 )
                                : low.size() > 4 && low.back() == 's' ? low.substr( 0, low.size() - 1 ) : low;

        if( low != "de" && low != "del" && low != "para" && low != "con" )
        {
            for( const auto& [spanish, english] : words )
            {
                if( one.size() >= 4 && spanish.starts_with( one ) && !english.starts_with( one ) )
                {
                    word = english;
                    break;
                }
            }

            if( !word.empty() )
                out += ( out.empty() ? "" : " " ) + word;
        }

        word.clear();
    }

    return out;
}


/// Una categoría de la ventana de colocar símbolos: las bibliotecas donde está («X*», las que empiezan así) y las piezas
/// sueltas de Device («Device:R» vale para R y R_US).
struct PART_KIND
{
    std::string              label;
    std::vector<std::string> where;
};


inline const std::vector<PART_KIND>& PartKinds()
{
    static const std::vector<PART_KIND> kinds = {
        { "Resistencias", { "Device:R", "Device:RV", "Device:Thermistor", "Device:Varistor", "Potentiometer*" } },
        { "Condensadores", { "Device:C" } },
        { "Bobinas", { "Device:L", "Device:FerriteBead", "Inductor*", "Transformer*" } },
        { "Diodos", { "Device:D", "Diode*" } },
        { "LED", { "Device:LED", "LED*" } },
        { "Transistores", { "Device:Q", "Transistor*" } },
        { "Reguladores", { "Regulator*", "Converter*", "Reference*", "Battery*" } },
        { "Amplificadores", { "Amplifier*", "Comparator*" } },
        { "Microcontroladores", { "MCU*", "RF_Module*", "CPU*" } },
        { "Conectores", { "Connector*" } },
        { "Sensores", { "Sensor*" } },
        { "Motores y relés", { "Motor*", "Driver*", "Relay*" } },
        { "Botones", { "Switch*" } },
        { "Comunicación", { "Interface*", "RF*" } } };
    return kinds;
}


inline bool InPartKind( const PART_KIND& aKind, const std::string& aLib, const std::string& aName )
{
    for( const std::string& where : aKind.where )
    {
        if( where.back() == '*' )
        {
            if( aLib.starts_with( where.substr( 0, where.size() - 1 ) ) )
                return true;
        }
        else if( const std::string full = aLib + ":" + aName; full == where || full.starts_with( where + "_" ) )
        {
            return true;
        }
    }

    return false;
}


/// Enlace que se puede abrir en el navegador (KiCad pone «~» cuando no hay).
inline bool IsWebLink( const std::string& aText )
{
    return aText.rfind( "https://", 0 ) == 0 || aText.rfind( "http://", 0 ) == 0;
}


/// 22937 → "22.937", como se escriben los miles en español.
inline std::string GroupThousands( long long aValue )
{
    std::string digits = std::to_string( aValue < 0 ? -aValue : aValue );
    std::string out;

    for( size_t i = 0; i < digits.size(); ++i )
    {
        if( i > 0 && ( digits.size() - i ) % 3 == 0 )
            out += '.';

        out += digits[i];
    }

    return aValue < 0 ? "-" + out : out;
}


/// Texto que se deja escrito en el chat al pulsar «Preguntar a la IA».
inline std::string AskAboutPart( const COMPONENT_HIT& aHit )
{
    std::string text = "Sobre la pieza " + aHit.libId;

    if( !aHit.description.empty() )
        text += " (" + aHit.description + ")";

    return text + ": ";
}


// ------------------------------------------------------------------- fabricación

/// Estado de stock de una línea de la BOM tal como lo da el motor.
inline std::string StockStatusText( const std::string& aStatus )
{
    if( aStatus == "ok" )
        return "En stock";
    if( aStatus == "poco" )
        return "No alcanza el stock";
    if( aStatus == "agotado" )
        return "Agotado";
    if( aStatus == "sin_numero" )
        return "Sin número de LCSC";
    if( aStatus == "numero_invalido" )
        return "Número de LCSC no válido";
    if( aStatus == "no_encontrado" )
        return "No está en el catálogo";
    if( aStatus == "desconocido" )
        return "Sin dato de stock";
    return "Stock sin revisar";
}


/// Color del punto: verde si se puede montar, ámbar si hay que mirarlo, rojo si
/// así no se puede pedir, gris si aún no se revisó.
inline COLOR_RGB StockStatusColour( const std::string& aStatus )
{
    if( aStatus == "ok" )
        return COLOR_RGB{ 0x3f, 0xb9, 0x50 };
    if( aStatus == "poco" || aStatus == "desconocido" )
        return COLOR_RGB{ 0xe3, 0xa0, 0x08 };
    if( aStatus.empty() )
        return COLOR_RGB{ 0x6e, 0x76, 0x81 };
    return COLOR_RGB{ 0xf8, 0x51, 0x49 };
}


/// "básica", "preferida" o "extendida": JLCPCB cobra montaje aparte por cada
/// pieza extendida distinta.
inline std::string LibraryTypeText( const std::string& aType )
{
    if( aType == "basic" )
        return "básica";
    if( aType == "preferred" )
        return "preferida";
    if( aType == "extended" )
        return "extendida (JLCPCB cobra su carga en la máquina)";
    return "";
}


/// Precio en dólares con coma decimal: 0,0052 USD.
inline std::string FormatUsd( double aValue, int aDecimals = 2 )
{
    char buf[48];
    std::snprintf( buf, sizeof( buf ), "%.*f", aDecimals, aValue );
    std::string text = buf;

    if( size_t dot = text.find( '.' ); dot != std::string::npos )
    {
        std::string whole = text.substr( 0, dot );
        bool        negative = !whole.empty() && whole[0] == '-';
        long long   number = std::atoll( negative ? whole.c_str() + 1 : whole.c_str() );
        text = ( negative ? "-" : "" ) + GroupThousands( number ) + "," + text.substr( dot + 1 );
    }

    return text + " USD";
}


/// Las referencias de una línea, cortas: "R1, R2, R3 y 4 más".
inline std::string JoinDesignators( const std::vector<std::string>& aRefs, size_t aShown = 4 )
{
    std::string out;
    const size_t shown = std::min( aShown, aRefs.size() );

    for( size_t i = 0; i < shown; ++i )
        out += ( i ? ", " : "" ) + aRefs[i];

    if( aRefs.size() > shown )
        out += " y " + std::to_string( aRefs.size() - shown ) + " más";

    return out;
}


/// Lo que queda escrito en el chat al pedirle a la IA un sustituto revisado.
inline std::string AskForSubstitute( const std::vector<std::string>& aRefs,
                                     const std::string& aPart, const std::string& aValue )
{
    std::string text = "Busca un sustituto para " + JoinDesignators( aRefs, 8 );

    if( !aValue.empty() )
        text += " (" + aValue + ")";

    if( !aPart.empty() )
        text += ", que hoy usa " + aPart;

    return text + ". Compara los datasheets y déjame la propuesta en Fabricación.";
}


/// Lo que queda escrito en el chat al elegir un candidato que necesita revisar datasheets.
inline std::string AskToReviewSubstitute( const std::vector<std::string>& aRefs,
                                          const std::string& aPart, const std::string& aValue,
                                          const std::string& aCandidate,
                                          const std::string& aCandidateMfr )
{
    std::string text = "Compara los datasheets de " + aPart;

    if( !aValue.empty() )
        text += " (" + aValue + ")";

    text += " y " + aCandidate;

    if( !aCandidateMfr.empty() )
        text += " (" + aCandidateMfr + ")";

    return text + " para " + JoinDesignators( aRefs, 8 )
           + ". Si son equivalentes, déjame la propuesta en Fabricación.";
}


// ------------------------------------------------------------------ firmware

/// Estado de un pin al terminar la corrida: «1 (alto)», «0 (bajo)», «PWM 1 kHz · 50 %».
/// aLevel: 1, 0 o -1 si el firmware nunca lo movió.
inline std::string PinStateText( int aLevel, double aPwmHz = 0.0, double aDuty = 0.0 )
{
    if( aPwmHz > 0.0 )
    {
        const long duty = std::lround( aDuty * 100.0 );
        return "PWM " + FormatEng( aPwmHz, "Hz" ) + " · " + std::to_string( duty ) + " %";
    }

    if( aLevel == 1 )
        return "1 (alto)";

    if( aLevel == 0 )
        return "0 (bajo)";

    return "Sin usar";
}

/// Milisegundos como los muestra el panel: «500 ms», «5 s», «1,5 s».
inline std::string FormatDuration( long long aMs )
{
    if( aMs < 1000 )
        return std::to_string( aMs ) + " ms";

    if( aMs % 1000 == 0 )
        return std::to_string( aMs / 1000 ) + " s";

    std::string text = std::to_string( aMs / 1000 ) + "," + std::to_string( ( aMs % 1000 ) / 100 );
    return text + " s";
}


/// Lo que queda escrito en el chat al pedir ayuda con el firmware. Si la subida falla,
/// la pregunta es qué cablear con las piezas de sus bibliotecas.
inline std::string AskAboutFirmware( const std::string& aMcu, const std::string& aChip,
                                     const std::string& aFolder,
                                     const std::vector<std::string>& aProblems )
{
    if( !aProblems.empty() )
    {
        std::string text = "La subida del firmware a " + aMcu + " (" + aChip + ") falla: ";

        for( size_t i = 0; i < aProblems.size(); ++i )
            text += ( i ? " " : "" ) + aProblems[i];

        return text + " ¿Qué tengo que cablear? Usa piezas de mis bibliotecas.";
    }

    return "Ayúdame con el firmware de " + aMcu + " (" + aChip + ") que está en la carpeta "
           + aFolder + ".";
}


/// Lo que queda escrito en el chat con «Añadir módulo»: la descripción sale del datasheet.
inline std::string AddModulePrompt()
{
    return "Quiero acoplar un módulo a la placa. Te paso su datasheet: léelo, descríbelo y "
           "añádelo al esquema como hoja propia, con piezas de mis bibliotecas.";
}


/// Lo que queda escrito en el chat al pedir ayuda con un módulo: primero lo que impide
/// que encaje, luego los datos que faltan del datasheet y luego las señales sin unir.
inline std::string AskAboutModule( const std::string& aName,
                                   const std::vector<std::string>& aProblems,
                                   const std::vector<std::string>& aMissing,
                                   const std::vector<std::string>& aUnconnected )
{
    auto join = []( const std::vector<std::string>& aItems, const char* aSep )
    {
        std::string out;

        for( size_t i = 0; i < aItems.size(); ++i )
            out += ( i ? aSep : "" ) + aItems[i];

        return out;
    };

    if( !aProblems.empty() )
        return "El módulo " + aName + " no encaja: " + join( aProblems, " " )
               + " ¿Cómo lo resuelvo con piezas de mis bibliotecas?";

    if( !aMissing.empty() )
        return "Al módulo " + aName + " le faltan datos del datasheet: " + join( aMissing, "; " )
               + ". ¿Me ayudas a completarlos?";

    if( !aUnconnected.empty() )
        return "Las señales " + join( aUnconnected, ", " ) + " del módulo " + aName
               + " están sin unir en el esquema. ¿A qué redes las conecto?";

    return "Revisa cómo quedó el módulo " + aName + " en la placa.";
}


/// Un instante de la marca de Trace PCB. from y to son fracciones del trazo ya dibujado.
struct TRACE_FRAME
{
    double from = 0.0;
    double to = 1.0;
    double via = 1.0;  ///< opacidad de la vía
    double fly = 0.0;  ///< cuánto se alejó la vía al despegar, en fracción del ancho
};


/// Segundos de una vuelta de la animación: dibujar, esperar, borrar y descansar.
constexpr double TRACE_LOOP_SECONDS = 2.2 + 0.4 + 1.35 + 0.3;


/**
 * La marca mientras la IA trabaja. Mismos tiempos y curva que el «loader» de TraceGlyph
 * (TraceAgent, licencia MIT); lo que allí es el cohete, aquí es la vía.
 */
inline TRACE_FRAME TraceLoaderFrame( double aSeconds )
{
    auto ease = []( double x )
    {
        return x < 0.5 ? 4 * x * x * x : 1 - std::pow( -2 * x + 2, 3 ) / 2;
    };

    constexpr double LAUNCH = 0.08;
    double           t = std::fmod( std::max( 0.0, aSeconds ), TRACE_LOOP_SECONDS );
    TRACE_FRAME      frame;

    if( t < 2.2 )
    {
        frame.to = ease( t / 2.2 );
        frame.via = std::clamp( ( frame.to - 0.95 ) / 0.05, 0.0, 1.0 );
        return frame;
    }

    t -= 2.2 + 0.4;

    if( t < 0 )
        return frame;

    const double front = ease( std::min( 1.0, t / 1.35 ) ) * ( 1 + LAUNCH );
    const double k = std::max( 0.0, ( front - 0.94 ) / ( LAUNCH + 0.06 ) );

    frame.from = std::min( 1.0, front );
    frame.via = 1 - std::clamp( ( k - 0.75 ) / 0.25, 0.0, 1.0 );
    frame.fly = k * k * 0.15;
    return frame;
}


/// Quita las marcas de Markdown de un renglón: **negrita**, *cursiva*, `código` y enlaces.
inline std::string PlainInline( const std::string& aLine )
{
    return RunsText( InlineRuns( aLine ) );
}


/**
 * Lo que había en el texto entre cada línea partida por WrapText y la anterior: un espacio, uno
 * o varios saltos, o nada si se partió una palabra. Así lo copiado sale como se escribió.
 */
inline std::vector<std::string> WrapGaps( const std::string& aText,
                                          const std::vector<std::string>& aLines )
{
    std::vector<std::string> gaps( aLines.size() );
    size_t                   pos = 0;

    for( size_t i = 0; i < aLines.size(); ++i )
    {
        if( aLines[i].empty() )
        {
            // Un renglón vacío: solo se consume el salto que lo separa del anterior.
            if( i > 0 && pos < aText.size() )
            {
                const size_t eol = aText.find( '\n', pos );
                const size_t next = eol == std::string::npos ? aText.size() : eol + 1;
                gaps[i] = "\n";
                pos = next;
            }

            continue;
        }

        const size_t at = aText.find( aLines[i], pos );

        if( at == std::string::npos )
        {
            gaps[i] = i ? " " : "";     // WrapText juntó varios espacios: vale con uno
            continue;
        }

        gaps[i] = i ? aText.substr( pos, at - pos ) : "";
        pos = at + aLines[i].size();
    }

    return gaps;
}


/**
 * Texto de la IA listo para copiar fuera del chat: sin marcas de Markdown, con
 * viñetas de verdad y las tablas en renglones separados por puntos.
 */
inline std::string PlainFromMarkdown( const std::string& aText )
{
    std::string out;
    bool        code = false;
    bool        first = true;
    size_t      pos = 0;

    while( pos <= aText.size() )
    {
        size_t      eol = std::min( aText.find( '\n', pos ), aText.size() );
        std::string line = aText.substr( pos, eol - pos );
        pos = eol + 1;

        const size_t      indent = std::min( line.find_first_not_of( ' ' ), line.size() );
        const std::string body = line.substr( indent );

        if( body.rfind( "```", 0 ) == 0 )
        {
            code = !code;
            continue;
        }

        if( !code )
        {
            const size_t hashes = std::min( body.find_first_not_of( '#' ), body.size() );

            if( hashes > 0 && hashes <= 6 && hashes < body.size() && body[hashes] == ' ' )
            {
                line = PlainInline( body.substr( hashes + 1 ) );
            }
            else if( body.rfind( "- ", 0 ) == 0 || body.rfind( "* ", 0 ) == 0 )
            {
                line = line.substr( 0, indent ) + "• " + PlainInline( body.substr( 2 ) );
            }
            else if( body.size() > 2 && body.front() == '|' && body.find( '|', 1 ) != std::string::npos )
            {
                if( body.find_first_not_of( "|-: " ) == std::string::npos )
                    continue;   // la raya que separa el encabezado

                std::string row;
                size_t      cell = 1;

                while( cell < body.size() )
                {
                    size_t      bar = std::min( body.find( '|', cell ), body.size() );
                    std::string text = body.substr( cell, bar - cell );
                    size_t      a = text.find_first_not_of( ' ' );
                    cell = bar + 1;

                    if( a == std::string::npos )
                        continue;

                    text = text.substr( a, text.find_last_not_of( ' ' ) - a + 1 );
                    row += ( row.empty() ? "" : " · " ) + PlainInline( text );
                }

                line = row;
            }
            else
            {
                line = PlainInline( line );
            }
        }

        if( !first )
            out += '\n';

        out += line;
        first = false;
    }

    return out;
}


/// Un nombre que valga para la carpeta y los archivos de un proyecto en cualquier sistema.
/// Vacío si no queda nada aprovechable.
inline std::string SafeProjectName( const std::string& aName )
{
    std::string out;

    for( char c : aName )
    {
        const bool bad = static_cast<unsigned char>( c ) < 0x20
                         || std::string_view( "\\/:*?\"<>|" ).find( c ) != std::string_view::npos;
        out += bad ? '_' : c;
    }

    const size_t first = out.find_first_not_of( " ._" );

    if( first == std::string::npos )
        return "";

    return out.substr( first, out.find_last_not_of( " ." ) - first + 1 );
}


// ------------------------------------------------ columnas de la ventana principal

struct COLUMN_WIDTHS
{
    int chat;
    int projects;
};


/// Reparte aRoom, en DIP: una lista estrecha y, del resto, algo más de la mitad para el chat. La derecha es lo que sobra;
/// sin ella (aSide), el chat lo ocupa todo.
inline COLUMN_WIDTHS FitColumns( int aRoom, bool aChatShown, bool aSide = true )
{
    COLUMN_WIDTHS out;
    out.projects = aRoom < 1000 ? 210 : 270;
    const int left = aRoom - out.projects;
    out.chat = !aSide ? std::max( left, 300 ) : aChatShown ? std::max( std::min( left * 52 / 100, 900 ), 300 ) : 300;
    return out;
}


/// A dónde llevar el ratón para sacarlo de una caja: al lado más cercano que quepa en el lienzo o, si la
/// caja lo llena, al borde más cercano del lienzo.
inline std::pair<int, int> PushOut( int aX, int aY, int aLeft, int aTop, int aRight, int aBottom, int aWidth,
                                    int aHeight, int aMargin )
{
    const std::array<std::pair<int, int>, 4> ways = { { { aRight + aMargin, aY },
                                                        { aLeft - aMargin, aY },
                                                        { aX, aBottom + aMargin },
                                                        { aX, aTop - aMargin } } };
    const std::array<std::pair<int, int>, 4> edges = { { { aWidth - 2, aY }, { 1, aY }, { aX, aHeight - 2 }, { aX, 1 } } };

    auto nearest = [&]( const auto& aSpots, bool aInside )
    {
        std::pair<int, int> best{ -1, -1 };
        int                 least = 0;

        for( const auto& [x, y] : aSpots )
        {
            const int length = std::abs( x - aX ) + std::abs( y - aY );

            if( aInside && ( x < 1 || y < 1 || x > aWidth - 2 || y > aHeight - 2 ) )
                continue;

            if( best.first < 0 || length < least )
            {
                best = { x, y };
                least = length;
            }
        }

        return best;
    };

    const std::pair<int, int> out = nearest( ways, true );
    return out.first >= 0 ? out : nearest( edges, false );
}



/// Una tarea de la lista de la IA: 't' falta, 'n' es la de ahora, 'd' hecha.
struct PLAN_STEP
{
    std::string text;
    char        state = 't';
};


/// Cuánto lleva la IA, de 0 a 1, con aPart hecho de la tarea en marcha. Sin lista no se sabe: -1.
inline double PlanShare( const std::vector<PLAN_STEP>& aSteps, double aPart )
{
    if( aSteps.empty() )
        return -1.0;

    double done = 0.0;
    bool   now = false;

    for( const PLAN_STEP& step : aSteps )
    {
        if( step.state == 'd' )
            done += 1.0;

        now = now || step.state == 'n';
    }

    return ( done + ( now ? std::clamp( aPart, 0.0, 1.0 ) : 0.0 ) ) / aSteps.size();
}


/// Tamaño de los círculos de los avisos: 1 de cerca; de lejos menguan, para no tapar las piezas.
inline double MarkScale( double aMmPerPixel )
{
    return std::clamp( 0.11 / std::max( aMmPerPixel, 1e-9 ), 0.5, 1.0 );
}


/// Notas seguidas, como campanas, en un archivo WAV (mono, 16 bits, 22050 Hz).
inline std::vector<unsigned char> ChimeWave( const std::vector<double>& aNotes )
{
    constexpr int    RATE = 22050;
    constexpr double GAP = 0.13, RING = 0.55;
    const size_t     count = static_cast<size_t>( RATE * ( GAP * ( aNotes.size() - 1 ) + RING ) );

    std::vector<unsigned char> out;
    auto put = [&]( uint32_t aValue, int aBytes )
    {
        for( int i = 0; i < aBytes; ++i )
            out.push_back( static_cast<unsigned char>( aValue >> ( 8 * i ) ) );
    };
    auto tag = [&]( const char* aTag ) { out.insert( out.end(), aTag, aTag + 4 ); };

    tag( "RIFF" );
    put( static_cast<uint32_t>( 36 + 2 * count ), 4 );
    tag( "WAVE" );
    tag( "fmt " );
    put( 16, 4 );
    put( 1, 2 );
    put( 1, 2 );
    put( RATE, 4 );
    put( 2 * RATE, 4 );
    put( 2, 2 );
    put( 16, 2 );
    tag( "data" );
    put( static_cast<uint32_t>( 2 * count ), 4 );

    for( size_t i = 0; i < count; ++i )
    {
        double v = 0.0;

        for( size_t n = 0; n < aNotes.size(); ++n )
        {
            const double t = static_cast<double>( i ) / RATE - GAP * n;

            if( t < 0.0 || t > RING )
                continue;

            // Sube sin chasquido, se apaga sola y llega a cero justo al final.
            const double level = std::min( t / 0.006, 1.0 ) * std::exp( -7.0 * t ) * ( 1.0 - t / RING );
            const double turn = 2.0 * 3.14159265358979 * aNotes[n] * t;
            v += level * ( std::sin( turn ) + 0.25 * std::sin( 2.0 * turn ) );
        }

        put( static_cast<uint16_t>( static_cast<int16_t>( std::clamp( 0.26 * v, -1.0, 1.0 ) * 32767 ) ), 2 );
    }

    return out;
}

} // namespace AI_DOCK

#endif // AI_DOCK_LOGIC_H
