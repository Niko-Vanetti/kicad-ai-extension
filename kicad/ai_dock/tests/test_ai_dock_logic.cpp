/*
 * KiCad AI - pruebas de la lógica pura de los paneles.
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Se compila sola, sin KiCad ni wxWidgets:
 *   c++ -std=c++20 -I.. test_ai_dock_logic.cpp -o test_ai_dock_logic
 */

// windows.h define macros con nombres comunes (RGB, ERROR, min, max...). Aquí
// se imitan para que un nombre que choque con ellos falle también en Linux.
#define RGB( r, g, b ) 0
#define ERROR 0
#define TRANSPARENT 1
#define OPAQUE 2
#define DELETE 0x10000
#define IN
#define OUT
#define NEAR
#define FAR

#include "ai_fp_pack.h"
#include "ai_dock_logic.h"
#include "ai_model_list.h"
#include "ai_sheet_logic.h"
#include "mesa/ai_bench_mesh.h"

#include <cstdio>
#include <cstdlib>
#include <iterator>
#include <string>

using namespace AI_DOCK;

static int g_failures = 0;
static int g_checks = 0;

#define CHECK( cond )                                                                    \
    do                                                                                   \
    {                                                                                    \
        ++g_checks;                                                                      \
        if( !( cond ) )                                                                  \
        {                                                                                \
            ++g_failures;                                                                \
            std::fprintf( stderr, "FALLO %s:%d: %s\n", __FILE__, __LINE__, #cond );      \
        }                                                                                \
    } while( 0 )


// Cada carácter mide 10 px (los de varios bytes UTF-8 cuentan como uno).
static int Measure( const std::string& aText )
{
    int chars = 0;

    for( unsigned char c : aText )
    {
        if( ( c & 0xC0 ) != 0x80 )
            ++chars;
    }

    return chars * 10;
}


static void TestContrast()
{
    CHECK( std::abs( ContrastRatio( Hex( 0x000000 ), Hex( 0xFFFFFF ) ) - 21.0 ) < 0.01 );
    CHECK( std::abs( ContrastRatio( Hex( 0x777777 ), Hex( 0x777777 ) ) - 1.0 ) < 0.001 );
    CHECK( IsDark( Hex( 0x1E1E1E ) ) );
    CHECK( !IsDark( Hex( 0xF0F0F0 ) ) );
}


// Los fondos con los que se ve KiCad: el oscuro de Windows 11, el de las notas
// de Niko, el de GTK Adwaita oscuro y varios claros.
static void TestPaletteReadable()
{
    const uint32_t backgrounds[] = { 0x1E1E1E, 0x252526, 0x202020, 0x2B2B2B, 0x303030,
                                     0x353535, 0xF0F0F0, 0xFAFAFA, 0xFFFFFF, 0xE9E9E9 };

    for( uint32_t hex : backgrounds )
    {
        PALETTE p = MakePalette( Hex( hex ) );

        CHECK( p.bg0 == Hex( hex ) );
        CHECK( p.dark == IsDark( Hex( hex ) ) );

        // Texto principal: AAA (7:1) sobre todos los fondos del panel.
        CHECK( ContrastRatio( p.text, p.bg0 ) >= 7.0 );
        CHECK( ContrastRatio( p.text, p.bg2 ) >= 7.0 );
        CHECK( ContrastRatio( p.text, p.bg3 ) >= 7.0 );
        CHECK( ContrastRatio( p.muted, p.well ) >= 4.5 );

        // Texto secundario y de ayuda: AA (4.5:1).
        CHECK( ContrastRatio( p.muted, p.bg0 ) >= 4.5 );
        CHECK( ContrastRatio( p.muted, p.bg2 ) >= 4.5 );
        CHECK( ContrastRatio( p.dim, p.bg3 ) >= 4.5 );

        // Texto del botón principal y de la burbuja del usuario.
        CHECK( ContrastRatio( p.onAccent, p.accent ) >= 4.5 );
        CHECK( ContrastRatio( p.text, p.userBubble ) >= 4.5 );

        // Colores de estado legibles sobre las tarjetas.
        CHECK( ContrastRatio( p.ok, p.bg2 ) >= 3.0 );
        CHECK( ContrastRatio( p.warn, p.bg2 ) >= 3.0 );
        CHECK( ContrastRatio( p.error, p.bg2 ) >= 3.0 );
        CHECK( ContrastRatio( p.channel1, p.bg2 ) >= 3.0 );
        CHECK( ContrastRatio( p.channel2, p.bg2 ) >= 3.0 );

        // Los niveles de fondo se distinguen entre sí (el borde se ve).
        CHECK( !( p.bg0 == p.bg2 ) );
        CHECK( ContrastRatio( p.line, p.bg0 ) >= 1.25 );
    }
}


static void TestWrapBasic()
{
    auto lines = WrapText( "hola mundo cruel", 100, Measure );
    CHECK( lines.size() == 2 );
    CHECK( lines[0] == "hola mundo" );
    CHECK( lines[1] == "cruel" );

    lines = WrapText( "cabe", 100, Measure );
    CHECK( lines.size() == 1 && lines[0] == "cabe" );
}


static void TestWrapNewlines()
{
    auto lines = WrapText( "uno\n\ndos", 100, Measure );
    CHECK( lines.size() == 3 );
    CHECK( lines[0] == "uno" );
    CHECK( lines[1].empty() );
    CHECK( lines[2] == "dos" );

    lines = WrapText( "", 100, Measure );
    CHECK( lines.size() == 1 && lines[0].empty() );
}


static void TestWrapLongWord()
{
    auto lines = WrapText( "R1 abcdefghijklmno fin", 50, Measure );
    // "R1" cabe; la palabra larga se corta en trozos de 5 caracteres.
    CHECK( lines.size() == 5 );
    CHECK( lines[0] == "R1" );
    CHECK( lines[1] == "abcde" );
    CHECK( lines[2] == "fghij" );
    CHECK( lines[3] == "klmno" );
    CHECK( lines[4] == "fin" );
}


static void TestWrapUtf8()
{
    // "ñ" y "ó" ocupan dos bytes; nunca se deben partir por la mitad.
    auto lines = WrapText( "ñññññóóó", 50, Measure );
    CHECK( lines.size() == 2 );
    CHECK( lines[0] == "ñññññ" );
    CHECK( lines[1] == "óóó" );

    for( const std::string& line : lines )
        CHECK( Measure( line ) <= 50 );
}


static void TestWrapNoWidth()
{
    auto lines = WrapText( "texto", 0, Measure );
    CHECK( lines.size() == 1 && lines[0] == "texto" );
}


static void TestIssueColours()
{
    const ISSUE_KIND kinds[] = { ISSUE_KIND::FAULT, ISSUE_KIND::SIGNAL, ISSUE_KIND::PART,
                                 ISSUE_KIND::TIP };

    // Cada color se distingue del contorno oscuro y de los demás colores.
    for( ISSUE_KIND a : kinds )
    {
        CHECK( ContrastRatio( IssueColour( a ), IssueOutline() ) >= 4.5 );

        for( ISSUE_KIND b : kinds )
        {
            if( a == b )
                continue;

            COLOR_RGB ca = IssueColour( a );
            COLOR_RGB cb = IssueColour( b );
            int dist = std::abs( ca.r - cb.r ) + std::abs( ca.g - cb.g ) + std::abs( ca.b - cb.b );
            CHECK( dist >= 120 );
        }
    }

    // El texto de la lista va sobre el fondo del asistente: los colores son legibles
    // como puntos (contraste 3:1) en los fondos oscuros de KiCad.
    for( uint32_t bg : { 0x1E1E1Eu, 0x252526u, 0x2B2B2Bu, 0x353535u } )
    {
        for( ISSUE_KIND a : kinds )
            CHECK( ContrastRatio( IssueColour( a ), Hex( bg ) ) >= 3.0 );
    }
}


static void TestPaneState()
{
    PANE_STATE empty = ParsePaneState( "" );
    CHECK( empty.empty() );

    PANE_STATE st = ParsePaneState( "# comentario\r\npcbnew.asistente=1\r\n"
                                    "  pcbnew.herramientas=0  \n"
                                    "roto\n=1\nclave=2\nclave=11\neeschema.asistente=1" );
    CHECK( st.size() == 3 );
    CHECK( st["pcbnew.asistente"] == true );
    CHECK( st["pcbnew.herramientas"] == false );
    CHECK( st["eeschema.asistente"] == true );

    // Ida y vuelta.
    PANE_STATE again = ParsePaneState( SerializePaneState( st ) );
    CHECK( again == st );

    // Claves que no se pueden guardar se descartan sin romper el archivo.
    PANE_STATE bad{ { "a=b", true }, { "ok", false }, { "", true }, { "x\ny", true } };
    PANE_STATE back = ParsePaneState( SerializePaneState( bad ) );
    CHECK( back.size() == 1 );
    CHECK( back.count( "ok" ) == 1 && back["ok"] == false );
}


static void TestItemsToHide()
{
    CHECK( CountItemsToHide( 1000, 800, { 100, 50 } ) == 0 );
    CHECK( CountItemsToHide( 750, 800, { 100, 50 } ) == 1 );
    CHECK( CountItemsToHide( 690, 800, { 100, 50 } ) == 2 );
    CHECK( CountItemsToHide( 100, 800, { 100, 50 } ) == 2 );
    CHECK( CountItemsToHide( 700, 800, { 100, 50 } ) == 1 );
    CHECK( CountItemsToHide( 10, 800, {} ) == 0 );
}


static void TestFitPanelHeight()
{
    CHECK( FitPanelHeight( 1200, 240, 160, 490 ) == 490 ); // cabe todo
    CHECK( FitPanelHeight( 620, 240, 160, 490 ) == 380 );  // cede lo justo al lienzo
    CHECK( FitPanelHeight( 300, 240, 160, 490 ) == 160 );  // nunca bajo su mínimo
    CHECK( FitPanelHeight( 300, 240, 160, 120 ) == 120 );  // ni crece por encogerse la ventana
}


static void TestLineBuffer()
{
    LINE_BUFFER buf;

    // Una línea cortada en tres trozos, con \r de Windows.
    CHECK( buf.Feed( "{\"id\":1," ).empty() );
    CHECK( buf.Feed( "\"type\":\"te" ).empty() );
    std::vector<std::string> lines = buf.Feed( "xt\"}\r\n{\"id\":2}\n{\"id\"" );
    CHECK( lines.size() == 2 );
    CHECK( lines[0] == "{\"id\":1,\"type\":\"text\"}" );
    CHECK( lines[1] == "{\"id\":2}" );
    CHECK( buf.Pending() == "{\"id\"" );

    // Una letra UTF-8 partida entre dos trozos se junta intacta.
    std::string n = "ñ";
    CHECK( buf.Feed( ":3,\"t\":\"" + n.substr( 0, 1 ) ).empty() );
    lines = buf.Feed( n.substr( 1 ) + "\"}\n" );
    CHECK( lines.size() == 1 && lines[0] == "{\"id\":3,\"t\":\"ñ\"}" );

    // Líneas vacías se entregan (el motor las ignora); una línea demasiado larga
    // se descarta entera y la siguiente llega bien.
    LINE_BUFFER small( 8 );
    lines = small.Feed( "\n0123456789abc\nok\n" );
    CHECK( lines.size() == 2 );
    CHECK( lines[0].empty() );
    CHECK( lines[1] == "ok" );
    CHECK( small.Dropped() == 1 );
}


static void TestKeyValues()
{
    KEY_VALUES kv = ParseKeyValues( "# comentario\r\nproveedor=openai\r\nmodelo=gpt=5\n\n=nada\nsin_igual\nvacío=\n" );
    CHECK( kv.size() == 3 );
    CHECK( kv["proveedor"] == "openai" );
    CHECK( kv["modelo"] == "gpt=5" );   // el valor puede llevar '='
    CHECK( kv.count( "vacío" ) && kv["vacío"].empty() );

    KEY_VALUES out = { { "proveedor", "ollama" }, { "mal\nclave", "x" }, { "nota", "dos\nlíneas" },
                       { "modelo", "llama3.2" } };
    std::string text = SerializeKeyValues( out, "Asistente de KiCad AI" );
    CHECK( text == "# Asistente de KiCad AI\nmodelo=llama3.2\nproveedor=ollama\n" );
    CHECK( ParseKeyValues( text ).size() == 2 );
}


static void TestProblems()
{
    CHECK( IssueKindFromCategory( "error" ) == ISSUE_KIND::FAULT );
    CHECK( IssueKindFromCategory( "senal" ) == ISSUE_KIND::SIGNAL );
    CHECK( IssueKindFromCategory( "pieza" ) == ISSUE_KIND::PART );
    CHECK( IssueKindFromCategory( "mejora" ) == ISSUE_KIND::TIP );
    CHECK( IssueKindFromCategory( "otra" ) == ISSUE_KIND::SIGNAL );
    CHECK( std::string( IssueKindName( ISSUE_KIND::PART ) ) == "Falta una pieza" );

    std::vector<PROBLEM> problems( 3 );
    problems[0].kind = ISSUE_KIND::FAULT;
    problems[1].kind = ISSUE_KIND::PART;
    problems[2].kind = ISSUE_KIND::FAULT;
    std::vector<int> counts = CountByKind( problems );
    CHECK( counts[0] == 2 && counts[1] == 0 && counts[2] == 1 && counts[3] == 0 );

    PROBLEM_AREA empty;
    CHECK( empty.IsEmpty() );
    PROBLEM_AREA box{ 10, 10, 20, 15 };
    CHECK( !box.IsEmpty() );
    CHECK( box.Contains( 15, 12 ) );
    CHECK( !box.Contains( 21, 12 ) );
    CHECK( box.Contains( 21, 12, 1.5 ) );
}


static void TestHitMark()
{
    std::vector<MARK_SHAPE> marks( 3 );
    marks[0].box = { 0, 0, 100, 100 };    // zona grande
    marks[1].box = { 40, 40, 50, 50 };    // zona pequeña dentro de la grande
    marks[2].cx = 200;                    // círculo
    marks[2].cy = 200;
    marks[2].radius = 5;

    CHECK( HitMark( marks, 10, 10, 0 ) == 0 );
    CHECK( HitMark( marks, 45, 45, 0 ) == 1 );   // gana la más pequeña
    CHECK( HitMark( marks, 203, 203, 0 ) == 2 );
    CHECK( HitMark( marks, 207, 200, 0 ) == -1 );
    CHECK( HitMark( marks, 207, 200, 3 ) == 2 );  // con margen
    CHECK( HitMark( marks, 150, 150, 0 ) == -1 );
    CHECK( HitMark( {}, 1, 1, 1 ) == -1 );
}


static void TestClusterMarks()
{
    // Siete avisos en el mismo pin: un solo círculo, con el color del más importante.
    std::vector<MARK_POINT> pts;

    for( int i = 0; i < 7; ++i )
        pts.push_back( { 10, 10, i, i == 4 ? ISSUE_KIND::SIGNAL : ISSUE_KIND::PART } );

    auto one = ClusterMarks( pts, 5 );
    CHECK( one.size() == 1 );
    CHECK( one[0].problems.size() == 7 );
    CHECK( one[0].problems[0] == 4 );      // el amarillo va primero
    CHECK( one[0].kind == ISSUE_KIND::SIGNAL );
    CHECK( ClusterMarks( pts, 0 ).size() == 1 );   // mismo sitio aunque el zoom sea enorme

    // Un aviso en dos pines cercanos cuenta una vez.
    auto same = ClusterMarks( { { 0, 0, 3, ISSUE_KIND::TIP }, { 1, 0, 3, ISSUE_KIND::TIP } }, 5 );
    CHECK( same.size() == 1 && same[0].problems.size() == 1 );

    // Al acercar el zoom (radio menor) los grupos se separan.
    std::vector<MARK_POINT> row = { { 0, 0, 0, ISSUE_KIND::TIP },
                                    { 10, 0, 1, ISSUE_KIND::FAULT },
                                    { 20, 0, 2, ISSUE_KIND::PART } };
    CHECK( ClusterMarks( row, 25 ).size() == 1 );
    CHECK( ClusterMarks( row, 25 )[0].kind == ISSUE_KIND::FAULT );
    CHECK( ClusterMarks( row, 5 ).size() == 3 );
    CHECK( ClusterMarks( {}, 5 ).empty() );

    CHECK( ClusterBadge( 1 ).empty() );
    CHECK( ClusterBadge( 7 ) == "7" );
    CHECK( ClusterBadge( 100 ) == "99+" );
}


static void TestHistory()
{
    CHECK( HistoryIsAutomatic( "Autosave" ) );
    CHECK( !HistoryIsAutomatic( "PCB Save" ) );
    CHECK( HistoryTitle( "PCB Save" ) == "Guardaste la placa" );
    CHECK( HistoryTitle( "Restored from 8da581b: 3 files changed\na.kicad_sch 0/0/2" ) == "Volviste a una versión anterior" );
    CHECK( HistoryTitle( "" ) == "Versión guardada" );
    CHECK( HistoryTitle( "Mi nota" ) == "Mi nota" );
    CHECK( HistoryFiles( "Pre-restore backup: 2 files changed\nmi placa.kicad_pcb 0/11/343\nb.kicad_sch 0/0/1\n" ) == "mi placa.kicad_pcb, b.kicad_sch" );
    CHECK( HistoryFiles( "Autosave" ).empty() );
}


static void TestClickKey()
{
    CHECK( ParseClickKey( "" ) == CLICK_KEY::ALT );
    CHECK( ParseClickKey( "ctrl" ) == CLICK_KEY::CTRL );
    CHECK( ParseClickKey( "mayus" ) == CLICK_KEY::SHIFT );

    for( CLICK_KEY k : { CLICK_KEY::ALT, CLICK_KEY::CTRL, CLICK_KEY::SHIFT } )
        CHECK( ParseClickKey( ClickKeyId( k ) ) == k );

    CHECK( std::string( ClickKeyName( CLICK_KEY::SHIFT ) ) == "Mayús" );
}


static void TestFormatEng()
{
    CHECK( FormatEng( 0.00125, "s" ) == "1,25 ms" );
    CHECK( FormatEng( 3.3, "V" ) == "3,3 V" );
    CHECK( FormatEng( -0.5, "V" ) == "-500 mV" );
    CHECK( FormatEng( 100000, "Hz" ) == "100 kHz" );
    CHECK( FormatEng( 0, "A" ) == "0 A" );
    CHECK( FormatEng( 2.2e-6, "A" ) == "2,2 µA" );
    CHECK( FormatEng( 0.99996, "V" ) == "1 V" );
    CHECK( FormatEng( 999.96, "Hz" ) == "1 kHz" );
    CHECK( FormatEng( -20.04, "dB" ) == "-20 dB" );
    CHECK( FormatEng( -137.2, "dB" ) == "-137 dB" );
    CHECK( FormatEng( -2.69e-26, "V" ) == "0 V" );
    CHECK( FormatEng( std::nan( "" ), "V" ) == "—" );
    CHECK( FormatEng( 5e-3, "" ) == "5m" );
}


static void TestTicks()
{
    std::vector<double> t = NiceTicks( 0, 10e-3, 5 );
    CHECK( t.size() == 6 );
    CHECK( std::abs( t.back() - 10e-3 ) < 1e-12 );

    t = NiceTicks( -1.08, 1.08, 4 );
    CHECK( !t.empty() && t.front() >= -1.08 && t.back() <= 1.08 );
    CHECK( std::find( t.begin(), t.end(), 0.0 ) != t.end() );

    CHECK( NiceTicks( 1, 1, 5 ).empty() );

    std::vector<double> d = LogTicks( 1, 1e6 );
    CHECK( d.size() == 7 );
    CHECK( LogTicks( 3, 900 ).size() == 2 );   // 10 y 100
    CHECK( LogTicks( 0, 10 ).empty() );

    PLOT_RANGE r = PadRange( 0, 1 );
    CHECK( r.lo < 0 && r.hi > 1 );
    r = PadRange( 2.5, 2.5 );
    CHECK( r.lo < 2.5 && r.hi > 2.5 );
    r = PadRange( 0, 0 );
    CHECK( r.lo == -1.0 && r.hi == 1.0 );

    // Microvoltios de fuga con todo apagado: se ven como cero, no como una señal.
    auto quiet = NoiseFloor( 3e-6, 50e-6, 5.0, "V" );
    CHECK( quiet.first == 0.0 && quiet.second >= 0.1 );
    CHECK( NoiseFloor( 0.0, 50e-6, 50e-6, "V" ).second == 1e-3 );
    CHECK( NoiseFloor( -50e-6, -3e-6, 5.0, "V" ).second == 0.0 );
    // Una señal de verdad no cambia, y una casi plana lejos de cero queda en el centro.
    CHECK( NoiseFloor( 0.0, 5.0, 5.0, "V" ).second == 5.0 );
    CHECK( NoiseFloor( 0.0, 2e-6, 2e-6, "A" ).second == 2e-6 );
    quiet = NoiseFloor( 4.9999, 5.0, 5.0, "V" );
    CHECK( quiet.first < 4.96 && quiet.second > 5.04 - 0.01 );
}


static void TestStats()
{
    // Seno de 1 kHz y 1 V de pico durante 5 ms.
    std::vector<double> x, y;

    for( int i = 0; i <= 5000; ++i )
    {
        x.push_back( i * 1e-6 );
        y.push_back( std::sin( 2 * 3.141592653589793 * 1000 * x.back() ) );
    }

    TRACE_STATS s = ComputeStats( x, y );
    CHECK( std::abs( s.max - 1.0 ) < 1e-3 );
    CHECK( std::abs( s.min + 1.0 ) < 1e-3 );
    CHECK( std::abs( s.mean ) < 1e-3 );
    CHECK( std::abs( s.rms - 0.7071 ) < 1e-3 );
    CHECK( std::abs( s.freq - 1000 ) < 5 );

    TRACE_STATS flat = ComputeStats( { 0, 1, 2 }, { 3.3, 3.3, 3.3 } );
    CHECK( flat.freq == 0.0 );
    CHECK( std::abs( flat.mean - 3.3 ) < 1e-12 );

    CHECK( ComputeStats( {}, {} ).max == 0.0 );

    CHECK( std::abs( InterpolateAt( { 0, 1, 2 }, { 0, 10, 0 }, 0.5 ) - 5.0 ) < 1e-12 );
    CHECK( InterpolateAt( { 0, 1 }, { 4, 6 }, -3 ) == 4.0 );
    CHECK( InterpolateAt( { 0, 1 }, { 4, 6 }, 9 ) == 6.0 );
    CHECK( std::isnan( InterpolateAt( {}, {}, 0 ) ) );
}


static void TestFabrication()
{
    CHECK( StockStatusText( "ok" ) == "En stock" );
    CHECK( StockStatusText( "" ) == "Stock sin revisar" );
    CHECK( StockStatusText( "agotado" ) == "Agotado" );
    CHECK( StockStatusColour( "ok" ) == ( COLOR_RGB{ 0x3f, 0xb9, 0x50 } ) );
    CHECK( StockStatusColour( "agotado" ) == StockStatusColour( "sin_numero" ) );
    CHECK( StockStatusColour( "poco" ) == StockStatusColour( "desconocido" ) );
    CHECK( LibraryTypeText( "basic" ) == "básica" );
    CHECK( LibraryTypeText( "x" ).empty() );
    CHECK( FormatUsd( 0.0052, 4 ) == "0,0052 USD" );
    CHECK( FormatUsd( 1234.5 ) == "1.234,50 USD" );
    CHECK( FormatUsd( 0.999, 2 ) == "1,00 USD" );
    CHECK( JoinDesignators( { "R1", "R2" } ) == "R1, R2" );
    CHECK( JoinDesignators( { "C1", "C2", "C3", "C4", "C5", "C6" } ) == "C1, C2, C3, C4 y 2 más" );
    CHECK( AskForSubstitute( { "Q1" }, "C20917", "AO3400A" )
           == "Busca un sustituto para Q1 (AO3400A), que hoy usa C20917. Compara los datasheets "
              "y déjame la propuesta en Fabricación." );
    CHECK( AskToReviewSubstitute( { "Q1", "Q2" }, "C20917", "AO3400A", "C344010", "AO3400ALT" )
           == "Compara los datasheets de C20917 (AO3400A) y C344010 (AO3400ALT) para Q1, Q2. "
              "Si son equivalentes, déjame la propuesta en Fabricación." );
}


static void TestFirmware()
{
    CHECK( PinStateText( 1 ) == "1 (alto)" );
    CHECK( PinStateText( 0 ) == "0 (bajo)" );
    CHECK( PinStateText( -1 ) == "Sin usar" );
    CHECK( PinStateText( 0, 1000.0, 0.5 ) == "PWM 1 kHz · 50 %" );
    CHECK( FormatDuration( 500 ) == "500 ms" );
    CHECK( FormatDuration( 5000 ) == "5 s" );
    CHECK( FormatDuration( 1500 ) == "1,5 s" );
    CHECK( AskAboutFirmware( "U1", "ESP32-C3", "firmware", {} )
           == "Ayúdame con el firmware de U1 (ESP32-C3) que está en la carpeta firmware." );
    CHECK( AskAboutFirmware( "U1", "ESP32-C3", "firmware", { "Falta el cristal.", "EN flota." } )
           == "La subida del firmware a U1 (ESP32-C3) falla: Falta el cristal. EN flota. "
              "¿Qué tengo que cablear? Usa piezas de mis bibliotecas." );
}


static void TestModules()
{
    CHECK( AddModulePrompt().find( "datasheet" ) != std::string::npos );
    CHECK( AskAboutModule( "ESC", { "MH1: el tornillo no entra." }, { "J2: juego" }, { "SDA" } )
           == "El módulo ESC no encaja: MH1: el tornillo no entra. ¿Cómo lo resuelvo con piezas "
              "de mis bibliotecas?" );
    CHECK( AskAboutModule( "ESC", {}, { "J2: juego de acople", "J1: r_out" }, { "SDA" } )
           == "Al módulo ESC le faltan datos del datasheet: J2: juego de acople; J1: r_out. "
              "¿Me ayudas a completarlos?" );
    CHECK( AskAboutModule( "ESC", {}, {}, { "SDA", "SCL" } )
           == "Las señales SDA, SCL del módulo ESC están sin unir en el esquema. ¿A qué redes "
              "las conecto?" );
    CHECK( AskAboutModule( "ESC", {}, {}, {} ) == "Revisa cómo quedó el módulo ESC en la placa." );
}


static void TestComponents()
{
    CHECK( GroupThousands( 22937 ) == "22.937" );
    CHECK( GroupThousands( 231 ) == "231" );
    CHECK( GroupThousands( 1000000 ) == "1.000.000" );
    CHECK( GroupThousands( 0 ) == "0" );

    CHECK( FootprintSummary( "Package_TO_SOT_SMD:SOT-223", "SOT?223*" )
           == "Package_TO_SOT_SMD:SOT-223" );
    CHECK( FootprintSummary( "", "TO-???* *_Diode_*" ) == "Libre; acepta TO-???*, *_Diode_*" );
    CHECK( FootprintSummary( "", "a b  c d e f" ) == "Libre; acepta a, b, c, d y 2 más" );
    CHECK( FootprintSummary( "", "  " ) == "Sin huella: la eliges al asignar huellas" );

    CHECK( IsWebLink( "https://www.ti.com/lit/ds/symlink/tps7a02.pdf" ) );
    CHECK( IsWebLink( "http://example.com" ) );
    CHECK( !IsWebLink( "~" ) );
    CHECK( !IsWebLink( "${KICAD10_SYMBOL_DIR}/hoja.pdf" ) );

    CHECK( SourceName( "kicad" ) == "biblioteca oficial de KiCad" );
    CHECK( SourceName( "proyecto" ) == "biblioteca de este proyecto" );
    CHECK( !( SourceColour( "kicad" ) == SourceColour( "tuya" ) ) );
    CHECK( SourceColour( "otra" ) == SourceColour( "kicad" ) );

    CHECK( SimStatusText( "simbolo" ).find( "símbolo" ) != std::string::npos );
    CHECK( SimStatusText( "ia" ).find( "datasheet" ) != std::string::npos );
    CHECK( SimStatusText( "" ).find( "solo" ) != std::string::npos );
    CHECK( EnglishQuery( "Regulador de 3.3V" ) == "regulator 3.3V" );
    CHECK( EnglishQuery( "resist" ) == "resist" );
    CHECK( EnglishQuery( "resistenc" ) == "resistor" );
    CHECK( EnglishQuery( "condensadores" ) == "capacitor" );
    CHECK( EnglishQuery( "botón" ) == "button" );
    CHECK( EnglishQuery( "LM317" ) == "LM317" );
    CHECK( InPartKind( PartKinds()[0], "Device", "R_US" ) );
    CHECK( !InPartKind( PartKinds()[0], "Device", "Rotary" ) );
    CHECK( InPartKind( PartKinds()[5], "Transistor_FET", "2N7002" ) );

    COMPONENT_HIT hit;
    hit.libId = "Device:D_TVS";
    hit.description = "Bidirectional TVS diode";
    CHECK( AskAboutPart( hit ) == "Sobre la pieza Device:D_TVS (Bidirectional TVS diode): " );
    hit.description.clear();
    CHECK( AskAboutPart( hit ) == "Sobre la pieza Device:D_TVS: " );
}


void TestPlainFromMarkdown()
{
    CHECK( PlainFromMarkdown( "Falta `kipy` y **C2** está *lejos*." ) == "Falta kipy y C2 está lejos." );
    CHECK( PlainFromMarkdown( "### Resumen\n- **U1**: bien\n  * `C1`" ) == "Resumen\n• U1: bien\n  • C1" );
    CHECK( PlainFromMarkdown( "Ver [DRV8424](file:///C:/a%20b.pdf), pág. 42" ) == "Ver DRV8424, pág. 42" );
    CHECK( PlainFromMarkdown( "| Pieza | mm |\n|---|---:|\n| C2 | 7,0 |" ) == "Pieza · mm\nC2 · 7,0" );
    CHECK( PlainFromMarkdown( "```c\nint *p = &a[0];\n```\nlisto" ) == "int *p = &a[0];\nlisto" );
    // Lo que no es Markdown no se toca.
    CHECK( PlainFromMarkdown( "3 * 4 * 5 y 2*3*4" ) == "3 * 4 * 5 y 2*3*4" );
    CHECK( PlainFromMarkdown( "`a*b*` D[0](x) #12 **a medias" ) == "a*b* D[0](x) #12 **a medias" );
    CHECK( PlainFromMarkdown( "" ).empty() );
    CHECK( PlainFromMarkdown( "uno\n\ndos\n" ) == "uno\n\ndos\n" );
}


void TestMarkdownBlocks()
{
    using KIND = TEXT_BLOCK::KIND;

    TEXT_RUNS runs = InlineRuns( "Usa **C2** y `GPIO **8**` en [TI](https://ti.com/x)." );
    CHECK( runs.size() == 7 );
    CHECK( runs[1] == ( TEXT_RUN{ "C2", STYLE_BOLD, "" } ) );
    CHECK( runs[3] == ( TEXT_RUN{ "GPIO **8**", STYLE_CODE, "" } ) );
    CHECK( runs[5] == ( TEXT_RUN{ "TI", STYLE_LINK, "https://ti.com/x" } ) );
    // Una dirección suelta también es un enlace, sin el punto de la frase.
    runs = InlineRuns( "Ver https://ti.com/a_b.pdf." );
    CHECK( runs.size() == 3 && runs[1].url == "https://ti.com/a_b.pdf" && runs[2].text == "." );
    CHECK( InlineRuns( "**U1 `IN`**" )[1].style == ( STYLE_BOLD | STYLE_CODE ) );
    CHECK( InlineRuns( "***ojo***" )[0].style == ( STYLE_BOLD | STYLE_ITALIC ) );
    CHECK( InlineRuns( "archivo [a](file:///C:/a.pdf)" ).size() == 1 );

    const std::vector<TEXT_BLOCK> b = MarkdownBlocks(
            "Listo.\n\n## Qué hice\n- **U1**\n  - dentro\n    sigue\n\n1. uno\n12) doce\n\n---\n"
            "> nota\n```c\nint a;\n\n  b\n```\n| Pin | Uso |\n|---|:--|\n| `a|b` | x |\nfin\n" );
    CHECK( b.size() == 12 );
    CHECK( b[0].kind == KIND::TEXT && !b[0].apart );
    CHECK( b[1].kind == KIND::HEADING && b[1].level == 2 && b[1].apart );
    CHECK( b[1].runs[0].text == "Qué hice" && b[1].runs[0].style == STYLE_BOLD );
    CHECK( b[2].kind == KIND::ITEM && b[2].level == 0 && b[2].marker == "•" && !b[2].apart );
    CHECK( b[3].level == 1 && b[4].level == 1 && b[4].marker.empty() );
    CHECK( b[5].marker == "1." && b[6].marker == "12)" );
    CHECK( b[7].kind == KIND::RULE );
    CHECK( b[8].kind == KIND::QUOTE && b[8].runs[0].text == "nota" );
    CHECK( b[9].kind == KIND::CODE && b[9].code == ( std::vector<std::string>{ "int a;", "", "  b" } ) );
    CHECK( b[10].kind == KIND::TABLE && b[10].header && b[10].table.size() == 2 );
    CHECK( b[10].table[1].size() == 2 && b[10].table[1][0][0].text == "a|b" );
    CHECK( b[11].runs[0].text == "fin" );
    // Lo que no es Markdown sigue siendo texto.
    CHECK( MarkdownBlocks( "3.3 V y -5 V" )[0].kind == KIND::TEXT );
    CHECK( MarkdownBlocks( "-5 V" )[0].kind == KIND::TEXT );
    CHECK( MarkdownBlocks( "#12 roto" )[0].kind == KIND::TEXT );
    CHECK( MarkdownBlocks( "" ).empty() && MarkdownBlocks( "\n\n" ).empty() );
    CHECK( MarkdownBlocks( "```\na" ).back().code.size() == 1 );      // aún sin cerrar

    CHECK( CloseMarks( "uno\n- **Tens" ) == "uno\n- **Tens**" );
    CHECK( CloseMarks( "va **" ) == "va " );
    CHECK( CloseMarks( "el `GPI" ) == "el `GPI`" );
    CHECK( CloseMarks( "**a** y `b`" ) == "**a** y `b`" );
    CHECK( CloseMarks( "```\nint **p" ) == "```\nint **p" );

    const MEASURE_RUN measure = []( const std::string& aText, unsigned )
    {
        double n = 0;

        for( char c : aText )
            n += ( static_cast<unsigned char>( c ) & 0xC0 ) != 0x80;

        return n;
    };

    std::vector<RUN_LINE> lines = WrapRuns( InlineRuns( "uno **dos tres**: cuatro" ), 9, measure );
    CHECK( lines.size() == 3 );
    CHECK( RunsText( lines[0].runs ) == "uno dos" && lines[0].runs.size() == 2 );
    CHECK( RunsText( lines[1].runs ) == "tres:" && lines[1].gap == " " );
    CHECK( RunsText( lines[2].runs ) == "cuatro" );
    lines = WrapRuns( InlineRuns( "ñandúñandú ya" ), 4, measure );
    CHECK( lines.size() == 4 && lines[1].gap.empty() && RunsText( lines[0].runs ) == "ñand" );
    CHECK( RunsText( lines[2].runs ) == "dú" && RunsText( lines[3].runs ) == "ya" );
    CHECK( WrapRuns( {}, 10, measure ).size() == 1 );

    CHECK( ChopCode( "  añadir", 4 ) == ( std::vector<std::string>{ "  añ", "adir" } ) );
    CHECK( ChopCode( "", 4 ).size() == 1 );
    CHECK( ChopCode( "int a = 18; // -> /PWM_IN", 20 ) == ( std::vector<std::string>{ "int a = 18; // -> ", "/PWM_IN" } ) );
    CHECK( ChopCode( "abcdefghi", 4 ) == ( std::vector<std::string>{ "abcd", "efgh", "i" } ) );

    CHECK( ColumnWidths( { 10, 20 }, 100 ) == ( std::vector<double>{ 10, 20 } ) );
    CHECK( ColumnWidths( { 10, 200, 90 }, 110 ) == ( std::vector<double>{ 10, 50, 50 } ) );
    CHECK( ColumnWidths( {}, 110 ).empty() );
}


void TestTraceLoader()
{
    TRACE_FRAME f = TraceLoaderFrame( 0 );
    CHECK( f.from == 0 && f.to == 0 && f.via == 0 );
    f = TraceLoaderFrame( 1.1 );
    CHECK( std::fabs( f.to - 0.5 ) < 1e-9 && f.via == 0 );
    f = TraceLoaderFrame( 2.4 );
    CHECK( f.from == 0 && f.to == 1 && f.via == 1 && f.fly == 0 );
    f = TraceLoaderFrame( 4.1 );
    CHECK( f.from == 1 && f.via < 1e-9 && f.fly > 0.1 );
    // La vuelta siguiente empieza igual, y nada se sale de rango.
    CHECK( std::fabs( TraceLoaderFrame( TRACE_LOOP_SECONDS + 1.1 ).to - 0.5 ) < 1e-9 );

    for( double t = 0; t < 9; t += 0.03 )
    {
        f = TraceLoaderFrame( t );
        CHECK( f.from >= 0 && f.from <= 1 && f.to >= 0 && f.to <= 1 && f.via >= 0 && f.via <= 1 );
    }
}


static void TestLabels()
{
    CHECK( StepTime( 0.4 ).empty() );
    CHECK( StepTime( 4.9 ) == "4 s" );
    CHECK( StepTime( 65 ) == "1 min 05 s" );
    CHECK( NetLabel( "Net-_D1-A_" ) == "Net-(D1-A)" );
    CHECK( NetLabel( "/hoja/Net-_D1-A_" ) == "/hoja/Net-(D1-A)" );
    CHECK( NetLabel( "/rect_out" ) == "/rect_out" );
    CHECK( NetLabel( "Net-_" ) == "Net-_" );
    CHECK( NetLabel( "U1|Net-_U1-EN_" ) == "U1 · Net-(U1-EN)" );
}


static void TestScrollThumb()
{
    CHECK( ScrollThumb( 30, 200, 230, 200, 0, 24 ).height == 0 );   // cabe entero

    SCROLL_THUMB first = ScrollThumb( 30, 200, 200, 1000, 0, 24 );
    SCROLL_THUMB last = ScrollThumb( 30, 200, 200, 1000, 800, 24 );
    CHECK( first.y == 30 && first.height == 40 );
    CHECK( last.y + last.height == 230 );
    CHECK( ScrollThumb( 0, 200, 200, 100000, 0, 24 ).height == 24 );

    for( int pos : { 0, 200, 400, 800 } )
        CHECK( ScrollFromThumb( ScrollThumb( 30, 200, 200, 1000, pos, 24 ).y, 30, 200, 40, 200,
                                1000 ) == pos );

    CHECK( ScrollFromThumb( -500, 30, 200, 40, 200, 1000 ) == 0 );
    CHECK( ScrollFromThumb( 5000, 30, 200, 40, 200, 1000 ) == 800 );
}


static void TestLiveScope()
{
    CHECK( std::abs( ParseEng( "2,2k" ) - 2200 ) < 1e-9 );
    CHECK( std::abs( ParseEng( "10 kHz" ) - 10000 ) < 1e-9 );
    CHECK( std::abs( ParseEng( "500m" ) - 0.5 ) < 1e-12 );
    CHECK( std::abs( ParseEng( "-3.3 V" ) + 3.3 ) < 1e-12 );
    CHECK( std::abs( ParseEng( "1 MHz" ) - 1e6 ) < 1e-3 );
    CHECK( std::isnan( ParseEng( "hola" ) ) );
    CHECK( std::isnan( ParseEng( "1.2.3" ) ) );
    CHECK( std::isnan( ParseEng( "" ) ) );

    std::vector<double> x, y;

    for( int i = 0; i < 10000; ++i )
    {
        x.push_back( i * 1e-3 );
        y.push_back( i == 7777 ? 9.0 : 0.0 );
    }

    const std::vector<size_t> points = PlotPoints( x, y, 5.0, 10.0, 200 );
    CHECK( points.size() <= 404 );
    CHECK( std::find( points.begin(), points.end(), size_t( 7777 ) ) != points.end() );
    CHECK( std::is_sorted( points.begin(), points.end() ) );
    CHECK( points.front() >= 4999 );
    CHECK( PlotPoints( x, y, 0.0, 0.05, 200 ).size() <= 52 );
    CHECK( PlotPoints( {}, {}, 0.0, 1.0, 200 ).empty() );

    CHECK( VisibleSpan( { 0, 1, 2, 3, 4 }, 1.5, 2.5 ) == ( std::pair<size_t, size_t>( 1, 4 ) ) );
    CHECK( VisibleSpan( { 0, 1 }, 5, 6 ) == ( std::pair<size_t, size_t>( 1, 2 ) ) );
    CHECK( VisibleSpan( {}, 0, 1 ) == ( std::pair<size_t, size_t>( 0, 0 ) ) );
    CHECK( std::isnan( SampleAt( { 2, 3 }, { 5, 5 }, 1 ) ) && SampleAt( { 2, 3 }, { 5, 5 }, 9 ) == 5 );

    // Historial: señal guardada desde 10, pantalla de 5 y presente en 30.
    HISTORY_VIEW view;
    CHECK( !view.Active() && view.Right( 30 ) == 30 );
    view.MoveTo( 22, 10, 5, 30 );
    CHECK( view.Active() && view.Right( 30 ) == 22 && view.Right( 40 ) == 22 );
    view.MoveTo( 3, 10, 5, 30 );
    CHECK( view.Right( 30 ) == 15 ); // no pasa de lo guardado
    view.MoveTo( 31, 10, 5, 30 );
    CHECK( !view.Active() ); // vuelve a seguir al presente
    view.MoveTo( 11, 10, 5, 12 );
    CHECK( !view.Active() ); // todavía no hay una pantalla completa que mirar

    PLOT_RANGE range = PadRange( -1, 1 );
    CHECK( SteadyRange( range, -0.9, 0.9 ).hi == range.hi );
    CHECK( SteadyRange( range, -0.9, 3 ).hi > 3 );
    CHECK( SteadyRange( range, -0.1, 0.1 ).hi < 0.2 );
}


static void TestSwitchFinger()
{
    SWITCH_FINGER finger;

    // Un clic cambia el contacto y se queda, sea pulsador o interruptor.
    CHECK( finger.Press( { "SW1", false, true }, 1.0 ) );
    CHECK( finger.Down() && finger.Ref() == "SW1" );
    CHECK( !finger.Release( 1.1 ) );
    CHECK( !finger.Down() );
    CHECK( !finger.Press( { "SW1", true, true }, 2.0 ) );
    CHECK( !finger.Release( 2.1 ) );

    // Un pulsador mantenido vuelve a como estaba; un interruptor no.
    CHECK( finger.Press( { "SW1", false, true }, 3.0 ) );
    CHECK( finger.Release( 4.0 ) && !finger.Before() );
    CHECK( finger.Press( { "SW2", false, false }, 5.0 ) );
    CHECK( !finger.Release( 6.0 ) );
    CHECK( !finger.Release( 9.0 ) );
}


static void TestBlasts()
{
    BLASTS blasts;
    CHECK( !blasts.Moving( 1.0 ) );
    blasts.Set( { "U1" }, 1.0 );
    CHECK( blasts.Moving( 1.5 ) );
    blasts.Set( { "U1", "R1" }, 5.0 );            // U1 ya había explotado
    CHECK( blasts.All().at( "U1" ) == 1.0 );
    CHECK( blasts.All().at( "R1" ) == 5.0 );
    CHECK( !blasts.Moving( 5.0 + BLASTS::LAST_S ) );
    blasts.Set( {}, 9.0 );
    CHECK( blasts.All().empty() );
}


void TestMovingParts()
{
    PART_DRAWING part;
    part.strokes = { { { { 2.54, 1.27 }, { -2.54, 1.27 } }, { { 2.54, 0.5 }, { -2.54, 0.5 } } },
                     { { { -5, 0 }, { -2.5, 0 } }, {}, 0.0, true } };
    CHECK( std::abs( part.strokes[0].At( 0.0 )[0].second - 1.27 ) < 1e-9 );
    CHECK( std::abs( part.strokes[0].At( 1.0 )[1].second - 0.5 ) < 1e-9 );
    CHECK( part.strokes[1].pin && part.strokes[1].At( 1.0 ) == part.strokes[1].from );

    // Uno que suelto ya conduce está en su sitio mientras conduce.
    SIM_SWITCH opener{ "SW3", true, true, true };
    CHECK( !opener.Moved() );
    opener.closed = false;
    CHECK( opener.Moved() );

    // Aparece quieto, baja sin saltos y puede volver a medio camino.
    CONTACT_TRAVEL travel;
    travel.Send( "SW1", false, 1.0 );
    CHECK( !travel.Moving( 1.0 ) && travel.At( "SW1", 1.0 ) == 0.0 );
    travel.Send( "SW1", true, 2.0 );
    CHECK( travel.Moving( 2.0 ) && travel.At( "SW1", 2.0 ) == 0.0 );
    const double half = travel.At( "SW1", 2.0 + CONTACT_TRAVEL::TRAVEL_S / 2 );
    CHECK( half > 0.4 && half < 0.6 );
    travel.Send( "SW1", true, 2.05 ); // el motor confirma lo que ya se ve
    CHECK( travel.At( "SW1", 2.2 ) == 1.0 && !travel.Moving( 2.2 ) );
    travel.Send( "SW1", false, 3.0 );
    travel.Send( "SW1", true, 3.0 + CONTACT_TRAVEL::TRAVEL_S / 2 );
    CHECK( travel.At( "SW1", 3.0 + CONTACT_TRAVEL::TRAVEL_S / 2 ) > 0.4 );
    CHECK( travel.At( "SW9", 0.0 ) == 0.0 );
}


static void TestLiveClock()
{
    // Datos cada 40 ms (a veces 80) y pantalla cada 16 ms: el avance no da saltos ni para.
    LIVE_CLOCK clock;
    clock.SetRate( 2.5e-3 );
    double latest = 0.0, before = 0.0, slowest = 1.0, fastest = 0.0;

    for( int ms = 0; ms < 6000; ms += 8 )
    {
        const double wall = ms / 1000.0;

        if( ms % 120 == 0 || ms % 120 == 40 )
            clock.Push( latest = wall * 2.5e-3, wall );

        if( ms % 16 )
            continue;

        const double at = clock.At( wall );
        CHECK( at <= latest && at >= before );

        if( ms > 1500 )
        {
            slowest = std::min( slowest, at - before );
            fastest = std::max( fastest, at - before );
        }

        before = at;
    }

    CHECK( slowest > 0.016 * 2.5e-3 * 0.55 );
    CHECK( fastest < 0.016 * 2.5e-3 * 1.45 );
    CHECK( latest - before < 0.3 * 2.5e-3 );

    // Si el cálculo no da abasto (a la mitad), también fluye.
    slowest = 1.0;

    for( int ms = 6000; ms < 12000; ms += 8 )
    {
        const double wall = ms / 1000.0;

        if( ms % 40 == 0 )
            clock.Push( latest += 0.04 * 1.25e-3, wall );

        if( ms % 16 )
            continue;

        const double at = clock.At( wall );

        if( ms > 9000 )
            slowest = std::min( slowest, at - before );

        before = at;
    }

    CHECK( slowest > 0.016 * 1.25e-3 * 0.5 );

    // En pausa se ve lo último, y otra simulación empieza de cero.
    clock.SetPaused( true );
    CHECK( clock.At( 12.1 ) == latest );
    clock.SetPaused( false );
    clock.Push( 0.0, 12.2 );
    CHECK( clock.At( 12.3 ) == 0.0 );
}


static void TestFootprintPack()
{
    namespace fs = std::filesystem;
    using namespace AI_FP_PACK;

    fs::path root = fs::temp_directory_path()
                    / ( "ai_fp_pack_" + std::to_string( Ticks( fs::file_time_type::clock::now() ) ) );
    fs::path lib = root / "footprints" / "Mía.pretty";
    fs::path cache = root / "cache";
    fs::create_directories( lib );

    auto write = []( const fs::path& aFile, const std::string& aText )
    {
        std::ofstream( aFile, std::ios::binary ) << aText;
    };

    for( int i = 0; i < 10; ++i )
        write( lib / ( "R " + std::to_string( i ) + ".kicad_mod" ), "(footprint\r\n" + std::to_string( i ) + ")\n" );

    write( lib / "leeme.txt", "no" );

    std::vector<ITEM>        items;
    std::vector<std::string> texts;
    CHECK( List( lib, items ) );
    CHECK( items.size() == 10 );

    for( const ITEM& item : items )
    {
        texts.emplace_back();
        CHECK( ReadAll( lib / item.name, item.size, texts.back() ) );
    }

    fs::path file = UserPath( cache, lib );
    PACK     pack;
    CHECK( file != UserPath( cache, root / "Otra.pretty" ) );
    CHECK( !pack.Load( file, items ) );
    CHECK( Save( file, items, texts ) );
    CHECK( pack.Load( file, items ) );
    CHECK( pack.Text( 3 ) == texts[3] );
    CHECK( Unix( pack.Text( 3 ) ) == "(footprint\n3)\n" );
    CHECK( std::distance( fs::directory_iterator( cache ), fs::directory_iterator() ) == 1 );

    // Misma medida y otra fecha, otro tamaño, un archivo menos: no vale.
    std::vector<ITEM> other = items;
    other[2].time += 1;
    CHECK( !pack.Load( file, other ) );
    other = items;
    other[2].size += 1;
    CHECK( !pack.Load( file, other ) );
    other = items;
    other.pop_back();
    CHECK( !pack.Load( file, other ) );
    other = items;
    other[9].name = "R 99.kicad_mod";
    CHECK( !pack.Load( file, other ) );

    // Cortado a medias o con basura.
    fs::path broken = cache / "roto.pack";
    fs::copy_file( file, broken );
    fs::resize_file( broken, fs::file_size( broken ) - 1 );
    CHECK( !pack.Load( broken, items ) );
    write( broken, std::string( 5000, 'x' ) );
    CHECK( !pack.Load( broken, items ) );

    // El que viene con el programa no lleva fechas: vale si nada es más nuevo.
    fs::path    shipped = ShippedPath( lib );
    std::string head = "KAIFP1 1 10\n", body;
    CHECK( shipped == root / "footprints-pack" / "Mía.pretty.pack" );

    for( size_t i = 0; i < items.size(); ++i )
    {
        head += std::to_string( items[i].size ) + " 0 " + Utf8( items[i].name ) + "\n";
        body += texts[i];
    }

    fs::create_directories( shipped.parent_path() );
    write( shipped, head + body );
    fs::last_write_time( shipped, fs::file_time_type::clock::now() + std::chrono::seconds( 5 ) );
    CHECK( pack.Load( shipped, items ) );
    CHECK( pack.Text( 9 ) == texts[9] );
    other = items;
    other[0].time = Ticks( fs::file_time_type::clock::now() + std::chrono::hours( 1 ) );
    CHECK( !pack.Load( shipped, other ) );

    CHECK( !List( root / "no existe", items ) );
    fs::remove_all( root );
}


void TestProbes()
{
    // El simulador y el esquema escriben distinto la misma red.
    CHECK( SameNet( "Net-(U1-EN)", "Net-_U1-EN_" ) );
    CHECK( SameNet( "/DAC", "DAC" ) );
    CHECK( SameNet( "/~{RESET}", "/_RESET" ) );
    CHECK( !SameNet( "/a/OUT", "/b/OUT" ) );
    CHECK( IsGroundNet( "GND" ) && IsGroundNet( "/gnd" ) && !IsGroundNet( "GNDX" ) );

    PROBE_SET set;
    set.Put( -1, { "/DAC", 0, 'o', true, 1, 2 } );
    set.Put( -1, { "R1", 0, 'a' } );
    set.Put( -1, { "DAC", 0, 'o', true, 5, 6 } ); // la misma red: se mueve, no se repite
    CHECK( set.All().size() == 2 );
    CHECK( set.All()[0].x == 5 );
    const SIM_PROBE chip{ "U1|/OUT", 0, 'a' };
    CHECK( chip.Part() == "U1" && chip.Through() == "/OUT" );
    CHECK( set.All()[1].Part() == "R1" && set.All()[1].Through().empty() );
    CHECK( !SameNet( "U1|/OUT", "U1|GND" ) && SameNet( "U1|Net-(U1-EN)", "U1|Net-_U1-EN_" ) );
    CHECK( set.Requests() == ( std::vector<std::string>{ "DAC", "i(R1)" } ) );

    set.Put( -1, { "R1" } ); // una red llamada como la pieza no es su corriente
    CHECK( set.All().size() == 3 );
    set.Put( 2, { "/DAC" } ); // llevarla donde ya hay otra deja una sola
    CHECK( set.All().size() == 2 );
    CHECK( set.Find( { "/DAC" } ) == 1 );
    set.Remove( 7 );
    set.Remove( 0 );
    CHECK( set.All().size() == 1 && set.All()[0].net == "/DAC" );

    // Con todas escondidas la pantalla lo dice; una sonda recién puesta se ve.
    CHECK( !set.AllHidden() && !PROBE_SET().AllHidden() );
    set.All()[0].hidden = true;
    CHECK( set.AllHidden() );
    set.Put( -1, { "/ADC" } );
    CHECK( !set.AllHidden() );

    const SEGMENT_HIT hit = NearestOnSegment( 5, 3, 0, 0, 10, 0 );
    CHECK( hit.x == 5 && hit.y == 0 && hit.distance == 3 );
    CHECK( NearestOnSegment( 13, 4, 0, 0, 10, 0 ).distance == 5 );
    CHECK( NearestOnSegment( 3, 4, 0, 0, 0, 0 ).distance == 5 );
}


void TestWrapGaps()
{
    auto width = []( const std::string& aLine ) { return static_cast<int>( aLine.size() ); };

    for( const std::string text : { "uno dos tres cuatro", "uno\ndos tres cuatro\n\ncinco",
                                    "a\n\n\nb c", "palabralarguisima y mas", "\nx", "" } )
    {
        const std::vector<std::string> lines = WrapText( text, 9, width );
        const std::vector<std::string> gaps = WrapGaps( text, lines );
        std::string                    joined;

        for( size_t i = 0; i < lines.size(); ++i )
            joined += gaps[i] + lines[i];

        CHECK( joined == text );
    }
}


void TestPushOut()
{
    using AT = std::pair<int, int>;
    CHECK( PushOut( 190, 150, 100, 100, 200, 200, 800, 600, 20 ) == AT( 220, 150 ) );    // por el lado más cercano
    CHECK( PushOut( 110, 150, 100, 100, 200, 200, 800, 600, 20 ) == AT( 80, 150 ) );
    CHECK( PushOut( 15, 140, 10, 100, 200, 200, 800, 600, 20 ) == AT( 15, 80 ) );        // a la izquierda no cabe
    CHECK( PushOut( 700, 300, -50, -50, 900, 700, 800, 600, 20 ) == AT( 798, 300 ) );    // la pieza llena la vista
}


void TestProjects()
{
    CHECK( SafeProjectName( "Sensor temperatura" ) == "Sensor temperatura" );
    CHECK( SafeProjectName( " ../..\\malo:1* " ) == "malo_1_" );
    CHECK( SafeProjectName( "Señal v1.2." ) == "Señal v1.2" );
    CHECK( SafeProjectName( ".." ).empty() );
    CHECK( SafeProjectName( " / " ).empty() );

    // Las columnas: la lista estrecha, y el chat un poco más de la mitad de lo que queda.
    CHECK( FitColumns( 1451, true ).projects == 270 && FitColumns( 1451, true ).chat == 614 );
    CHECK( FitColumns( 1451, true, false ).chat == 1181 );
    CHECK( FitColumns( 700, true ).chat == 300 && FitColumns( 2600, true ).chat == 900 );
}


static void testModelList()
{
    CHECK( ModelName( "anthropic/claude-opus-5-5" ) == "Claude Opus 5.5" );
    CHECK( ModelName( "gpt-6.2-sol" ) == "GPT 6.2 Sol" );
    CHECK( ModelName( "gemini-4-helium" ) == "Gemini 4 Helium" );
    CHECK( ModelName( "qwen3:8b" ) == "Qwen3 8b" );
    CHECK( ModelName( "" ).empty() );
    CHECK( ModelName( "/" ) == "/" );

    using KIND = PICK_ROW::KIND;
    const std::vector<PICK_ROW> rows = {
        { KIND::HEADER, "Recientes" },
        { KIND::MODEL, "Gemini 4 Neon", "Google", "gemini", "gemini-4-neon" },
        { KIND::HEADER, "Google Gemini" },
        { KIND::MODEL, "Gemini 4 Neon", "", "gemini", "gemini-4-neon" },
        { KIND::MODEL, "Gemini 4 Helium", "", "gemini", "gemini-4-helium" },
        { KIND::NOTE, "Pidiendo la lista" },
        { KIND::HEADER, "Conectar otro proveedor" },
        { KIND::ACTION, "OpenAI", "Clave de API", "openai", "connect" },
    };

    CHECK( FilterRows( rows, "  " ).size() == rows.size() );
    CHECK( FilterRows( rows, "NEON" ).size() == 2 );            // un reciente no sale dos veces
    CHECK( FilterRows( rows, "gemini helium" ).size() == 2 );
    CHECK( FilterRows( rows, "clave" ).size() == 2 );
    CHECK( FilterRows( rows, "nada de esto" ).empty() );

    const std::vector<PICK_ROW> flash = { { KIND::HEADER, "Gemini" },
                                          { KIND::MODEL, "Gemini 2.5 Flash Lite", "", "gemini", "a" },
                                          { KIND::MODEL, "Gemini 2.5 Flash", "", "gemini", "b" } };
    CHECK( FilterRows( flash, "2.5  FLASH" )[1].value == "b" ); // lo que se escribió entero, primero
    CHECK( FilterRows( flash, "gemini" )[1].value == "a" );
    CHECK( NextPickable( rows, -1, 1 ) == 1 );
    CHECK( NextPickable( rows, 4, 1 ) == 7 );
    CHECK( NextPickable( rows, 1, -1 ) == 7 );
    CHECK( NextPickable( {}, -1, 1 ) == -1 );
    CHECK( NextPickable( { { KIND::NOTE, "x" } }, 0, 1 ) == -1 );

    // Un grupo plegado no enseña los suyos hasta que se buscan.
    std::vector<PICK_ROW> folded = flash;
    folded[0].closed = folded[1].closed = folded[2].closed = true;
    CHECK( FilterRows( folded, "" ).size() == 1 );
    CHECK( FilterRows( folded, "lite" ).size() == 2 );
    CHECK( !FilterRows( folded, "lite" )[0].closed );
    CHECK( IsFreeModel( "qwen/qwen3-coder:free" ) && !IsFreeModel( "gemini-4-neon" ) && !IsFreeModel( "-free" ) );

    RECENT_MODELS stars;
    CHECK( ToggleModel( stars, "gemini", "a" ) && stars.size() == 1 );
    CHECK( !ToggleModel( stars, "gemini", "a" ) && stars.empty() );

    RECENT_MODELS recents = ParseRecents( "gemini|a;;|b;openai|;ollama|qwen3:8b" );
    CHECK( recents.size() == 2 );
    PushRecent( recents, "ollama", "qwen3:8b" );
    CHECK( SerializeRecents( recents ) == "ollama|qwen3:8b;gemini|a" );

    for( const char* model : { "1", "2", "3", "4", "5" } )
        PushRecent( recents, "p", model );

    PushRecent( recents, "p", "" );
    CHECK( recents.size() == 4 && recents.front().second == "5" );
}


static void TestBench()
{
    // La cámara encuadra todo, y un punto de la pantalla vuelve al mismo sitio.
    BENCH_CAMERA camera;
    BOX3         all;
    all.Add( V3{ -40, 0, -30 } );
    all.Add( V3{ 160, 25, 90 } );

    for( float wide : { 1600.0f, 500.0f } )
    {
        camera.Frame( all, wide, 900 );

        for( const V3& corner : { V3{ -40, 0, -30 }, V3{ 160, 25, 90 }, V3{ 160, 0, -30 }, V3{ -40, 25, 90 } } )
        {
            const auto at = camera.Screen( corner, wide, 900 );
            CHECK( at && ( *at )[0] > 0 && ( *at )[0] < wide && ( *at )[1] > 0 && ( *at )[1] < 900 );
        }
    }

    // Un cable va de pin a pin, sin atravesar la mesa.
    const CABLE_END a{ { 0, 8, 0 }, { 0, 0, 1 } }, b{ { 120, 12, 60 }, { -1, 0, 0 } };
    const auto      path = CablePath( a, b, 0.95f );
    CHECK( path.size() > 4 );
    CHECK( Length( path.front() - a.at ) < 0.01f && Length( path.back() - b.at ) < 0.01f );

    for( const V3& p : path )
        CHECK( p.y > 0 );

    // Y por encima de lo que haya en medio.
    for( const V3& p : CablePath( a, b, 0.95f, 72, []( const V3& q ) { return q.x > 40 && q.x < 80 ? 20.0f : 0.0f; } ) )
        CHECK( p.x <= 40 || p.x >= 80 || p.y > 20 );

    const BENCH_MESH tube = TubeMesh( path, 0.95f, Paint( 0xD23A2E ) );
    CHECK( !tube.points.empty() && tube.all.low.y > -0.01f );

    // Un motor grande se ve más grande; el de escobillas tiene dos cables y el brushless, tres.
    CHECK( MotorScale( 24, 20 ) > MotorScale( 6, 1.5 ) );
    CHECK( MakeMotor( false, 1 ).ends.size() == 2 && MakeMotor( true, 1 ).ends.size() == 3 );
    CHECK( MakeMotor( false, 1 ).body.all.low.y > -0.01f );

    // Cada borne del ESC tiene su sitio, por fuera de la placa y sin repetir.
    for( int outputs : { 1, 2, 4 } )
    {
        const MOTOR_MODEL esc = MakeEsc( outputs );
        CHECK( esc.ends.size() == EscPins( outputs ).size() && esc.ends.size() == size_t( 2 + 4 * outputs ) );
        CHECK( esc.body.all.low.y > -0.01f );

        for( size_t k = 0; k < esc.ends.size(); ++k )
        {
            for( size_t n = 0; n < k; ++n )
                CHECK( Length( esc.ends[k].at - esc.ends[n].at ) > 2 );
        }
    }

    CHECK( EscPins( 4 ).back() == "C4" );
}


static void TestWorkView()
{
    CHECK( PlanShare( {}, 0.5 ) < 0 );
    CHECK( PlanShare( { { "a", 'd' }, { "b", 'n' }, { "c", 't' }, { "d", 't' } }, 0.5 ) == 0.375 );
    CHECK( PlanShare( { { "a", 'd' }, { "b", 't' } }, 0.9 ) == 0.5 );
    CHECK( PlanShare( { { "a", 'd' } }, 0.0 ) == 1.0 );

    CHECK( MarkScale( 0.02 ) == 1.0 );
    CHECK( MarkScale( 0.15 ) < 0.8 );
    CHECK( MarkScale( 5.0 ) == 0.5 );

    const std::vector<unsigned char> wave = ChimeWave( { 660.0, 990.0 } );
    CHECK( wave.size() > 44 && std::string( wave.begin(), wave.begin() + 4 ) == "RIFF" );
    CHECK( wave.size() == 8u + wave[4] + ( wave[5] << 8 ) + ( wave[6] << 16 ) );
    CHECK( wave[44] == 0 && wave[45] == 0 );
}


static void TestReadSheet()
{
    const std::string text = R"((kicad_sch (version 20250114)
  (lib_symbols (symbol "Device:R"
    (symbol "R_0_1" (rectangle (start -1 -2.5) (end 1 2.5)))
    (symbol "R_1_1" (pin passive line (at 0 3.8 270) (length 1.3)) (pin passive line (at 0 -3.8 90) (length 1.3)))
    (symbol "R_2_1" (rectangle (start -50 -50) (end 50 50)))))
  (symbol (lib_id "Device:R") (at 100 50 0) (unit 1)
    (property "Reference" "R1") (property "Value" "10k") (property "Description" "Resistencia \"fina\""))
  (symbol (lib_id "Device:R") (at 20 30 90) (unit 1) (property "Reference" "R2") (property "Value" "1k"))
  (symbol (lib_id "Device:R") (at 1 1 0) (unit 1) (property "Reference" "#PWR01"))
  (sheet (at 120 40) (size 30 20) (property "Sheetname" "Radio") (property "Sheetfile" "Radio.kicad_sch"))
  (sheet (at 60 40) (size 30 20) (property "Sheetname" "Motores") (property "Sheetfile" "hojas/Motores.kicad_sch"))))";
    const SHEET_INFO info = ReadSheet( text );

    CHECK( info.links.size() == 2 );
    CHECK( info.links.size() == 2 && info.links[0].name == "Motores" && info.links[0].file == "hojas/Motores.kicad_sch" );
    CHECK( info.links.size() == 2 && info.links[1].box.Has( 135, 50 ) && !info.links[1].box.Has( 100, 50 ) );

    // Sin los símbolos de alimentación ni los dibujos de otra unidad.
    CHECK( info.parts.size() == 2 );

    if( info.parts.size() == 2 )
    {
        CHECK( info.parts[0].ref == "R1" && info.parts[0].value == "10k" && info.parts[0].about == "Resistencia \"fina\"" );
        CHECK( info.parts[0].box.Has( 100, 53 ) && !info.parts[0].box.Has( 103, 50 ) );
        CHECK( info.parts[1].box.Has( 23, 30 ) && !info.parts[1].box.Has( 20, 33 ) );   // girada 90°
    }

    // Un archivo a medio escribir o que no es una hoja no rompe nada.
    CHECK( ReadSheet( "" ).links.empty() );
    CHECK( ReadSheet( "(kicad_pcb (sheet (at 1 1) (size 2 2)))" ).links.empty() );
    CHECK( ReadSheet( text.substr( 0, text.size() / 2 ) ).links.empty() );
    CHECK( ReadSheet( ")))(kicad_sch (symbol) (sheet (at)) \"" ).parts.empty() );
}


int main()
{
    TestBench();
    testModelList();
    SIM_RESULT result;
    result.traces = { { "out", "V", {}, {} }, { "in", "V", {}, {}, false },
                      { "R1", "A", {}, {} }, { "out2", "dB", {}, {} } };
    CHECK( result.TraceOf( { "/OUT" } ) == 0 );
    CHECK( result.TraceOf( { "R1", 0, 'a' } ) == 2 );
    CHECK( result.TraceOf( { "R1" } ) == -1 );
    CHECK( result.TraceOf( { "out2" } ) == 3 );
    TestProbes();
    TestContrast();
    TestPaletteReadable();
    TestWrapBasic();
    TestWrapNewlines();
    TestWrapLongWord();
    TestWrapUtf8();
    TestWrapNoWidth();
    TestIssueColours();
    TestPaneState();
    TestItemsToHide();
    TestFitPanelHeight();
    TestLineBuffer();
    TestKeyValues();
    TestProblems();
    TestHitMark();
    TestClusterMarks();
    TestClickKey();
    TestHistory();
    TestFormatEng();
    TestTicks();
    TestStats();
    TestComponents();
    TestFabrication();
    TestFirmware();
    TestModules();
    TestPlainFromMarkdown();
    TestMarkdownBlocks();
    TestTraceLoader();
    TestScrollThumb();
    TestLabels();
    TestLiveScope();
    TestBlasts();
    TestMovingParts();
    TestLiveClock();
    TestSwitchFinger();
    TestFootprintPack();
    TestWrapGaps();
    TestProjects();
    TestPushOut();
    TestWorkView();
    TestReadSheet();

    if( g_failures )
    {
        std::fprintf( stderr, "%d de %d comprobaciones fallaron\n", g_failures, g_checks );
        return EXIT_FAILURE;
    }

    std::printf( "%d comprobaciones correctas\n", g_checks );
    return EXIT_SUCCESS;
}
