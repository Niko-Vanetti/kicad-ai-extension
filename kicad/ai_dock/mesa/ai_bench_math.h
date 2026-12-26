/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_bench_math.h
 * Cuentas de la simulación real en 3D, sin ventana ni OpenGL: vectores, cámara, cables y lo que
 * toca el ratón. En la mesa, X va a la derecha, Y hacia arriba y Z hacia quien mira; en milímetros.
 */

#ifndef AI_BENCH_MATH_H
#define AI_BENCH_MATH_H

#include <algorithm>
#include <array>
#include <cmath>
#include <functional>
#include <optional>
#include <vector>

namespace AI_DOCK
{

struct V3
{
    float x = 0, y = 0, z = 0;

    V3  operator+( const V3& b ) const { return { x + b.x, y + b.y, z + b.z }; }
    V3  operator-( const V3& b ) const { return { x - b.x, y - b.y, z - b.z }; }
    V3  operator*( float k ) const { return { x * k, y * k, z * k }; }
    V3& operator+=( const V3& b ) { return *this = *this + b; }
};


inline float Dot( const V3& a, const V3& b )
{
    return a.x * b.x + a.y * b.y + a.z * b.z;
}


inline V3 Cross( const V3& a, const V3& b )
{
    return { a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x };
}


inline float Length( const V3& a )
{
    return std::sqrt( Dot( a, a ) );
}


inline V3 Unit( const V3& a )
{
    const float len = Length( a );
    return len > 1e-9f ? a * ( 1 / len ) : V3{ 0, 1, 0 };
}


inline float Radians( float aDegrees )
{
    return aDegrees * 3.14159265f / 180;
}


/// Matriz 4x4 por columnas, como la quiere OpenGL.
struct M4
{
    std::array<float, 16> m{ 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1 };

    M4 operator*( const M4& b ) const
    {
        M4 out;

        for( int c = 0; c < 4; ++c )
        {
            for( int r = 0; r < 4; ++r )
            {
                float sum = 0;

                for( int k = 0; k < 4; ++k )
                    sum += m[k * 4 + r] * b.m[c * 4 + k];

                out.m[c * 4 + r] = sum;
            }
        }

        return out;
    }

    /// Un punto; aW recibe la cuarta coordenada (la distancia, si es una proyección).
    V3 Point( const V3& p, float* aW = nullptr ) const
    {
        if( aW )
            *aW = m[3] * p.x + m[7] * p.y + m[11] * p.z + m[15];

        return Direction( p ) + V3{ m[12], m[13], m[14] };
    }

    /// Una dirección: sin el desplazamiento.
    V3 Direction( const V3& d ) const
    {
        return { m[0] * d.x + m[4] * d.y + m[8] * d.z, m[1] * d.x + m[5] * d.y + m[9] * d.z,
                 m[2] * d.x + m[6] * d.y + m[10] * d.z };
    }

    static M4 Move( const V3& d )
    {
        M4 out;
        out.m[12] = d.x;
        out.m[13] = d.y;
        out.m[14] = d.z;
        return out;
    }

    static M4 Scale( const V3& s )
    {
        M4 out;
        out.m[0] = s.x;
        out.m[5] = s.y;
        out.m[10] = s.z;
        return out;
    }

    /// Giro alrededor de un eje unitario, en grados.
    static M4 Turn( float aDegrees, const V3& u )
    {
        const float c = std::cos( Radians( aDegrees ) ), s = std::sin( Radians( aDegrees ) ), t = 1 - c;
        M4          out;
        out.m = { t * u.x * u.x + c,       t * u.x * u.y + s * u.z, t * u.x * u.z - s * u.y, 0,
                  t * u.x * u.y - s * u.z, t * u.y * u.y + c,       t * u.y * u.z + s * u.x, 0,
                  t * u.x * u.z + s * u.y, t * u.y * u.z - s * u.x, t * u.z * u.z + c,       0,
                  0,                       0,                       0,                       1 };
        return out;
    }

    /// El giro de un cuaternión (x, y, z, w).
    static M4 Quaternion( float x, float y, float z, float w )
    {
        M4 out;
        out.m = { 1 - 2 * ( y * y + z * z ), 2 * ( x * y + z * w ),     2 * ( x * z - y * w ),     0,
                  2 * ( x * y - z * w ),     1 - 2 * ( x * x + z * z ), 2 * ( y * z + x * w ),     0,
                  2 * ( x * z + y * w ),     2 * ( y * z - x * w ),     1 - 2 * ( x * x + y * y ), 0,
                  0,                         0,                         0,                         1 };
        return out;
    }

    static M4 Perspective( float aFovDegrees, float aAspect, float aFront, float aBack )
    {
        const float f = 1 / std::tan( Radians( aFovDegrees ) / 2 );
        M4          out;
        out.m = { f / aAspect, 0, 0, 0, 0, f, 0, 0, 0, 0, ( aBack + aFront ) / ( aFront - aBack ), -1,
                  0, 0, 2 * aBack * aFront / ( aFront - aBack ), 0 };
        return out;
    }

    static M4 Ortho( float aHalf, float aFront, float aBack )
    {
        M4 out;
        out.m = { 1 / aHalf, 0, 0, 0, 0, 1 / aHalf, 0, 0, 0, 0, 2 / ( aFront - aBack ), 0,
                  0, 0, ( aBack + aFront ) / ( aFront - aBack ), 1 };
        return out;
    }

    static M4 LookAt( const V3& aEye, const V3& aTarget, const V3& aUp )
    {
        const V3 back = Unit( aEye - aTarget ), right = Unit( Cross( aUp, back ) ), up = Cross( back, right );
        M4       out;
        out.m = { right.x, up.x, back.x, 0, right.y, up.y, back.y, 0, right.z, up.z, back.z, 0,
                  -Dot( right, aEye ), -Dot( up, aEye ), -Dot( back, aEye ), 1 };
        return out;
    }

    /// La inversa de un giro con desplazamiento, sin escala.
    M4 RigidInverse() const
    {
        M4 out;

        for( int r = 0; r < 3; ++r )
        {
            for( int c = 0; c < 3; ++c )
                out.m[c * 4 + r] = m[r * 4 + c];
        }

        const V3 move = out.Direction( { -m[12], -m[13], -m[14] } );
        out.m[12] = move.x;
        out.m[13] = move.y;
        out.m[14] = move.z;
        return out;
    }
};


struct BOX3
{
    V3 low{ 1e30f, 1e30f, 1e30f };
    V3 high{ -1e30f, -1e30f, -1e30f };

    bool Empty() const { return low.x > high.x; }
    V3   Center() const { return ( low + high ) * 0.5f; }
    V3   Size() const { return high - low; }

    void Add( const V3& p )
    {
        low = { std::min( low.x, p.x ), std::min( low.y, p.y ), std::min( low.z, p.z ) };
        high = { std::max( high.x, p.x ), std::max( high.y, p.y ), std::max( high.z, p.z ) };
    }

    void Add( const BOX3& b )
    {
        if( !b.Empty() )
        {
            Add( b.low );
            Add( b.high );
        }
    }

    BOX3 Moved( const M4& aHow ) const
    {
        BOX3 out;

        for( int k = 0; k < 8 && !Empty(); ++k )
            out.Add( aHow.Point( { k & 1 ? high.x : low.x, k & 2 ? high.y : low.y, k & 4 ? high.z : low.z } ) );

        return out;
    }
};


struct RAY
{
    V3 from;
    V3 way;     ///< unitaria

    V3 At( float aDistance ) const { return from + way * aDistance; }

    RAY Moved( const M4& aHow ) const { return { aHow.Point( from ), aHow.Direction( way ) }; }

    /// A qué distancia entra en una caja.
    std::optional<float> Hit( const BOX3& b ) const
    {
        float       in = 0, out = 1e30f;
        const float from3[] = { from.x, from.y, from.z }, way3[] = { way.x, way.y, way.z };
        const float low[] = { b.low.x, b.low.y, b.low.z }, high[] = { b.high.x, b.high.y, b.high.z };

        for( int k = 0; k < 3; ++k )
        {
            if( std::abs( way3[k] ) < 1e-9f )
            {
                if( from3[k] < low[k] || from3[k] > high[k] )
                    return {};

                continue;
            }

            float a = ( low[k] - from3[k] ) / way3[k], c = ( high[k] - from3[k] ) / way3[k];

            if( a > c )
                std::swap( a, c );

            in = std::max( in, a );
            out = std::min( out, c );
        }

        if( in > out )
            return {};

        return in;
    }

    /// Dónde corta el plano horizontal de esa altura.
    std::optional<V3> AtHeight( float aY ) const
    {
        if( std::abs( way.y ) < 1e-5f || ( aY - from.y ) / way.y < 0 )
            return {};

        return At( ( aY - from.y ) / way.y );
    }
};


/// La cámara gira alrededor de un punto de la mesa.
struct BENCH_CAMERA
{
    static constexpr float FOV = 32;

    V3    target;
    float yaw = 0;          ///< grados: 0 mira de frente
    float pitch = 38;       ///< grados sobre la mesa
    float distance = 400;   ///< mm

    V3 Eye() const
    {
        const float a = Radians( yaw ), b = Radians( pitch );
        return target + V3{ std::sin( a ) * std::cos( b ), std::sin( b ), std::cos( a ) * std::cos( b ) } * distance;
    }

    M4 View() const { return M4::LookAt( Eye(), target, { 0, 1, 0 } ); }
    M4 Projection( float aAspect ) const { return M4::Perspective( FOV, aAspect, distance / 50, distance * 20 + 4000 ); }

    /// El rayo que sale por un punto de la ventana.
    RAY Ray( float aX, float aY, float aWidth, float aHeight ) const
    {
        const float tall = std::tan( Radians( FOV ) / 2 );
        const V3    eye = Eye(), front = Unit( target - eye ), right = Unit( Cross( front, { 0, 1, 0 } ) );
        const V3    up = Cross( right, front );
        const float u = ( 2 * aX / aWidth - 1 ) * tall * aWidth / aHeight, v = ( 1 - 2 * aY / aHeight ) * tall;
        return { eye, Unit( front + right * u + up * v ) };
    }

    /// Dónde se ve un punto; nada si queda detrás.
    std::optional<std::array<float, 2>> Screen( const V3& p, float aWidth, float aHeight ) const
    {
        float    w = 0;
        const V3 at = ( Projection( aWidth / aHeight ) * View() ).Point( p, &w );

        if( w <= 0 )
            return {};

        return std::array<float, 2>{ ( at.x / w + 1 ) / 2 * aWidth, ( 1 - at.y / w ) / 2 * aHeight };
    }

    void Orbit( float aDx, float aDy )
    {
        yaw = std::remainder( yaw - aDx * 0.35f, 360.0f );
        pitch = std::clamp( pitch + aDy * 0.35f, 4.0f, 89.0f );
    }

    /// Mueve la mesa con el ratón: el punto agarrado sigue debajo.
    void Pan( float aDx, float aDy, float aHeight )
    {
        const float scale = 2 * distance * std::tan( Radians( FOV ) / 2 ) / aHeight;
        const float a = Radians( yaw );
        const V3    right{ std::cos( a ), 0, -std::sin( a ) }, away{ -std::sin( a ), 0, -std::cos( a ) };
        target += right * ( -aDx * scale ) + away * ( aDy * scale / std::max( 0.35f, std::sin( Radians( pitch ) ) ) );
    }

    /// Acerca (aFactor < 1) hacia un punto.
    void Zoom( float aFactor, const V3& aTowards )
    {
        const float before = distance;
        distance = std::clamp( distance * aFactor, 25.0f, 6000.0f );
        target += ( aTowards - target ) * ( 1 - distance / before );
    }

    /// Que quepa todo.
    /// Que se vea todo, lo más cerca que se pueda en una ventana de ese tamaño.
    void Frame( const BOX3& aAll, float aWidth = 4, float aHeight = 3 )
    {
        if( aAll.Empty() )
        {
            target = {};
            distance = 400;
            return;
        }

        const V3 size = aAll.Size();
        target = aAll.Center();
        distance = std::clamp( Length( size ) * 0.5f / std::sin( Radians( FOV ) / 2 ) * 1.25f, 60.0f, 6000.0f );

        auto fits = [&]()
        {
            for( int k = 0; k < 8; ++k )
            {
                const auto at = Screen( { k & 1 ? aAll.high.x : aAll.low.x, k & 2 ? aAll.high.y : aAll.low.y,
                                          k & 4 ? aAll.high.z : aAll.low.z }, aWidth, aHeight );

                if( !at || ( *at )[0] < aWidth * 0.05f || ( *at )[0] > aWidth * 0.95f || ( *at )[1] < aHeight * 0.12f
                    || ( *at )[1] > aHeight * 0.93f )
                {
                    return false;
                }
            }

            return true;
        };

        while( distance < 6000 && !fits() )
            distance *= 1.1f;

        while( distance > 60 && fits() )
            distance *= 0.97f;

        distance /= 0.97f;
    }
};


/// Un extremo de cable: dónde y hacia dónde sale.
struct CABLE_END
{
    V3 at;
    V3 way{ 0, 1, 0 };
};


/**
 * Por dónde va un cable: sale recto del conector, cae por su peso y se apoya en lo que haya debajo. aFloor da la
 * altura de lo que hay en un punto de la mesa (placas y piezas); sin él, solo está la mesa.
 */
inline std::vector<V3> CablePath( const CABLE_END& a, const CABLE_END& b, float aRadius, int aSteps = 40,
                                  const std::function<float( const V3& )>& aFloor = {} )
{
    const float gap = Length( b.at - a.at );
    const float pull = std::clamp( gap * 0.42f, 8.0f, 70.0f );
    const V3    p1 = a.at + a.way * pull, p2 = b.at + b.way * pull;
    const float drop = std::min( gap * 0.16f, 45.0f );
    std::vector<V3> out;

    for( int k = 0; k <= aSteps; ++k )
    {
        const float t = static_cast<float>( k ) / aSteps, s = 1 - t;
        V3          p = a.at * ( s * s * s ) + p1 * ( 3 * s * s * t ) + p2 * ( 3 * s * t * t ) + b.at * ( t * t * t );
        p.y -= drop * 16 * s * s * t * t;
        p.y = std::max( p.y, std::min( aRadius, std::min( a.at.y, b.at.y ) ) );

        if( aFloor && k > 0 && k < aSteps )
            p.y = std::max( p.y, aFloor( p ) + aRadius );

        out.push_back( p );
    }

    // Sube y baja poco a poco, no en escalón.
    for( int pass = 0; aFloor && pass < 2; ++pass )
    {
        for( size_t n = 1; n + 1 < out.size(); ++n )
        {
            const size_t k = pass ? out.size() - 1 - n : n, last = pass ? k + 1 : k - 1;
            const float  run = std::hypot( out[k].x - out[last].x, out[k].z - out[last].z );

            if( last != 0 && last + 1 != out.size() )
                out[k].y = std::max( out[k].y, out[last].y - run * 0.9f );
        }
    }

    return out;
}


/// Brillo de un LED de 0 a 1: el ojo ve la corriente por proporciones, no por diferencias.
inline float LedGlow( double aAmps )
{
    if( !( aAmps > 2e-5 ) )
        return 0;

    return static_cast<float>( std::clamp( ( std::log10( aAmps ) + 4.7 ) / 2.9, 0.0, 1.0 ) );
}

} // namespace AI_DOCK

#endif // AI_BENCH_MATH_H
