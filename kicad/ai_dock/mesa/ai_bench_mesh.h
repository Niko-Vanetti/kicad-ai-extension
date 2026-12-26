/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_bench_mesh.h
 * Las mallas de la simulación real: lee los .glb que hace kicad-cli y arma los motores, que no
 * vienen en ningún archivo. Sin ventana ni OpenGL, para poder probarlo solo.
 */

#ifndef AI_BENCH_MESH_H
#define AI_BENCH_MESH_H

#include "ai_bench_math.h"

#include <cstdint>
#include <cstring>
#include <map>
#include <set>
#include <stdexcept>
#include <string>
#include <tuple>

namespace AI_DOCK
{

/// Un color de la pantalla en luz lineal, que es como se ilumina.
inline std::array<float, 4> Paint( uint32_t aHex, float aAlpha = 1 )
{
    auto channel = []( uint32_t v ) { return std::pow( static_cast<float>( v & 0xFF ) / 255, 2.2f ); };
    return { channel( aHex >> 16 ), channel( aHex >> 8 ), channel( aHex ), aAlpha };
}


/// Triángulos de un mismo color.
struct MESH_GROUP
{
    std::array<float, 4>  color{ 0.5f, 0.5f, 0.5f, 1 };
    float                 shine = 0.25f;      ///< 0 mate, 1 metal pulido
    std::string           ref;                ///< de qué pieza, solo si se pidió aparte
    std::vector<uint32_t> index;
};


struct BENCH_MESH
{
    std::vector<float>          points;     ///< x y z nx ny nz de cada vértice
    std::vector<MESH_GROUP>     groups;
    std::map<std::string, BOX3> parts;      ///< lo que ocupa cada pieza con nombre
    BOX3                        all;

    size_t Triangles() const
    {
        size_t out = 0;

        for( const MESH_GROUP& group : groups )
            out += group.index.size() / 3;

        return out;
    }

    uint32_t Vertex( const V3& p, const V3& n )
    {
        points.insert( points.end(), { p.x, p.y, p.z, n.x, n.y, n.z } );
        all.Add( p );
        return static_cast<uint32_t>( points.size() / 6 - 1 );
    }

    MESH_GROUP& Group( const std::array<float, 4>& aColor, float aShine = 0.25f, const std::string& aRef = {} )
    {
        for( MESH_GROUP& group : groups )
        {
            if( group.color == aColor && group.ref == aRef && group.shine == aShine )
                return group;
        }

        groups.push_back( { aColor, aShine, aRef, {} } );
        return groups.back();
    }

    void Triangle( MESH_GROUP& aGroup, const V3& a, const V3& b, const V3& c )
    {
        const V3 n = Unit( Cross( b - a, c - a ) );

        for( const V3* p : { &a, &b, &c } )
            aGroup.index.push_back( Vertex( *p, n ) );
    }

    void Quad( MESH_GROUP& aGroup, const V3& a, const V3& b, const V3& c, const V3& d )
    {
        Triangle( aGroup, a, b, c );
        Triangle( aGroup, a, c, d );
    }

    void Box( MESH_GROUP& aGroup, const V3& l, const V3& h )
    {
        Quad( aGroup, { l.x, h.y, l.z }, { l.x, h.y, h.z }, { h.x, h.y, h.z }, { h.x, h.y, l.z } );
        Quad( aGroup, { l.x, l.y, l.z }, { h.x, l.y, l.z }, { h.x, l.y, h.z }, { l.x, l.y, h.z } );
        Quad( aGroup, { l.x, l.y, h.z }, { h.x, l.y, h.z }, { h.x, h.y, h.z }, { l.x, h.y, h.z } );
        Quad( aGroup, { h.x, l.y, l.z }, { l.x, l.y, l.z }, { l.x, h.y, l.z }, { h.x, h.y, l.z } );
        Quad( aGroup, { h.x, l.y, h.z }, { h.x, l.y, l.z }, { h.x, h.y, l.z }, { h.x, h.y, h.z } );
        Quad( aGroup, { l.x, l.y, l.z }, { l.x, l.y, h.z }, { l.x, h.y, h.z }, { l.x, h.y, l.z } );
    }

    /**
     * Pieza torneada: aProfile son pares (a lo largo del eje, radio). El eje es X si aUpright es
     * falso, e Y si no. Cada tramo del perfil es una cara con su arista marcada.
     */
    void Lathe( MESH_GROUP& aGroup, const std::vector<std::array<float, 2>>& aProfile, bool aUpright,
                const V3& aAt = {}, int aSides = 40 )
    {
        auto place = [&]( float along, float radius, float angle ) -> V3
        {
            const float c = std::cos( angle ) * radius, s = std::sin( angle ) * radius;
            return aUpright ? V3{ c, along, -s } : V3{ along, c, s };
        };

        for( size_t k = 0; k + 1 < aProfile.size(); ++k )
        {
            const auto [x0, r0] = aProfile[k];
            const auto [x1, r1] = aProfile[k + 1];
            const float len = std::hypot( x1 - x0, r1 - r0 );

            if( len < 1e-6f )
                continue;

            const float slope = -( r1 - r0 ) / len, out = ( x1 - x0 ) / len;
            uint32_t    first = 0;

            for( int s = 0; s <= aSides; ++s )
            {
                const float    angle = 2 * 3.14159265f * s / aSides;
                const V3       n = place( slope, out, angle );
                const uint32_t a = Vertex( place( x0, r0, angle ) + aAt, n );
                Vertex( place( x1, r1, angle ) + aAt, n );

                if( s == 0 )
                    first = a;
                else
                    aGroup.index.insert( aGroup.index.end(), { a - 2, a - 1, a, a, a - 1, a + 1 } );
            }

            (void) first;
        }
    }
};


/// Un tubo que sigue un camino: el forro de un cable.
inline BENCH_MESH TubeMesh( const std::vector<V3>& aPath, float aRadius, const std::array<float, 4>& aColor, int aSides = 10 )
{
    BENCH_MESH  out;
    MESH_GROUP& group = out.Group( aColor, 0.35f );
    V3          side{ 0, 0, 1 };

    for( size_t k = 0; k < aPath.size(); ++k )
    {
        const V3 along = Unit( aPath[std::min( k + 1, aPath.size() - 1 )] - aPath[k ? k - 1 : 0] );
        V3       across = side - along * Dot( side, along );     // el lado de antes, sin retorcerse

        if( Length( across ) < 1e-3f )
            across = Cross( along, std::abs( along.y ) < 0.9f ? V3{ 0, 1, 0 } : V3{ 1, 0, 0 } );

        side = Unit( across );
        const V3 up = Cross( along, side );

        for( int s = 0; s < aSides; ++s )
        {
            const float angle = 2 * 3.14159265f * s / aSides;
            const V3    n = side * std::cos( angle ) + up * std::sin( angle );
            const auto  here = out.Vertex( aPath[k] + n * aRadius, n );

            if( k )
            {
                const uint32_t next = here - s + ( s + 1 ) % aSides;
                const uint32_t n0 = static_cast<uint32_t>( aSides );
                group.index.insert( group.index.end(), { here - n0, next - n0, here, here, next - n0, next } );
            }
        }
    }

    return out;
}


/**
 * Lee un .glb y lo deja en milímetros. Junta las caras por color: kicad-cli las manda sueltas y
 * dibujarlas así cuesta cientos de órdenes por placa. Las piezas de aApart van en grupos propios.
 * JSON es nlohmann::json; aquí no se incluye para no atarse a cómo lo trae KiCad.
 */
template <class JSON>
BENCH_MESH LoadGlb( const std::string& aBytes, const std::set<std::string>& aApart = {} )
{
    auto word = [&]( size_t aAt ) -> uint32_t
    {
        uint32_t out = 0;

        if( aAt + 4 > aBytes.size() )
            throw std::runtime_error( "El modelo 3D está cortado." );

        std::memcpy( &out, aBytes.data() + aAt, 4 );
        return out;
    };

    if( aBytes.compare( 0, 4, "glTF" ) != 0 )
        throw std::runtime_error( "El archivo no es un modelo GLB." );

    const size_t head = word( 12 );

    if( 20 + head > aBytes.size() )
        throw std::runtime_error( "El modelo 3D está cortado." );

    const JSON   doc = JSON::parse( aBytes.begin() + 20, aBytes.begin() + 20 + head );
    const size_t binary = 20 + head + 8;
    BENCH_MESH   out;

    auto list = [&]( const char* aKey ) -> const JSON&
    {
        static const JSON none = JSON::array();
        auto              it = doc.find( aKey );
        return it != doc.end() ? *it : none;
    };

    struct VIEW
    {
        size_t at, stride, count;
        int    type;
    };

    auto view = [&]( int aAccessor, int aNumbers ) -> VIEW
    {
        const JSON&  accessor = list( "accessors" ).at( aAccessor );
        const JSON&  buffer = list( "bufferViews" ).at( accessor.at( "bufferView" ).template get<int>() );
        const int    type = accessor.at( "componentType" ).template get<int>();
        const size_t bytes = ( type == 5126 || type == 5125 ? 4 : type == 5123 ? 2 : 1 ) * aNumbers;
        VIEW         v{ binary + buffer.value( "byteOffset", size_t( 0 ) ) + accessor.value( "byteOffset", size_t( 0 ) ),
                buffer.value( "byteStride", bytes ), accessor.at( "count" ).template get<size_t>(), type };

        if( v.count && v.at + v.stride * ( v.count - 1 ) + bytes > aBytes.size() )
            throw std::runtime_error( "El modelo 3D está cortado." );

        return v;
    };

    auto vector3 = [&]( const VIEW& v, size_t k ) -> V3
    {
        float f[3];
        std::memcpy( f, aBytes.data() + v.at + v.stride * k, 12 );
        return { f[0], f[1], f[2] };
    };

    auto color = [&]( const JSON& aPrimitive ) -> std::array<float, 4>
    {
        std::array<float, 4> c{ 0.55f, 0.55f, 0.55f, 1 };

        if( aPrimitive.contains( "material" ) )
        {
            const JSON& material = list( "materials" ).at( aPrimitive.at( "material" ).template get<int>() );

            if( material.contains( "pbrMetallicRoughness" )
                && material["pbrMetallicRoughness"].contains( "baseColorFactor" ) )
            {
                for( int k = 0; k < 4; ++k )
                    c[k] = material["pbrMetallicRoughness"]["baseColorFactor"].at( k ).template get<float>();
            }
        }

        return c;
    };

    // Los colores se buscan muchas veces y son pocos.
    std::map<std::tuple<std::array<float, 4>, std::string>, size_t> places;

    auto mesh = [&]( const JSON& aMesh, const M4& aHow, const std::string& aName )
    {
        for( const JSON& primitive : aMesh.at( "primitives" ) )
        {
            if( primitive.value( "mode", 4 ) != 4 || !primitive.at( "attributes" ).contains( "POSITION" ) )
                continue;

            const std::string ref = aApart.count( aName ) ? aName : std::string();
            auto              paint = color( primitive );

            // Los modelos traen el color en luz lineal; las capas de la placa, tal como se ven en pantalla.
            for( int k = 0; k < 3 && aName.empty(); ++k )
                paint[k] = std::pow( paint[k], 2.2f );

            const auto [it, fresh] = places.try_emplace( { paint, ref }, out.groups.size() );

            if( fresh )
            {
                // Un gris claro casi siempre es metal: patas, terminales, tornillos.
                const float top = std::max( { paint[0], paint[1], paint[2] } );
                const float low = std::min( { paint[0], paint[1], paint[2] } );
                out.groups.push_back( { paint, top > 0.45f && low > top * 0.55f ? 0.7f : 0.25f, ref, {} } );
            }

            MESH_GROUP& group = out.groups[it->second];
            const JSON& attributes = primitive.at( "attributes" );
            const VIEW  points = view( attributes.at( "POSITION" ).template get<int>(), 3 );
            const bool  smooth = attributes.contains( "NORMAL" );
            const VIEW  normals = smooth ? view( attributes.at( "NORMAL" ).template get<int>(), 3 ) : points;

            if( points.type != 5126 || normals.type != 5126 || normals.count < points.count )
                continue;

            auto place = [&]( size_t k ) { return aHow.Point( vector3( points, k ) ) * 1000; };

            std::vector<uint32_t> index;

            if( primitive.contains( "indices" ) )
            {
                const VIEW v = view( primitive.at( "indices" ).template get<int>(), 1 );
                index.resize( v.count );

                for( size_t k = 0; k < v.count; ++k )
                {
                    std::memcpy( &index[k], aBytes.data() + v.at + v.stride * k, v.type == 5125 ? 4 : v.type == 5123 ? 2 : 1 );

                    if( index[k] >= points.count )
                        throw std::runtime_error( "El modelo 3D está dañado." );
                }
            }
            else
            {
                index.resize( points.count );

                for( size_t k = 0; k < index.size(); ++k )
                    index[k] = static_cast<uint32_t>( k );
            }

            BOX3& own = out.parts[aName];

            if( smooth )
            {
                const uint32_t base = static_cast<uint32_t>( out.points.size() / 6 );

                for( size_t k = 0; k < points.count; ++k )
                {
                    const V3 p = place( k );
                    out.Vertex( p, Unit( aHow.Direction( vector3( normals, k ) ) ) );
                    own.Add( p );
                }

                for( uint32_t k : index )
                    group.index.push_back( base + k );
            }
            else
            {
                for( size_t k = 0; k + 2 < index.size(); k += 3 )
                {
                    const V3 a = place( index[k] ), b = place( index[k + 1] ), c = place( index[k + 2] );
                    out.Triangle( group, a, b, c );
                    own.Add( a );
                    own.Add( b );
                    own.Add( c );
                }
            }
        }
    };

    auto walk = [&]( auto& aSelf, int aNode, const M4& aFrom, const std::string& aName, int aDepth ) -> void
    {
        const JSON& node = list( "nodes" ).at( aNode );
        M4          here;

        if( aDepth > 64 )
            throw std::runtime_error( "El modelo 3D está dañado." );

        if( node.contains( "matrix" ) )
        {
            for( int k = 0; k < 16; ++k )
                here.m[k] = node["matrix"].at( k ).template get<float>();
        }
        else
        {
            auto number = [&]( const char* aKey, int k, float aDefault )
            { return node.contains( aKey ) ? node[aKey].at( k ).template get<float>() : aDefault; };

            here = M4::Move( { number( "translation", 0, 0 ), number( "translation", 1, 0 ), number( "translation", 2, 0 ) } )
                   * M4::Quaternion( number( "rotation", 0, 0 ), number( "rotation", 1, 0 ), number( "rotation", 2, 0 ),
                                     number( "rotation", 3, 1 ) )
                   * M4::Scale( { number( "scale", 0, 1 ), number( "scale", 1, 1 ), number( "scale", 2, 1 ) } );
        }

        here = aFrom * here;

        // El nombre bueno es el del nodo que agrupa: el de la malla es un número interno.
        const bool        holds = node.contains( "children" );
        const std::string name = holds && aName.empty() ? node.value( "name", std::string() ) : aName;

        if( node.contains( "mesh" ) )
            mesh( list( "meshes" ).at( node["mesh"].template get<int>() ), here, name );

        if( holds )
        {
            for( const JSON& child : node["children"] )
                aSelf( aSelf, child.template get<int>(), here, name, aDepth + 1 );
        }
    };

    if( !list( "scenes" ).empty() )
    {
        for( const JSON& root : list( "scenes" ).at( doc.value( "scene", 0 ) ).at( "nodes" ) )
            walk( walk, root.template get<int>(), {}, {}, 0 );
    }

    // Lo translúcido se pinta por orden: la máscara antes que la serigrafía, que va más afuera.
    const float middle = out.parts.count( "" ) ? out.parts[""].Center().y : 0;

    auto outer = [&]( const MESH_GROUP& aGroup )
    {
        float far_out = 0;

        for( uint32_t k : aGroup.index )
            far_out = std::max( far_out, std::abs( out.points[k * 6 + 1] - middle ) );

        return far_out;
    };

    std::vector<std::pair<float, MESH_GROUP>> order;

    for( MESH_GROUP& group : out.groups )
    {
        const float away = group.color[3] > 0.98f ? -1 : outer( group );
        order.emplace_back( away, std::move( group ) );
    }

    std::stable_sort( order.begin(), order.end(), []( const auto& a, const auto& b ) { return a.first < b.first; } );

    for( size_t k = 0; k < order.size(); ++k )
        out.groups[k] = std::move( order[k].second );

    return out;
}


/// Un motor dibujado: lo quieto, lo que gira y dónde se conectan sus cables.
struct MOTOR_MODEL
{
    BENCH_MESH             body;
    BENCH_MESH             rotor;
    V3                     axis{ 1, 0, 0 };
    V3                     hub;             ///< por dónde pasa el eje
    std::vector<CABLE_END> ends;            ///< borne 1, 2… en orden
};


/// Cuánto más grande que uno pequeño, según la potencia que puede pedir.
inline float MotorScale( double aVolts, double aStall )
{
    return static_cast<float>( std::clamp( std::cbrt( std::max( aVolts * aStall, 0.1 ) / 9.0 ), 0.7, 2.2 ) );
}


/// Los bornes de un ESC, en el orden en que los da MakeEsc: BAT, GND, S1…, A1, B1, C1, A2…
inline std::vector<std::string> EscPins( int aOutputs )
{
    std::vector<std::string> out{ "BAT", "GND" };

    for( int n = 1; n <= aOutputs; ++n )
        out.push_back( "S" + std::to_string( n ) );

    for( int n = 1; n <= aOutputs; ++n )
    {
        for( char phase : { 'A', 'B', 'C' } )
            out.push_back( phase + std::to_string( n ) );
    }

    return out;
}


/// Un ESC suelto o uno 4 en 1: la batería entra por detrás, la señal por delante y los motores por los lados.
inline MOTOR_MODEL MakeEsc( int aOutputs )
{
    MOTOR_MODEL out;
    BENCH_MESH& mesh = out.body;
    const bool  one = aOutputs == 1;
    const float w = one ? 24.0f : aOutputs == 2 ? 34.0f : 42.0f, d = 40, low = 2.2f, top = low + 1.6f;
    const auto  board = Paint( 0x17191E ), chip = Paint( 0x2B2E35 ), gold = Paint( 0xD8B25A ), steel = Paint( 0xC3C8CF );
    MESH_GROUP& pcb = mesh.Group( board, 0.45f );
    mesh.Box( pcb, { -w / 2, low, -d / 2 }, { w / 2, top, d / 2 } );

    // Separadores en las esquinas: es lo que se atornilla a la placa de vuelo.
    for( float x : { -1.0f, 1.0f } )
    {
        for( float z : { -1.0f, 1.0f } )
        {
            const V3 at{ x * ( w / 2 - 3 ), 0, z * ( d / 2 - 3 ) };
            mesh.Lathe( mesh.Group( gold, 0.8f ), { { 0, 0 }, { 0, 2.6f }, { low, 2.6f }, { low, 0 } }, true, at, 24 );
            mesh.Lathe( mesh.Group( steel, 0.9f ), { { top, 2.4f }, { top + 0.9f, 2.4f }, { top + 0.9f, 0 } }, true, at, 24 );
        }
    }

    auto pad = [&]( float x, float z, float halfX, float halfZ )
    { mesh.Box( mesh.Group( gold, 0.85f ), { x - halfX, top, z - halfZ }, { x + halfX, top + 0.25f, z + halfZ } ); };

    // Batería, con su condensador al lado.
    for( float side : { -1.0f, 1.0f } )
    {
        const float x = side * 4.2f;
        pad( x, -d / 2 + 3, 2.6f, 2.6f );
        mesh.Box( mesh.Group( Paint( side < 0 ? 0xC8372D : 0x5A5F68 ), 0.2f ), { x - 1.4f, top, -d / 2 + 6.6f }, { x + 1.4f, top + 0.12f, -d / 2 + 7.2f } );
        out.ends.push_back( { { x, top + 1, -d / 2 + 2 }, { 0, 0, -1 } } );
    }

    // La señal: un conector pequeño con un hilo por motor.
    const float pitch = 2.6f, wide = pitch * aOutputs + 2.4f;
    mesh.Box( mesh.Group( Paint( 0xEDE8DA ), 0.25f ), { -wide / 2, top, d / 2 - 5.5f }, { wide / 2, top + 3.2f, d / 2 - 0.5f } );

    for( int n = 0; n < aOutputs; ++n )
    {
        const float x = ( n - ( aOutputs - 1 ) / 2.0f ) * pitch;
        mesh.Box( mesh.Group( Paint( 0x30333A ), 0.2f ), { x - 0.7f, top + 0.8f, d / 2 - 0.6f }, { x + 0.7f, top + 2.4f, d / 2 - 0.4f } );
        out.ends.push_back( { { x, top + 1.6f, d / 2 - 0.4f }, { 0, 0, 1 } } );
    }

    // Tres salidas por motor. Con uno solo, delante no caben con la señal: van a la derecha.
    const int left = one ? 0 : aOutputs / 2;

    for( int n = 0; n < aOutputs; ++n )
    {
        const bool  onLeft = n < left;
        const int   rows = onLeft ? left : aOutputs - left, row = onLeft ? n : n - left;
        const float middle = rows == 1 ? 0 : ( row ? 8.6f : -8.6f ), side = onLeft ? -1.0f : 1.0f;

        for( int p = 0; p < 3; ++p )
        {
            const float z = middle + ( p - 1 ) * 4.4f, x = side * ( w / 2 - 2.6f );
            pad( x, z, 2, 1.6f );
            // Dos MOSFET por fase.
            mesh.Box( mesh.Group( chip, 0.4f ), { side > 0 ? x - 6.6f : x + 3, top, z - 1.8f },
                      { side > 0 ? x - 3 : x + 6.6f, top + 1, z + 1.8f } );
            out.ends.push_back( { { side * ( w / 2 - 1.6f ), top + 1, z }, { side, 0, 0 } } );
        }
    }

    // El micro que lo gobierna y el condensador de la entrada.
    mesh.Box( mesh.Group( chip, 0.35f ), { -3, top, -1 }, { 3, top + 0.9f, 5 } );
    const V3 can{ one ? -7.0f : 0.0f, top, -7 };
    mesh.Lathe( mesh.Group( Paint( 0x24407A ), 0.35f ), { { 0, 4 }, { 8.6f, 4 }, { 9, 3.6f } }, true, can, 32 );
    mesh.Lathe( mesh.Group( steel, 0.85f ), { { 9, 3.6f }, { 9, 0 } }, true, can, 32 );
    return out;
}


inline MOTOR_MODEL MakeMotor( bool aBrushless, float k )
{
    MOTOR_MODEL out;
    const auto  steel = Paint( 0xB9BEC6 ), dark = Paint( 0x2A2D33 ), copper = Paint( 0xC77B43 );
    BENCH_MESH& body = out.body;
    BENCH_MESH& rotor = out.rotor;

    if( aBrushless )
    {
        // Campana exterior con hélice, de pie sobre su base.
        out.axis = { 0, 1, 0 };
        body.Lathe( body.Group( dark, 0.3f ), { { 0, 0 }, { 0, 15 * k }, { 3 * k, 15 * k }, { 3 * k, 0 } }, true );
        body.Lathe( body.Group( copper, 0.6f ), { { 3 * k, 11 * k }, { 7 * k, 11 * k } }, true );
        body.Box( body.Group( dark, 0.3f ), { -5 * k, 0, 12 * k }, { 5 * k, 2.4f * k, 21 * k } );

        MESH_GROUP& bell = rotor.Group( Paint( 0x3A4048 ), 0.75f );
        rotor.Lathe( bell, { { 5 * k, 13 * k }, { 5 * k, 14 * k }, { 16 * k, 14 * k }, { 19 * k, 10 * k }, { 19 * k, 0 } }, true );
        rotor.Lathe( rotor.Group( Paint( 0xD9A441 ), 0.7f ), { { 7 * k, 14.15f * k }, { 8.4f * k, 14.15f * k } }, true );
        rotor.Lathe( rotor.Group( steel, 0.9f ), { { 19 * k, 2.5f * k }, { 28 * k, 2.5f * k }, { 30 * k, 0 } }, true, {}, 20 );
        rotor.Lathe( rotor.Group( Paint( 0x1D1F24 ), 0.3f ), { { 21 * k, 0 }, { 21 * k, 6 * k }, { 26 * k, 6 * k }, { 26 * k, 0 } }, true );

        // Dos palas: anchas en medio, con el ángulo que se va perdiendo hacia la punta.
        MESH_GROUP& blade = rotor.Group( Paint( 0xE8622C ), 0.35f );
        const int   steps = 14;

        for( int side : { 1, -1 } )
        {
            auto edge = [&]( int s, int e ) -> V3
            {
                const float t = static_cast<float>( s ) / steps, r = ( 4 + 46 * t ) * k;
                const float chord = ( 3.2f + 5.4f * std::sin( 3.14159f * std::min( 1.0f, 0.18f + 0.82f * t ) ) ) * k;
                const float angle = Radians( 28 - 18 * t );
                return { side * r, 23.5f * k + side * e * chord * std::sin( angle ) * 0.5f * -1, e * chord * std::cos( angle ) * 0.5f };
            };

            for( int s = 0; s < steps; ++s )
                rotor.Quad( blade, edge( s, -1 ), edge( s, 1 ), edge( s + 1, 1 ), edge( s + 1, -1 ) );
        }

        for( int p = 0; p < 3; ++p )
        {
            // Sus tres cables, cortos y con el terminal dorado: es lo que lo distingue de uno de escobillas.
            const float x = ( p - 1 ) * 3.4f * k, high = 1.4f * k;
            body.Box( body.Group( Paint( 0x15161A ), 0.15f ), { x - 0.9f * k, high - 0.9f * k, 20 * k }, { x + 0.9f * k, high + 0.9f * k, 30 * k } );
            body.Box( body.Group( Paint( 0xE0B54A ), 0.9f ), { x - 0.7f * k, high - 0.7f * k, 30 * k }, { x + 0.7f * k, high + 0.7f * k, 34 * k } );
            out.ends.push_back( { { x, high, 33.5f * k }, { 0, 0, 1 } } );
        }

        return out;
    }

    // Con escobillas: cuerpo de acero tumbado en un soporte, con su rueda.
    const float r = 12 * k, len = 30 * k, high = 21 * k;
    out.hub = { 0, high, 0 };
    body.Lathe( body.Group( steel, 0.85f ), { { -len / 2, 0 }, { -len / 2, r - 1 }, { -len / 2 + 1, r }, { len / 2 - 1, r },
                                              { len / 2, r - 1 }, { len / 2, 0 } }, false, out.hub, 56 );
    body.Lathe( body.Group( steel, 0.85f ), { { len / 2, 4 * k }, { len / 2 + 2 * k, 4 * k }, { len / 2 + 2 * k, 0 } }, false, out.hub );
    body.Lathe( body.Group( Paint( 0xE9E4D4 ), 0.2f ), { { -len / 2 - 1.6f * k, 0 }, { -len / 2 - 1.6f * k, r * 0.86f },
                                                          { -len / 2, r * 0.86f } }, false, out.hub );
    MESH_GROUP& stand = body.Group( dark, 0.2f );
    body.Box( stand, { -len / 2 + 2, 0, -r * 1.25f }, { len / 2 - 2, 3 * k, r * 1.25f } );
    body.Box( stand, { -len / 2 + 2, 0, -r * 1.12f }, { len / 2 - 2, high - r * 0.35f, -r * 0.93f } );
    body.Box( stand, { -len / 2 + 2, 0, r * 0.93f }, { len / 2 - 2, high - r * 0.35f, r * 1.12f } );
    body.Box( stand, { -len / 2 + 2, 0, -r * 0.7f }, { len / 2 - 2, high - r + 0.4f, r * 0.7f } );

    for( int side : { -1, 1 } )
    {
        const V3 tab{ -len / 2 - 1.6f * k, high, side * 6 * k };
        body.Box( body.Group( copper, 0.7f ), tab + V3{ -4 * k, -1.4f * k, -0.3f * k }, tab + V3{ 0, 1.4f * k, 0.3f * k } );
        body.Box( body.Group( Paint( side < 0 ? 0xC8372D : 0x26282C ), 0.2f ), tab + V3{ -0.8f * k, 2.4f * k, -1.2f * k },
                  tab + V3{ 0.2f, 4 * k, 1.2f * k } );
        out.ends.push_back( { tab + V3{ -3.4f * k, 0, 0 }, { -1, 0, 0 } } );
    }

    // La rueda, con una marca clara para ver que gira.
    const float w = len / 2 + 5 * k, wide = 9 * k, tyre = high - 0.3f;
    rotor.Lathe( rotor.Group( steel, 0.9f ), { { len / 2, 1.5f * k }, { w + wide + 2 * k, 1.5f * k }, { w + wide + 2 * k, 0 } }, false, out.hub, 20 );
    rotor.Lathe( rotor.Group( Paint( 0x22252A ), 0.12f ), { { w, tyre * 0.72f }, { w, tyre - 1.2f }, { w + 1.2f, tyre }, { w + wide - 1.2f, tyre },
                                                             { w + wide, tyre - 1.2f }, { w + wide, tyre * 0.72f }, { w, tyre * 0.72f } }, false, out.hub, 56 );
    MESH_GROUP& rim = rotor.Group( Paint( 0xF2B632 ), 0.35f );
    rotor.Lathe( rim, { { w + 1, tyre * 0.72f }, { w + 1, tyre * 0.6f }, { w + wide - 1, tyre * 0.6f }, { w + wide - 1, tyre * 0.72f } }, false, out.hub, 48 );
    rotor.Lathe( rim, { { w + 1, 0 }, { w + 1, 4 * k }, { w + wide - 1, 4 * k }, { w + wide - 1, 0 } }, false, out.hub );

    for( int s = 0; s < 5; ++s )
    {
        const M4 turn = M4::Move( out.hub ) * M4::Turn( 72.0f * s, { 1, 0, 0 } );
        const V3 a = V3{ w + 2 * k, 3 * k, -1.7f * k }, b = V3{ w + wide - 2 * k, tyre * 0.62f, 1.7f * k };
        V3       c[8];

        for( int n = 0; n < 8; ++n )
            c[n] = turn.Point( { n & 1 ? b.x : a.x, n & 2 ? b.y : a.y, n & 4 ? b.z : a.z } );

        rotor.Quad( rim, c[1], c[3], c[7], c[5] );
        rotor.Quad( rim, c[0], c[4], c[6], c[2] );
        rotor.Quad( rim, c[4], c[5], c[7], c[6] );
        rotor.Quad( rim, c[0], c[2], c[3], c[1] );
    }

    return out;
}

} // namespace AI_DOCK

#endif // AI_BENCH_MESH_H
