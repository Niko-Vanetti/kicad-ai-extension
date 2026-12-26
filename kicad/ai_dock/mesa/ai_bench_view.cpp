/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include <kicad_gl/kiglu.h> // tiene que ir la primera

#include "ai_bench_view.h"

#include "ai_dock_theme.h"

#include <kicad_gl/gl_context_mgr.h>
#include <pgm_base.h>

#include <wx/dcclient.h>
#include <wx/graphics.h>
#include <wx/image.h>
#include <wx/log.h>

#include <algorithm>

namespace AI_DOCK
{

namespace
{

constexpr int   SHADOW = 2048;
constexpr int   FRAME_MS = 33;
constexpr int   PIN_REACH = 15;       ///< a cuántos píxeles de un pin ya se elige
constexpr float CABLE_RADIUS = 0.95f;        ///< radio del forro, mm
constexpr long  PULSE_MS = 650;

enum MODE { TEXTURE, GLOW, RING, FRAME, DOT };

const char* SOLID_VERTEX = R"(#version 120
attribute vec3 aPoint;
attribute vec3 aNormal;
uniform mat4 uModel;
uniform mat4 uWhole;
uniform mat4 uLight;
varying vec3 vPoint;
varying vec3 vNormal;
varying vec4 vShade;
void main()
{
    vec4 world = uModel * vec4( aPoint, 1.0 );
    vPoint = world.xyz;
    vNormal = mat3( uModel ) * aNormal;
    vShade = uLight * world;
    gl_Position = uWhole * world;
}
)";

// Luz del cielo y de la mesa, una principal con sombra y su brillo.
const char* SOLID_FRAGMENT = R"(#version 120
uniform vec4 uColor;
uniform float uShine;
uniform vec3 uEye;
uniform vec3 uSun;
uniform vec3 uGlow;
uniform vec3 uBack;
uniform float uTable;
uniform float uReach;
uniform vec3 uCenter;
uniform float uShadows;
uniform sampler2DShadow uShadowMap;
varying vec3 vPoint;
varying vec3 vNormal;
varying vec4 vShade;

float lit( float slope )
{
    vec3 at = vShade.xyz / vShade.w * 0.5 + 0.5;
    if( uShadows < 0.5 || at.x < 0.0 || at.x > 1.0 || at.y < 0.0 || at.y > 1.0 || at.z > 1.0 )
        return 1.0;
    float bias = 0.0006 + 0.0016 * ( 1.0 - slope );
    float sum = 0.0;
    for( int x = -2; x <= 2; ++x )
        for( int y = -2; y <= 2; ++y )
            sum += shadow2D( uShadowMap, vec3( at.xy + vec2( float( x ), float( y ) ) * 1.3 / 2048.0, at.z - bias ) ).r;
    return sum / 25.0;
}

void main()
{
    vec3 n = normalize( vNormal );
    vec3 eye = normalize( uEye - vPoint );
    if( dot( n, eye ) < 0.0 )
        n = -n;
    vec3 base = uColor.rgb;
    float slope = max( dot( n, uSun ), 0.0 );
    float open = lit( slope );

    if( uTable > 0.5 )
    {
        // La mesa: una rejilla fina de 10 mm que se pierde hacia el fondo.
        vec2 grid = abs( fract( vPoint.xz / 10.0 - 0.5 ) - 0.5 ) / fwidth( vPoint.xz / 10.0 );
        vec2 wide = abs( fract( vPoint.xz / 50.0 - 0.5 ) - 0.5 ) / fwidth( vPoint.xz / 50.0 );
        float line = ( 1.0 - min( min( grid.x, grid.y ), 1.0 ) ) * 0.10 + ( 1.0 - min( min( wide.x, wide.y ), 1.0 ) ) * 0.16;
        float gap = length( vPoint.xz - uCenter.xz ) / uReach;
        vec3 color = mix( base, uColor.a > 0.5 ? vec3( 1.0 ) : vec3( 0.0 ), line * max( 0.0, 1.0 - gap * 1.4 ) );
        color *= mix( 0.42, 1.0, open );
        color = mix( color, uBack, smoothstep( 0.25, 1.0, gap ) );
        gl_FragColor = vec4( pow( color, vec3( 1.0 / 2.2 ) ), 1.0 );
        return;
    }

    vec3 sky = mix( vec3( 0.20, 0.19, 0.18 ), vec3( 0.50, 0.54, 0.60 ), n.y * 0.5 + 0.5 );
    vec3 middle = normalize( uSun + eye );
    float spark = pow( max( dot( n, middle ), 0.0 ), mix( 18.0, 90.0, uShine ) ) * uShine * open;
    float edge = pow( 1.0 - max( dot( n, eye ), 0.0 ), 4.0 ) * ( 0.10 + 0.35 * uShine );
    vec3 color = base * ( sky + vec3( 1.05, 1.0, 0.94 ) * slope * open ) + vec3( spark ) + sky * edge + uGlow;
    gl_FragColor = vec4( pow( color / ( 1.0 + max( color - 0.8, 0.0 ) * 0.5 ), vec3( 1.0 / 2.2 ) ), uColor.a );
}
)";

const char* FLAT_VERTEX = R"(#version 120
attribute vec3 aPoint;
uniform mat4 uWhole;
varying vec2 vAt;
void main()
{
    vAt = aPoint.xy;
    gl_Position = uWhole * vec4( aPoint.xy - 0.5, 0.0, 1.0 );
}
)";

const char* FLAT_FRAGMENT = R"(#version 120
uniform vec4 uColor;
uniform int uMode;
uniform vec2 uSize;
uniform float uLine;
uniform sampler2D uTexture;
varying vec2 vAt;
void main()
{
    float r = length( vAt - 0.5 ) * 2.0;
    if( uMode == 0 )
        gl_FragColor = texture2D( uTexture, vec2( vAt.x, 1.0 - vAt.y ) ) * vec4( 1.0, 1.0, 1.0, uColor.a );
    else if( uMode == 1 )
        gl_FragColor = vec4( uColor.rgb, uColor.a * ( pow( max( 0.0, 1.0 - r ), 2.4 ) + 0.55 * smoothstep( 0.22, 0.0, r ) ) );
    else if( uMode == 2 )
        gl_FragColor = vec4( uColor.rgb, uColor.a * smoothstep( uLine, 0.0, abs( r - 1.0 + uLine ) ) );
    else if( uMode == 3 )
    {
        vec2 q = abs( ( vAt - 0.5 ) * uSize ) - uSize * 0.5 + vec2( 5.0 );
        float d = length( max( q, 0.0 ) ) + min( max( q.x, q.y ), 0.0 ) - 5.0 + uLine;
        float soft = fwidth( d );
        gl_FragColor = vec4( uColor.rgb, uColor.a * ( smoothstep( uLine * 0.5 + soft, uLine * 0.5, abs( d ) )
                                                      + 0.10 * step( d, 0.0 ) ) );
    }
    else
    {
        float soft = fwidth( r );
        vec3 color = mix( uColor.rgb, vec3( 1.0 ), smoothstep( 0.66 - soft, 0.66 + soft, r ) );
        gl_FragColor = vec4( color, uColor.a * smoothstep( 1.0, 1.0 - 2.0 * soft, r ) );
    }
}
)";


unsigned Program( const char* aVertex, const char* aFragment, wxString& aWhy )
{
    const unsigned program = glCreateProgram();

    for( const auto& [kind, source] : { std::pair( GL_VERTEX_SHADER, aVertex ), std::pair( GL_FRAGMENT_SHADER, aFragment ) } )
    {
        const unsigned shader = glCreateShader( kind );
        glShaderSource( shader, 1, &source, nullptr );
        glCompileShader( shader );
        int ok = 0;
        glGetShaderiv( shader, GL_COMPILE_STATUS, &ok );

        if( !ok )
        {
            char text[600] = {};
            glGetShaderInfoLog( shader, sizeof( text ) - 1, nullptr, text );
            aWhy = wxString::FromUTF8( text );
        }

        glAttachShader( program, shader );
        glDeleteShader( shader );
    }

    glBindAttribLocation( program, 0, "aPoint" );
    glBindAttribLocation( program, 1, "aNormal" );
    glLinkProgram( program );
    int ok = 0;
    glGetProgramiv( program, GL_LINK_STATUS, &ok );

    if( !ok && aWhy.IsEmpty() )
        aWhy = T( "no se pudo enlazar" );

    return program;
}


wxGLAttributes Pixels()
{
    wxGLAttributes best;
    best.PlatformDefaults().RGBA().DoubleBuffer().Depth( 24 ).SampleBuffers( 1 ).Samplers( 4 ).EndList();

    if( wxGLCanvas::IsDisplaySupported( best ) )
        return best;

    wxGLAttributes plain;
    plain.PlatformDefaults().RGBA().DoubleBuffer().Depth( 24 ).EndList();
    return plain;
}


wxString W( const std::string& aText )
{
    return wxString::FromUTF8( aText );
}


bool IsGround( const std::string& aNet )
{
    const wxString net = W( aNet ).AfterLast( '/' ).Upper();
    return net.StartsWith( wxS( "GND" ) ) || net.StartsWith( wxS( "VSS" ) ) || net.EndsWith( wxS( "GND" ) );
}


bool IsSupply( const std::string& aNet )
{
    const wxString net = W( aNet ).AfterLast( '/' ).Upper();
    return net.StartsWith( wxS( "+" ) ) || net.StartsWith( wxS( "VCC" ) ) || net.StartsWith( wxS( "VDD" ) )
           || net.StartsWith( wxS( "VBAT" ) ) || net.StartsWith( wxS( "VBUS" ) ) || net.StartsWith( wxS( "VIN" ) );
}


/// El forro como se elige en el taller: negro la tierra, rojo la alimentación y colores el resto.
uint32_t CableHex( const std::string& aNet, const std::string& aOther, size_t aOrder )
{
    if( IsGround( aNet ) || IsGround( aOther ) )
        return 0x2E3136;

    if( IsSupply( aNet ) || IsSupply( aOther ) )
        return 0xD23A2E;

    static const uint32_t others[] = { 0x2F7FD6, 0xE9B321, 0x37A35B, 0xE8752A, 0x8C5BD0, 0xE8E8E4 };
    return others[aOrder % std::size( others )];
}

} // namespace


M4 BENCH_ITEM::Place() const
{
    static const struct { float angle; V3 axis; } ways[] = { { 0, { 1, 0, 0 } },  { 90, { 0, 0, 1 } },  { -90, { 0, 0, 1 } },
                                                             { 90, { 1, 0, 0 } }, { -90, { 1, 0, 0 } }, { 180, { 1, 0, 0 } } };
    const auto& way = ways[std::clamp( lay, 0, 5 )];
    const M4    laid = M4::Turn( way.angle, way.axis );
    const BOX3  now = box.Moved( laid );
    const V3    base{ now.Center().x, now.low.y, now.Center().z };
    return M4::Move( at ) * M4::Turn( turn, { 0, 1, 0 } ) * M4::Move( base * -1 ) * laid;
}


BENCH_VIEW::BENCH_VIEW( wxWindow* aParent ) :
        wxGLCanvas( aParent, Pixels(), wxID_ANY, wxDefaultPosition, wxDefaultSize,
                    wxFULL_REPAINT_ON_RESIZE | wxWANTS_CHARS )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetMinSize( FromDIP( wxSize( 320, 240 ) ) );
    m_timer.SetOwner( this );

    Bind( wxEVT_PAINT, &BENCH_VIEW::onPaint, this );
    Bind( wxEVT_ERASE_BACKGROUND, []( wxEraseEvent& ) {} );
    Bind( wxEVT_TIMER, &BENCH_VIEW::onTimer, this );
    Bind( wxEVT_MOUSEWHEEL, &BENCH_VIEW::onWheel, this );
    Bind( wxEVT_KEY_DOWN, &BENCH_VIEW::onKey, this );
    Bind( wxEVT_MOUSE_CAPTURE_LOST, [this]( wxMouseCaptureLostEvent& ) { release(); m_drag = DRAG::NONE; } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_UP, wxEVT_LEFT_DCLICK, wxEVT_RIGHT_DOWN,
                              wxEVT_RIGHT_UP, wxEVT_MIDDLE_DOWN, wxEVT_MIDDLE_UP, wxEVT_LEAVE_WINDOW } )
    {
        Bind( type, &BENCH_VIEW::onMouse, this );
    }
}


BENCH_VIEW::~BENCH_VIEW()
{
    m_timer.Stop();
    GL_CONTEXT_MANAGER* contexts = Pgm().GetGLContextManager();

    // Al borrar el contexto se va con él todo lo que se subió.
    if( m_context && contexts )
        contexts->DestroyCtx( m_context );
}


// ----------------------------------------------------------------------- lo que hay

BENCH_VIEW::ENTRY* BENCH_VIEW::entry( const std::string& aName )
{
    auto it = m_items.find( aName );
    return it == m_items.end() ? nullptr : &it->second;
}


const BENCH_ITEM* BENCH_VIEW::Item( const std::string& aName ) const
{
    auto it = m_items.find( aName );
    return it == m_items.end() ? nullptr : &it->second.item;
}


void BENCH_VIEW::SetItem( BENCH_ITEM aItem )
{
    ENTRY& entry = m_items[aItem.name];
    m_gone.push_back( std::exchange( entry.body, {} ) );
    m_gone.push_back( std::exchange( entry.rotor, {} ) );
    entry.item = std::move( aItem );
    entry.fresh = true;

    for( CABLE& cable : m_cables )
        cable.dirty = true;

    Refresh();
}


void BENCH_VIEW::Move( const std::string& aName, const V3& aAt, float aTurn, int aLay )
{
    if( ENTRY* e = entry( aName ) )
    {
        e->item.at = aAt;
        e->item.turn = aTurn;
        e->item.lay = aLay;

        for( CABLE& cable : m_cables )
            cable.dirty = true;

        Refresh();
    }
}


void BENCH_VIEW::SetLook( const std::string& aName, const std::string& aLabel, bool aOff, bool aClear )
{
    if( ENTRY* e = entry( aName ) )
    {
        e->item.label = aLabel;
        e->item.off = aOff;
        e->item.clear = aClear;
        Refresh();
    }
}


void BENCH_VIEW::Remove( const std::string& aName )
{
    if( ENTRY* e = entry( aName ) )
    {
        m_gone.push_back( e->body );
        m_gone.push_back( e->rotor );
        m_items.erase( aName );

        for( CABLE& cable : m_cables )
            cable.dirty = true;
    }

    if( m_selected == aName )
        Select( {} );

    Refresh();
}


void BENCH_VIEW::Clear()
{
    while( !m_items.empty() )
        Remove( std::string( m_items.begin()->first ) );

    SetWires( {} );
    m_pinFrom.clear();
    m_fit = true;
}


void BENCH_VIEW::SetWires( std::vector<BENCH_WIRE> aWires )
{
    for( CABLE& cable : m_cables )
        m_gone.push_back( cable.mesh );

    m_cables.clear();

    for( BENCH_WIRE& wire : aWires )
    {
        CABLE cable;
        cable.wire = std::move( wire );
        m_cables.push_back( std::move( cable ) );
    }

    Refresh();
}


void BENCH_VIEW::Fit()
{
    BOX3 all;

    for( const auto& [name, e] : m_items )
        all.Add( e.item.box.Moved( e.item.Place() ) );

    m_camera.Frame( all, std::max( 1, GetClientSize().x ), std::max( 1, GetClientSize().y ) );
    m_fit = m_items.empty();
    Refresh();
}


void BENCH_VIEW::Select( const std::string& aWhat )
{
    if( aWhat == m_selected )
        return;

    m_selected = aWhat;
    Refresh();

    if( OnSelect )
        OnSelect();
}


// ----------------------------------------------------------------------- lo que pasa

void BENCH_VIEW::SetRunning( bool aRunning, double aRate )
{
    m_running = aRunning;
    m_rate = aRate > 0 ? aRate : 1;

    if( aRunning && !m_timer.IsRunning() )
    {
        m_last = m_clock.Time();
        m_timer.Start( FRAME_MS );
    }
    else if( !aRunning )
    {
        m_timer.Stop();
        release();
    }

    Refresh();
}


void BENCH_VIEW::SetMotor( const std::string& aRef, double aRpm, const std::string& aText, const std::string& aState )
{
    if( ENTRY* e = entry( aRef ) )
    {
        e->rpm = aRpm;
        e->text = aText;
        e->state = aState;
    }
}


void BENCH_VIEW::SetLed( const std::string& aBoard, const std::string& aRef, double aAmps )
{
    if( ENTRY* e = entry( aBoard ) )
        e->glow[aRef] = LedGlow( aAmps );
}


void BENCH_VIEW::SetSwitch( const std::string& aBoard, const std::string& aRef, bool aClosed )
{
    if( ENTRY* e = entry( aBoard ) )
        e->closed[aRef] = aClosed;
}


void BENCH_VIEW::SetBurnt( const std::string& aBoard, const std::string& aRef, const std::string& aWhat )
{
    if( ENTRY* e = entry( aBoard ) )
        e->burnt[aRef] = aWhat;

    Refresh();
}


void BENCH_VIEW::Packet( const std::string& aFrom, const std::vector<std::string>& aTo )
{
    const long now = m_clock.Time();

    // Con cien paquetes por segundo, uno de cada tanto basta para verlos ir.
    for( const PULSE& pulse : m_pulses )
    {
        if( pulse.from == aFrom && now - pulse.start < 220 )
            return;
    }

    m_pulses.push_back( { aFrom, {}, now } );

    for( const std::string& to : aTo )
        m_pulses.push_back( { aFrom, to, now } );
}


void BENCH_VIEW::Rest()
{
    for( auto& [name, e] : m_items )
    {
        e.rpm = 0;
        e.text.clear();
        e.state.clear();
        e.glow.clear();
        e.closed.clear();
        e.burnt.clear();
    }

    m_pulses.clear();
    Refresh();
}


void BENCH_VIEW::onTimer( wxTimerEvent& )
{
    const long   now = m_clock.Time();
    const double dt = std::min( 200L, now - m_last ) / 1000.0;
    m_last = now;
    bool moves = !m_pulses.empty();

    for( auto& [name, e] : m_items )
    {
        e.angle = std::fmod( e.angle + e.rpm * 6 * dt * m_rate, 360.0 );
        moves = moves || std::abs( e.rpm ) > 0.05;
    }

    if( moves && IsShownOnScreen() )
        Refresh();
}


// ----------------------------------------------------------------------- dibujo

bool BENCH_VIEW::prepare()
{
    if( m_ready )
        return true;

    wxString why;

    if( !gladLoaderLoadGL() || !GLAD_GL_VERSION_2_1 )
    {
        why = T( "hace falta OpenGL 2.1" );
    }
    else
    {
        m_solid = Program( SOLID_VERTEX, SOLID_FRAGMENT, why );
        m_flat = Program( FLAT_VERTEX, FLAT_FRAGMENT, why );
    }

    if( !why.IsEmpty() )
    {
        m_broken = true;

        if( OnFail )
            CallAfter( [this, why]() { OnFail( T( "La tarjeta gráfica no puede dibujar la mesa: " ) + why ); } );

        return false;
    }

    const float quad[] = { 0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 0, 0, 1, 1, 0, 0, 1, 0 };
    glGenBuffers( 1, &m_quad );
    glBindBuffer( GL_ARRAY_BUFFER, m_quad );
    glBufferData( GL_ARRAY_BUFFER, sizeof( quad ), quad, GL_STATIC_DRAW );

    if( GLAD_GL_VERSION_3_0 )
    {
        glGenTextures( 1, &m_shadowMap );
        glBindTexture( GL_TEXTURE_2D, m_shadowMap );
        glTexImage2D( GL_TEXTURE_2D, 0, GL_DEPTH_COMPONENT24, SHADOW, SHADOW, 0, GL_DEPTH_COMPONENT, GL_FLOAT, nullptr );
        glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR );
        glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR );
        glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE );
        glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE );
        glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_COMPARE_MODE, GL_COMPARE_REF_TO_TEXTURE );
        glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_COMPARE_FUNC, GL_LEQUAL );
        glGenFramebuffers( 1, &m_shadowTarget );
        glBindFramebuffer( GL_FRAMEBUFFER, m_shadowTarget );
        glFramebufferTexture2D( GL_FRAMEBUFFER, GL_DEPTH_ATTACHMENT, GL_TEXTURE_2D, m_shadowMap, 0 );
        glDrawBuffer( GL_NONE );
        glReadBuffer( GL_NONE );

        // Sin sombras se ve igual de bien lo demás.
        if( glCheckFramebufferStatus( GL_FRAMEBUFFER ) != GL_FRAMEBUFFER_COMPLETE )
        {
            glDeleteFramebuffers( 1, &m_shadowTarget );
            m_shadowTarget = 0;
        }

        glBindFramebuffer( GL_FRAMEBUFFER, 0 );
    }

    m_ready = true;
    return true;
}


void BENCH_VIEW::upload( GPU_MESH& aTo, const BENCH_MESH& aFrom )
{
    if( aFrom.points.empty() )
        return;

    std::vector<uint32_t> index;
    aTo.ranges.clear();

    for( const MESH_GROUP& group : aFrom.groups )
    {
        aTo.ranges.push_back( { group.color, group.shine, group.ref, static_cast<int>( index.size() ),
                                static_cast<int>( group.index.size() ) } );
        index.insert( index.end(), group.index.begin(), group.index.end() );
    }

    if( !aTo.points )
    {
        glGenBuffers( 1, &aTo.points );
        glGenBuffers( 1, &aTo.index );
    }

    glBindBuffer( GL_ARRAY_BUFFER, aTo.points );
    glBufferData( GL_ARRAY_BUFFER, aFrom.points.size() * sizeof( float ), aFrom.points.data(), GL_STATIC_DRAW );
    glBindBuffer( GL_ELEMENT_ARRAY_BUFFER, aTo.index );
    glBufferData( GL_ELEMENT_ARRAY_BUFFER, index.size() * sizeof( uint32_t ), index.data(), GL_STATIC_DRAW );
}


void BENCH_VIEW::drop( GPU_MESH& aMesh )
{
    if( aMesh.points )
    {
        glDeleteBuffers( 1, &aMesh.points );
        glDeleteBuffers( 1, &aMesh.index );
    }

    aMesh = {};
}


void BENCH_VIEW::draw( const GPU_MESH& aMesh, const M4& aHow, const ENTRY* aOwner, bool aSolid, bool aShadow )
{
    if( !aMesh.points )
        return;

    const bool see = aOwner && aOwner->item.clear;
    const bool off = aOwner && aOwner->item.off;

    glUniformMatrix4fv( glGetUniformLocation( m_solid, "uModel" ), 1, GL_FALSE, aHow.m.data() );
    glBindBuffer( GL_ARRAY_BUFFER, aMesh.points );
    glBindBuffer( GL_ELEMENT_ARRAY_BUFFER, aMesh.index );
    glEnableVertexAttribArray( 0 );
    glEnableVertexAttribArray( 1 );
    glVertexAttribPointer( 0, 3, GL_FLOAT, GL_FALSE, 24, nullptr );
    glVertexAttribPointer( 1, 3, GL_FLOAT, GL_FALSE, 24, reinterpret_cast<void*>( 12 ) );

    for( const GPU_RANGE& range : aMesh.ranges )
    {
        std::array<float, 4> color = range.color;

        if( see )
            color[3] = std::min( color[3], 0.28f );
        else if( off )
            color[3] = std::min( color[3], 0.35f );

        // Lo transparente va después de lo macizo, y no hace sombra.
        if( ( color[3] > 0.98f ) != aSolid )
            continue;

        if( !aShadow )
        {
            float glow = 0;

            if( aOwner && !range.ref.empty() )
            {
                if( auto it = aOwner->glow.find( range.ref ); it != aOwner->glow.end() )
                    glow = it->second;
            }

            std::array<float, 4> light = color;

            for( const BENCH_SPOT& spot : aOwner && glow > 0 ? aOwner->item.spots : std::vector<BENCH_SPOT>() )
            {
                if( spot.ref == range.ref )
                    light = spot.color;
            }

            glUniform4fv( glGetUniformLocation( m_solid, "uColor" ), 1, color.data() );
            glUniform1f( glGetUniformLocation( m_solid, "uShine" ), range.shine );
            glUniform3f( glGetUniformLocation( m_solid, "uGlow" ), light[0] * glow * 1.6f, light[1] * glow * 1.6f,
                         light[2] * glow * 1.6f );
        }

        glDrawElements( GL_TRIANGLES, range.count, GL_UNSIGNED_INT,
                        reinterpret_cast<void*>( static_cast<size_t>( range.first ) * 4 ) );
    }
}


void BENCH_VIEW::scene( bool aSolid, bool aShadow )
{
    for( const auto& [name, e] : m_items )
    {
        const M4 place = e.item.Place();
        draw( e.body, place, &e, aSolid, aShadow );

        if( e.rotor.points )
        {
            const M4 spin = place * M4::Move( e.item.hub ) * M4::Turn( static_cast<float>( e.angle ), e.item.axis )
                            * M4::Move( e.item.hub * -1 );
            draw( e.rotor, spin, &e, aSolid, aShadow );
        }
    }

    for( const CABLE& cable : m_cables )
        draw( cable.mesh, {}, nullptr, aSolid, aShadow );
}


void BENCH_VIEW::sprite( const M4& aHow, int aMode, const wxColour& aColour, float aAlpha, float aWide, float aTall,
                         float aLine, unsigned aTexture )
{
    glUniformMatrix4fv( glGetUniformLocation( m_flat, "uWhole" ), 1, GL_FALSE, aHow.m.data() );
    glUniform4f( glGetUniformLocation( m_flat, "uColor" ), aColour.Red() / 255.0f, aColour.Green() / 255.0f,
                 aColour.Blue() / 255.0f, aAlpha );
    glUniform1i( glGetUniformLocation( m_flat, "uMode" ), aMode );
    glUniform2f( glGetUniformLocation( m_flat, "uSize" ), aWide, aTall );
    glUniform1f( glGetUniformLocation( m_flat, "uLine" ), aLine );

    if( aTexture )
        glBindTexture( GL_TEXTURE_2D, aTexture );

    glBindBuffer( GL_ARRAY_BUFFER, m_quad );
    glDisableVertexAttribArray( 1 );
    glEnableVertexAttribArray( 0 );
    glVertexAttribPointer( 0, 3, GL_FLOAT, GL_FALSE, 0, nullptr );
    glDrawArrays( GL_TRIANGLES, 0, 6 );
}


void BENCH_VIEW::billboard( const V3& aAt, float aSize, int aMode, const std::array<float, 4>& aColor, float aAlpha )
{
    const M4 facing = m_camera.View().RigidInverse();
    M4       turn = facing;
    turn.m[12] = turn.m[13] = turn.m[14] = 0;

    auto screen = []( float v ) { return static_cast<unsigned char>( std::pow( std::clamp( v, 0.0f, 1.0f ), 1 / 2.2f ) * 255 ); };
    sprite( m_whole * M4::Move( aAt ) * turn * M4::Scale( { aSize, aSize, aSize } ), aMode,
            wxColour( screen( aColor[0] ), screen( aColor[1] ), screen( aColor[2] ) ), aAlpha, 1, 1, 0.12f );
}


const BENCH_VIEW::LABEL& BENCH_VIEW::label( const wxString& aText, bool aStrong, const wxColour& aColour )
{
    LABEL& out = m_labels[aText + ( aStrong ? wxS( "|1" ) : wxS( "|0" ) ) + aColour.GetAsString( wxC2S_HTML_SYNTAX )];
    out.used = m_clock.Time();

    if( out.texture )
        return out;

    const THEME& theme = THEME::Get();
    const wxFont font = aStrong ? theme.BoldFont() : theme.SmallFont();
    wxClientDC   dc( this );
    dc.SetFont( font );
    const wxSize text = dc.GetTextExtent( aText );
    out.width = text.x + FromDIP( 16 );
    out.height = text.y + FromDIP( 6 );

    wxImage image( out.width, out.height );
    image.InitAlpha();
    std::fill_n( image.GetAlpha(), out.width * out.height, 0 );

    {
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( image ) );
        FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, out.width, out.height ), out.height / 2.0, theme.Bg1(),
                       aStrong ? theme.Line() : theme.Bg3() );
        gc->SetFont( font, aColour );
        double wide = 0, tall = 0;
        gc->GetTextExtent( aText, &wide, &tall );
        gc->DrawText( aText, ( out.width - wide ) / 2, ( out.height - tall ) / 2 );
    }

    std::vector<unsigned char> pixels;
    pixels.reserve( static_cast<size_t>( out.width ) * out.height * 4 );

    for( int k = 0; k < out.width * out.height; ++k )
    {
        const unsigned char* rgb = image.GetData() + 3 * k;
        pixels.insert( pixels.end(), { rgb[0], rgb[1], rgb[2], image.GetAlpha()[k] } );
    }

    glGenTextures( 1, &out.texture );
    glBindTexture( GL_TEXTURE_2D, out.texture );
    glPixelStorei( GL_UNPACK_ALIGNMENT, 1 );
    glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR );
    glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR );
    glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE );
    glTexParameteri( GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE );
    glTexImage2D( GL_TEXTURE_2D, 0, GL_RGBA8, out.width, out.height, 0, GL_RGBA, GL_UNSIGNED_BYTE, pixels.data() );
    return out;
}


void BENCH_VIEW::labelAt( const V3& aAt, const wxString& aText, bool aStrong, const wxColour& aColour, float aRise )
{
    const wxSize size = GetClientSize();
    const auto   at = m_camera.Screen( aAt, size.x, size.y );

    if( !at || aText.IsEmpty() )
        return;

    const LABEL& text = label( aText, aStrong, aColour );

    // En píxeles enteros, para que la letra salga nítida.
    const float x = std::round( ( *at )[0] - text.width / 2.0f ) + text.width / 2.0f;
    const float y = std::round( ( *at )[1] - aRise - text.height ) + text.height / 2.0f;
    const M4    flat = M4::Move( { 2 * x / size.x - 1, 1 - 2 * y / size.y, 0 } )
                    * M4::Scale( { 2.0f * text.width / size.x, 2.0f * text.height / size.y, 1 } );
    sprite( flat, TEXTURE, *wxWHITE, 1, 1, 1, 0, text.texture );
}


bool BENCH_VIEW::endOf( const std::string& aId, CABLE_END& aEnd, std::string* aNet ) const
{
    for( const auto& [name, e] : m_items )
    {
        for( const BENCH_PIN& pin : e.item.pins )
        {
            if( pin.id != aId )
                continue;

            const M4 place = e.item.Place();
            aEnd = { place.Point( pin.end.at ), place.Direction( pin.end.way ) };

            if( aNet )
                *aNet = pin.net;

            return true;
        }
    }

    return false;
}


bool BENCH_VIEW::wired( const std::string& aId ) const
{
    return std::any_of( m_cables.begin(), m_cables.end(),
                        [&]( const CABLE& c ) { return c.wire.from == aId || c.wire.to == aId; } );
}


void BENCH_VIEW::lay()
{
    for( size_t k = 0; k < m_cables.size(); ++k )
    {
        CABLE& cable = m_cables[k];

        if( !cable.dirty )
            continue;

        CABLE_END   a, b;
        std::string from, to;
        cable.dirty = false;
        drop( cable.mesh );
        cable.path.clear();

        if( !endOf( cable.wire.from, a, &from ) || !endOf( cable.wire.to, b, &to ) )
            continue;

        // Pasa por encima de las placas y de sus piezas, menos de los conectores en los que entra.
        auto ground = [&]( const V3& p )
        {
            float high = 0;

            for( const auto& [name, e] : m_items )
            {
                if( e.item.kind != BENCH_ITEM::KIND::BOARD )
                    continue;

                const V3 at = e.item.Place().RigidInverse().Point( p );
                auto     over = [&]( const BOX3& box, float room )
                {
                    return at.x > box.low.x - room && at.x < box.high.x + room && at.z > box.low.z - room
                           && at.z < box.high.z + room;
                };

                for( const auto& [ref, box] : e.item.parts )
                {
                    const std::string own = name + ":" + ref + ".";

                    if( over( box, 1.5f ) && ( ref.empty() || ( cable.wire.from.rfind( own, 0 ) && cable.wire.to.rfind( own, 0 ) ) ) )
                        high = std::max( high, e.item.Place().Point( { at.x, box.high.y, at.z } ).y );
                }
            }

            return high;
        };

        cable.path = CablePath( a, b, CABLE_RADIUS, 72, ground );
        BENCH_MESH  tube = TubeMesh( cable.path, CABLE_RADIUS, Paint( CableHex( from, to, k ) ) );
        MESH_GROUP& tip = tube.Group( Paint( 0xD8B46A ), 0.8f );

        // La punta pelada que entra en la bornera.
        for( const CABLE_END& end : { a, b } )
        {
            const V3 across = Unit( Cross( end.way, std::abs( end.way.y ) < 0.9f ? V3{ 0, 1, 0 } : V3{ 1, 0, 0 } ) );
            const V3 up = Cross( across, end.way );
            const V3 in = end.at + end.way * -2.5f;

            for( int s = 0; s < 6; ++s )
            {
                const float t0 = Radians( 60.0f * s ), t1 = Radians( 60.0f * ( s + 1 ) );
                const V3    p = ( across * std::cos( t0 ) + up * std::sin( t0 ) ) * ( CABLE_RADIUS * 0.6f );
                const V3    q = ( across * std::cos( t1 ) + up * std::sin( t1 ) ) * ( CABLE_RADIUS * 0.6f );
                tube.Quad( tip, in + p, in + q, end.at + q, end.at + p );
            }
        }

        upload( cable.mesh, tube );
    }
}


void BENCH_VIEW::onPaint( wxPaintEvent& )
{
    wxPaintDC dc( this );

    if( !IsShownOnScreen() || m_broken )
        return;

    GL_CONTEXT_MANAGER* contexts = Pgm().GetGLContextManager();

    if( !contexts )
        return;

    if( !m_context )
        m_context = contexts->CreateCtx( this );

    if( !m_context )
    {
        m_broken = true;

        if( OnFail )
            CallAfter( [this]() { OnFail( T( "No se pudo abrir la vista 3D: Windows no dio un contexto de OpenGL." ) ); } );

        return;
    }

    if( contexts->LockCtx( m_context, this ) && prepare() )
        paint();

    contexts->UnlockCtx( m_context );
}


void BENCH_VIEW::paint()
{
    const THEME& theme = THEME::Get();
    const wxSize size = GetClientSize();
    const double scale = GetContentScaleFactor();
    const bool   dark = theme.Palette().dark;

    if( size.x < 2 || size.y < 2 )
        return;

    for( GPU_MESH& mesh : m_gone )
        drop( mesh );

    m_gone.clear();
    BOX3 all;

    for( auto& [name, e] : m_items )
    {
        if( e.fresh )
        {
            upload( e.body, e.item.mesh );
            upload( e.rotor, e.item.rotor );
            e.item.mesh = {};           // ya está en la tarjeta: aquí solo ocuparía memoria
            e.item.rotor = {};
            e.fresh = false;
        }

        all.Add( e.item.box.Moved( e.item.Place() ) );
    }

    if( m_fit && !m_items.empty() )
    {
        m_camera.Frame( all, std::max( 1, GetClientSize().x ), std::max( 1, GetClientSize().y ) );
        m_fit = false;
    }

    lay();

    // La luz entra por arriba a la izquierda y abarca justo lo que hay.
    const V3 sun = Unit( { -0.45f, 1.0f, 0.38f } );
    const V3 middle = all.Empty() ? V3{} : all.Center();
    const float reach = all.Empty() ? 200 : Length( all.Size() ) * 0.5f + 30;
    m_light = M4::Ortho( reach, 1, reach * 4 ) * M4::LookAt( middle + sun * ( reach * 2 ), middle, { 0, 0, -1 } );

    glEnable( GL_DEPTH_TEST );
    glDepthMask( GL_TRUE );
    glDisable( GL_CULL_FACE );
    glDisable( GL_BLEND );
    glUseProgram( m_solid );
    const M4 same;

    if( m_shadowTarget )
    {
        glBindFramebuffer( GL_FRAMEBUFFER, m_shadowTarget );
        glViewport( 0, 0, SHADOW, SHADOW );
        glClear( GL_DEPTH_BUFFER_BIT );
        glUniformMatrix4fv( glGetUniformLocation( m_solid, "uWhole" ), 1, GL_FALSE, m_light.m.data() );
        glUniformMatrix4fv( glGetUniformLocation( m_solid, "uLight" ), 1, GL_FALSE, same.m.data() );
        glUniform1f( glGetUniformLocation( m_solid, "uShadows" ), 0 );
        glBindTexture( GL_TEXTURE_2D, 0 );      // no se lee donde se está escribiendo
        scene( true, true );
        glBindFramebuffer( GL_FRAMEBUFFER, 0 );
    }

    const auto back = dark ? Paint( 0x23262B ) : Paint( 0xE6E9ED );
    const auto top = dark ? Paint( 0x3A3F47 ) : Paint( 0xF4F5F7 );
    const auto srgb = []( float v ) { return std::pow( v, 1 / 2.2f ); };

    glViewport( 0, 0, static_cast<int>( size.x * scale ), static_cast<int>( size.y * scale ) );
    glClearColor( srgb( back[0] ), srgb( back[1] ), srgb( back[2] ), 1 );
    glClear( GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT );

    const V3 eye = m_camera.Eye();
    m_whole = m_camera.Projection( static_cast<float>( size.x ) / size.y ) * m_camera.View();
    glUniformMatrix4fv( glGetUniformLocation( m_solid, "uWhole" ), 1, GL_FALSE, m_whole.m.data() );
    glUniformMatrix4fv( glGetUniformLocation( m_solid, "uLight" ), 1, GL_FALSE, m_light.m.data() );
    glUniform3f( glGetUniformLocation( m_solid, "uEye" ), eye.x, eye.y, eye.z );
    glUniform3f( glGetUniformLocation( m_solid, "uSun" ), sun.x, sun.y, sun.z );
    glUniform3f( glGetUniformLocation( m_solid, "uBack" ), back[0], back[1], back[2] );
    glUniform1f( glGetUniformLocation( m_solid, "uShadows" ), m_shadowTarget ? 1.0f : 0.0f );
    glUniform1i( glGetUniformLocation( m_solid, "uShadowMap" ), 0 );
    glActiveTexture( GL_TEXTURE0 );
    glBindTexture( GL_TEXTURE_2D, m_shadowMap );

    // La mesa, un poco por debajo para no pelearse con las bases.
    {
        const float wide = std::max( reach * 6, m_camera.distance * 4 );
        M4          flat;
        flat.m = { wide, 0, 0, 0, 0, 0, -wide, 0, 0, 1, 0, 0, middle.x - wide / 2, -0.05f, middle.z + wide / 2, 1 };
        glUniformMatrix4fv( glGetUniformLocation( m_solid, "uModel" ), 1, GL_FALSE, flat.m.data() );
        glUniform4f( glGetUniformLocation( m_solid, "uColor" ), top[0], top[1], top[2], dark ? 1.0f : 0.0f );
        glUniform1f( glGetUniformLocation( m_solid, "uTable" ), 1 );
        glUniform1f( glGetUniformLocation( m_solid, "uReach" ), wide / 2 );
        glUniform3f( glGetUniformLocation( m_solid, "uCenter" ), middle.x, 0, middle.z );
        glBindBuffer( GL_ARRAY_BUFFER, m_quad );
        glDisableVertexAttribArray( 1 );
        glVertexAttrib3f( 1, 0, 0, 1 );
        glEnableVertexAttribArray( 0 );
        glVertexAttribPointer( 0, 3, GL_FLOAT, GL_FALSE, 0, nullptr );
        glDrawArrays( GL_TRIANGLES, 0, 6 );
        glUniform1f( glGetUniformLocation( m_solid, "uTable" ), 0 );
    }

    scene( true, false );
    glEnable( GL_BLEND );
    glBlendFunc( GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA );
    glDepthMask( GL_FALSE );
    scene( false, false );

    glUseProgram( m_flat );
    glUniform1i( glGetUniformLocation( m_flat, "uTexture" ), 0 );

    // El marco de lo elegido y de lo que se señala, sobre la mesa.
    for( const auto& [name, e] : m_items )
    {
        const bool chosen = name == m_selected;

        if( !chosen && ( name != m_itemHover || m_drag == DRAG::ORBIT ) )
            continue;

        const BOX3  box = e.item.box.Moved( M4::Turn( e.item.turn, { 0, 1, 0 } ).RigidInverse() * M4::Move( e.item.at * -1 ) * e.item.Place() );
        const float wide = box.Size().x + 10, tall = box.Size().z + 10;
        M4          flat;
        flat.m = { wide, 0, 0, 0, 0, 0, -tall, 0, 0, 1, 0, 0, 0, 0.1f, 0, 1 };
        sprite( m_whole * M4::Move( { e.item.at.x, 0, e.item.at.z } ) * M4::Turn( e.item.turn, { 0, 1, 0 } ) * flat, FRAME,
                chosen ? theme.Accent() : theme.Muted(), chosen ? 1.0f : 0.5f, wide, tall, 0.9f );
    }

    // Los LED encendidos.
    glBlendFunc( GL_SRC_ALPHA, GL_ONE );

    for( const auto& [name, e] : m_items )
    {
        const M4 place = e.item.Place();

        for( const BENCH_SPOT& spot : e.item.spots )
        {
            const auto it = e.glow.find( spot.ref );

            if( spot.kind != BENCH_SPOT::KIND::LED || it == e.glow.end() || it->second <= 0.01f )
                continue;

            V3 at = spot.box.Center();
            at.y = spot.box.high.y - 1.5f;
            const V3 world = place.Point( at ) + Unit( eye - place.Point( at ) ) * 3;
            billboard( world, 14 + 26 * it->second, GLOW, spot.color, 0.25f + 0.75f * it->second );
        }
    }

    glBlendFunc( GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA );
    glDisable( GL_DEPTH_TEST );

    // Los paquetes de radio.
    {
        const long now = m_clock.Time();
        m_pulses.erase( std::remove_if( m_pulses.begin(), m_pulses.end(),
                                        [&]( const PULSE& p ) { return now - p.start > PULSE_MS; } ),
                        m_pulses.end() );
        const auto blue = Paint( 0x4DA3FF );

        auto antenna = [&]( const std::string& aName, V3& aAt )
        {
            const ENTRY* e = entry( aName );

            if( !e )
                return false;

            V3 at = e->item.box.Center();
            at.y = e->item.box.high.y;

            for( const BENCH_SPOT& spot : e->item.spots )
            {
                if( spot.kind == BENCH_SPOT::KIND::RADIO )
                {
                    at = spot.box.Center();
                    at.y = spot.box.high.y;
                    break;
                }
            }

            aAt = e->item.Place().Point( at );
            return true;
        };

        for( const PULSE& pulse : m_pulses )
        {
            const float t = static_cast<float>( now - pulse.start ) / PULSE_MS;
            V3          a, b;

            if( !antenna( pulse.from, a ) )
                continue;

            if( pulse.to.empty() )
            {
                for( float later : { 0.0f, 0.25f } )
                {
                    if( t > later )
                        billboard( a, 8 + 55 * ( t - later ), RING, blue, 0.7f * ( 1 - t ) );
                }
            }
            else if( antenna( pulse.to, b ) )
            {
                const float rise = Length( b - a ) * 0.22f + 10;

                for( int k = 0; k < 7; ++k )
                {
                    const float s = t * 1.25f - k * 0.035f;

                    if( s > 0 && s < 1 )
                    {
                        V3 p = a * ( 1 - s ) + b * s;
                        p.y += rise * 4 * s * ( 1 - s );
                        billboard( p, 7.0f - k * 0.8f, GLOW, blue, 1 - k * 0.13f );
                    }
                }
            }
        }
    }

    // El cable elegido y el que se está poniendo.
    auto trail = [&]( const std::vector<V3>& aPath, const wxColour& aColour )
    {
        const auto color = Paint( ( static_cast<uint32_t>( aColour.Red() ) << 16 ) | ( aColour.Green() << 8 ) | aColour.Blue() );

        for( size_t k = 0; k < aPath.size(); ++k )
            billboard( aPath[k], 4.2f, DOT, color, 0.9f );
    };

    for( size_t k = 0; k < m_cables.size(); ++k )
    {
        if( m_selected == "cable:" + std::to_string( k ) )
            trail( m_cables[k].path, theme.Accent() );
    }

    if( CABLE_END a; !m_pinFrom.empty() && endOf( m_pinFrom, a ) )
    {
        CABLE_END b;

        if( m_pinHover.empty() || !endOf( m_pinHover, b ) )
        {
            if( const auto spot = ray( m_mouse ).AtHeight( std::max( 2.0f, a.at.y * 0.5f ) ) )
                b = { *spot, { 0, 1, 0 } };
            else
                b = a;
        }

        trail( CablePath( a, b, CABLE_RADIUS, std::clamp( static_cast<int>( Length( b.at - a.at ) / 5 ), 6, 60 ) ), theme.Accent() );
    }

    // Los pines: los de la placa que se señala y, poniendo un cable, todos.
    for( const auto& [name, e] : m_items )
    {
        const bool show = !m_pinFrom.empty() || name == m_itemHover || name == m_selected;

        if( e.item.off )
            continue;

        const M4 place = e.item.Place();

        for( const BENCH_PIN& pin : e.item.pins )
        {
            const bool here = pin.id == m_pinHover || pin.id == m_pinFrom;

            if( !show && !here )
                continue;

            const V3    at = place.Point( pin.end.at );
            const auto  color = here                 ? Paint( 0x4DA3FF )
                                : IsGround( pin.net ) ? Paint( 0x35393F )
                                : IsSupply( pin.net ) ? Paint( 0xD23A2E )
                                                      : Paint( 0xE9B321 );
            const float pixels = 2 * Length( at - eye ) * std::tan( Radians( BENCH_CAMERA::FOV ) / 2 ) / size.y;
            billboard( at, pixels * FromDIP( here ? 15 : 10 ), DOT, color, 1 );
        }
    }

    // Los rótulos, encima de todo.
    for( const auto& [name, e] : m_items )
    {
        const BOX3 box = e.item.box.Moved( e.item.Place() );
        V3         at = box.Center();
        at.y = box.high.y;
        at.y += e.item.kind == BENCH_ITEM::KIND::BOARD ? 16.0f : 5.0f;     // que no tape las piezas
        const bool alert = e.state == "stalled" || e.state == "hot";

        if( !e.text.empty() )
            labelAt( at, W( e.text ), true, alert ? theme.Error() : theme.Text(), FromDIP( 26 ) );

        if( e.item.kind != BENCH_ITEM::KIND::THING || name == m_selected || name == m_itemHover )
        {
            labelAt( at, W( e.item.label ), e.text.empty(), e.text.empty() ? theme.Text() : theme.Muted(),
                     static_cast<float>( FromDIP( 4 ) ) );
        }

        for( const auto& [ref, what] : e.burnt )
        {
            const auto it = e.item.parts.find( ref );

            if( it == e.item.parts.end() )
                continue;

            V3 spot = it->second.Center();
            spot.y = it->second.high.y;
            labelAt( e.item.Place().Point( spot ), W( what ), true, theme.Error(), static_cast<float>( FromDIP( 6 ) ) );
        }
    }

    if( CABLE_END end; !m_pinHover.empty() && endOf( m_pinHover, end ) )
    {
        for( const auto& [name, e] : m_items )
        {
            for( const BENCH_PIN& pin : e.item.pins )
            {
                if( pin.id == m_pinHover )
                    labelAt( end.at, W( pin.label ), false, theme.Text(), static_cast<float>( FromDIP( 12 ) ) );
            }
        }
    }

    glDepthMask( GL_TRUE );
    glDisable( GL_BLEND );
    glUseProgram( 0 );
    SwapBuffers();

    // Las lecturas cambian sin parar: los rótulos que ya no salen se borran.
    for( auto it = m_labels.begin(); it != m_labels.end(); )
    {
        if( m_clock.Time() - it->second.used > 3000 )
        {
            glDeleteTextures( 1, &it->second.texture );
            it = m_labels.erase( it );
        }
        else
        {
            ++it;
        }
    }
}


// ----------------------------------------------------------------------- ratón

RAY BENCH_VIEW::ray( const wxPoint& aAt ) const
{
    const wxSize size = GetClientSize();
    return m_camera.Ray( aAt.x, aAt.y, std::max( 1, size.x ), std::max( 1, size.y ) );
}


BENCH_VIEW::HIT BENCH_VIEW::hit( const wxPoint& aAt )
{
    const RAY from = ray( aAt );
    HIT       out;

    for( auto& [name, e] : m_items )
    {
        const RAY  local = from.Moved( e.item.Place().RigidInverse() );
        const auto gap = local.Hit( e.item.box );

        // Una carcasa transparente no tapa lo que lleva dentro.
        if( !gap || ( *gap >= out.distance && !( out.entry && out.entry->item.clear ) )
                || ( out.entry && e.item.clear && !out.entry->item.clear ) )
        {
            continue;
        }

        out = { &e, nullptr, from.At( *gap ), *gap };
        float best = 1e30f;

        for( const BENCH_SPOT& spot : e.item.spots )
        {
            if( spot.kind != BENCH_SPOT::KIND::SWITCH )
                continue;

            BOX3 wide = spot.box;
            wide.low += { -0.8f, 0, -0.8f };
            wide.high += { 0.8f, 0.8f, 0.8f };

            if( const auto touch = local.Hit( wide ); touch && *touch < best )
            {
                best = *touch;
                out.spot = &spot;
            }
        }
    }

    return out;
}


const BENCH_PIN* BENCH_VIEW::pinAt( const wxPoint& aAt, const ENTRY** aOwner ) const
{
    const wxSize     size = GetClientSize();
    const BENCH_PIN* out = nullptr;
    float            best = static_cast<float>( FromDIP( PIN_REACH ) );

    for( const auto& [name, e] : m_items )
    {
        const M4 place = e.item.Place();

        for( const BENCH_PIN& pin : e.item.off ? std::vector<BENCH_PIN>() : e.item.pins )
        {
            const auto at = m_camera.Screen( place.Point( pin.end.at ), size.x, size.y );

            if( !at )
                continue;

            const float gap = std::hypot( ( *at )[0] - aAt.x, ( *at )[1] - aAt.y );

            if( gap < best )
            {
                best = gap;

                for( const BENCH_PIN& own : m_items.at( name ).item.pins )
                {
                    if( own.id == pin.id )
                        out = &own;
                }

                if( aOwner )
                    *aOwner = &e;
            }
        }
    }

    return out;
}


int BENCH_VIEW::wireAt( const wxPoint& aAt ) const
{
    const wxSize size = GetClientSize();
    float        best = static_cast<float>( FromDIP( 7 ) );
    int          out = -1;

    for( size_t k = 0; k < m_cables.size(); ++k )
    {
        for( const V3& p : m_cables[k].path )
        {
            if( const auto at = m_camera.Screen( p, size.x, size.y ) )
            {
                if( const float gap = std::hypot( ( *at )[0] - aAt.x, ( *at )[1] - aAt.y ); gap < best )
                {
                    best = gap;
                    out = static_cast<int>( k );
                }
            }
        }
    }

    return out;
}


void BENCH_VIEW::release()
{
    if( m_pressed.empty() )
        return;

    const std::string board = m_grabbed, ref = std::exchange( m_pressed, {} );

    if( OnPress )
        OnPress( board, ref, false );
}


void BENCH_VIEW::onMouse( wxMouseEvent& aEvent )
{
    const wxPoint pos = aEvent.GetPosition();
    const wxPoint moved = pos - m_mouse;
    m_mouse = pos;

    if( aEvent.Leaving() )
    {
        m_itemHover.clear();
        m_pinHover.clear();
        Refresh();
        return;
    }

    if( aEvent.LeftDown() || aEvent.RightDown() || aEvent.MiddleDown() || aEvent.LeftDClick() )
    {
        SetFocus();
        m_down = pos;
        m_drag = DRAG::PENDING;

        if( !HasCapture() )
            CaptureMouse();

        if( aEvent.LeftDown() || aEvent.LeftDClick() )
        {
            const HIT found = hit( pos );
            m_grabbed = found.entry && !pinAt( pos ) ? found.entry->item.name : std::string();
            m_grabAt = found.at;
            m_itemFrom = found.entry ? found.entry->item.at : V3{};

            // En marcha, un pulsador se pisa mientras se tenga el botón.
            if( m_running && found.spot && !m_grabbed.empty() && m_pinFrom.empty() )
            {
                m_drag = DRAG::PRESS;
                m_pressed = found.spot->ref;

                if( OnPress )
                    OnPress( m_grabbed, m_pressed, true );
            }
        }

        return;
    }

    const bool held = aEvent.LeftIsDown() || aEvent.RightIsDown() || aEvent.MiddleIsDown();

    if( aEvent.Dragging() && held && m_drag != DRAG::NONE )
    {
        if( m_drag == DRAG::PENDING && std::abs( pos.x - m_down.x ) + std::abs( pos.y - m_down.y ) > FromDIP( 4 ) )
        {
            if( !aEvent.LeftIsDown() )
                m_drag = DRAG::PAN;
            else if( !m_grabbed.empty() )
                m_drag = DRAG::ITEM;
            else if( const BENCH_PIN* pin = pinAt( m_down ); pin && m_pinFrom.empty() )
                m_pinFrom = pin->id;        // el cable se puede arrastrar de un pin a otro
            else if( m_pinFrom.empty() )
                m_drag = DRAG::ORBIT;

            if( m_drag == DRAG::ITEM )
                Select( m_grabbed );
        }

        if( m_drag == DRAG::ORBIT )
        {
            m_camera.Orbit( static_cast<float>( moved.x ), static_cast<float>( moved.y ) );
        }
        else if( m_drag == DRAG::PAN )
        {
            m_camera.Pan( static_cast<float>( moved.x ), static_cast<float>( moved.y ), static_cast<float>( GetClientSize().y ) );
        }
        else if( m_drag == DRAG::ITEM )
        {
            const auto now = ray( pos ).AtHeight( m_grabAt.y );

            if( ENTRY* e = entry( m_grabbed ); e && now )
            {
                V3 at = m_itemFrom + ( *now - m_grabAt );
                at.y = m_itemFrom.y;
                at.x = std::clamp( at.x, -3000.0f, 3000.0f );
                at.z = std::clamp( at.z, -3000.0f, 3000.0f );
                Move( m_grabbed, at, e->item.turn, e->item.lay );
            }
        }
        else if( !m_pinFrom.empty() )
        {
            const BENCH_PIN* pin = pinAt( pos );
            m_pinHover = pin ? pin->id : std::string();
        }

        Refresh();
        return;
    }

    if( aEvent.LeftUp() || aEvent.RightUp() || aEvent.MiddleUp() )
    {
        const DRAG was = std::exchange( m_drag, DRAG::NONE );

        if( HasCapture() )
            ReleaseMouse();

        if( was == DRAG::PRESS )
        {
            release();
            return;
        }

        if( was == DRAG::ITEM )
        {
            if( const ENTRY* e = entry( m_grabbed ); e && OnMoved )
                OnMoved( m_grabbed, e->item.at );

            return;
        }

        if( was != DRAG::PENDING )
            return;

        if( aEvent.RightUp() )
        {
            if( !m_pinFrom.empty() )
            {
                m_pinFrom.clear();
                Refresh();
                return;
            }

            const HIT found = hit( pos );
            const int wire = wireAt( pos );
            Select( found.entry ? found.entry->item.name : wire >= 0 ? "cable:" + std::to_string( wire ) : std::string() );

            if( OnMenu )
                CallAfter( [this, pos]() { OnMenu( pos ); } );

            return;
        }

        if( !aEvent.LeftUp() )
            return;

        const BENCH_PIN* pin = pinAt( pos );

        if( pin && !m_pinFrom.empty() )
        {
            const std::string from = std::exchange( m_pinFrom, {} ), to = pin->id;

            if( from != to && OnWire )
                CallAfter( [this, from, to]() { OnWire( from, to ); } );
        }
        else if( pin )
        {
            m_pinFrom = pin->id;
        }
        else if( const int wire = wireAt( pos ); wire >= 0 && m_pinFrom.empty() )
        {
            Select( "cable:" + std::to_string( wire ) );
        }
        else
        {
            m_pinFrom.clear();
            Select( m_grabbed );
        }

        Refresh();
        return;
    }

    // Solo se mueve el ratón: qué hay debajo.
    const BENCH_PIN* pin = pinAt( pos );
    const HIT        found = hit( pos );
    std::string      item = found.entry ? found.entry->item.name : std::string();
    const std::string over = pin ? pin->id : std::string();

    if( item != m_itemHover || over != m_pinHover || !m_pinFrom.empty() )
    {
        m_itemHover = item;
        m_pinHover = over;
        Refresh();
    }

    SetCursor( pin || ( m_running && found.spot ) || wireAt( pos ) >= 0 ? wxCursor( wxCURSOR_HAND )
               : found.entry                                           ? wxCursor( wxCURSOR_SIZING )
                                                                       : wxNullCursor );
}


void BENCH_VIEW::onWheel( wxMouseEvent& aEvent )
{
    const float turns = static_cast<float>( aEvent.GetWheelRotation() ) / std::max( 1, aEvent.GetWheelDelta() );
    const auto  at = ray( aEvent.GetPosition() ).AtHeight( 0 );
    const float factor = std::pow( 0.86f, turns );
    const bool  close = at && Length( *at - m_camera.target ) < m_camera.distance * 2;
    m_camera.Zoom( factor, close ? V3{ at->x, m_camera.target.y, at->z } : m_camera.target );
    Refresh();
}


void BENCH_VIEW::onKey( wxKeyEvent& aEvent )
{
    const int key = aEvent.GetKeyCode();

    if( key == WXK_ESCAPE )
    {
        m_pinFrom.clear();
        Select( {} );
        Refresh();
    }
    else if( key == WXK_HOME || key == 'F' )
    {
        Fit();
    }
    else if( ( key == WXK_DELETE || key == WXK_BACK || key == 'R' || key == WXK_SPACE ) && OnKey )
    {
        CallAfter( [this, key]() { OnKey( key == WXK_BACK ? WXK_DELETE : key ); } );
    }
    else
    {
        aEvent.Skip();
    }
}

} // namespace AI_DOCK
