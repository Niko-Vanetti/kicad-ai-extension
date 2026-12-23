/*
 * Caché de huellas: una biblioteca .pretty entera en un solo archivo.
 *
 * KiCad guarda cada huella en su propio archivo. Las bibliotecas oficiales suman
 * más de 15 000, y en Windows abrirlos uno a uno por primera vez tarda entre 5 y 11
 * segundos; juntos, 0,2. El paquete solo se usa si los nombres, tamaños
 * y fechas de la carpeta coinciden; ante cualquier duda se leen los originales.
 *
 * Hay dos paquetes posibles: el que viene con el programa (sin fechas: vale si
 * ninguna huella es más nueva que él) y el del usuario, que se crea solo.
 *
 * Solo biblioteca estándar, para probarlo sin KiCad.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef AI_FP_PACK_H
#define AI_FP_PACK_H

#include <algorithm>
#include <atomic>
#include <cctype>
#include <charconv>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

namespace AI_FP_PACK
{
namespace fs = std::filesystem;

struct ITEM
{
    fs::path  name;         ///< Nombre del archivo, con extensión.
    uintmax_t size = 0;
    int64_t   time = 0;
};

inline constexpr std::string_view MAGIC = "KAIFP1";
inline constexpr size_t           MIN_FILES = 8;    ///< Por debajo no compensa.


inline std::string Utf8( const fs::path& aPath )
{
    auto text = aPath.u8string();
    return std::string( text.begin(), text.end() );
}


inline int64_t Ticks( fs::file_time_type aTime )
{
    return static_cast<int64_t>( aTime.time_since_epoch().count() );
}


/// Huellas de la carpeta, ordenadas. En Windows no abre ningún archivo.
inline bool List( const fs::path& aLibrary, std::vector<ITEM>& aItems )
{
    aItems.clear();
    std::error_code        ec;
    fs::directory_iterator it( aLibrary, ec );

    for( ; !ec && it != fs::directory_iterator(); it.increment( ec ) )
    {
        std::string ext = Utf8( it->path().extension() );
#ifdef _WIN32
        std::transform( ext.begin(), ext.end(), ext.begin(),
                        []( unsigned char c ) { return c < 128 ? char( std::tolower( c ) ) : char( c ); } );
#endif
        if( ext != ".kicad_mod" )
            continue;

        std::error_code itemError;
        ITEM            item;
        item.name = it->path().filename();
        item.size = it->file_size( itemError );

        if( !itemError )
            item.time = Ticks( it->last_write_time( itemError ) );

        if( itemError )
            return false;       // Carpeta o enlace roto con ese nombre: que lo trate KiCad.

        aItems.push_back( std::move( item ) );
    }

    std::sort( aItems.begin(), aItems.end(),
               []( const ITEM& a, const ITEM& b ) { return a.name < b.name; } );
    return !ec;
}


/// Lee el archivo entero; falla si no mide exactamente lo esperado.
inline bool ReadAll( const fs::path& aFile, uintmax_t aSize, std::string& aText )
{
    std::ifstream in( aFile, std::ios::binary );

    if( !in )
        return false;

    aText.resize( static_cast<size_t>( aSize ) );
    in.read( aText.data(), static_cast<std::streamsize>( aSize ) );
    return static_cast<uintmax_t>( in.gcount() ) == aSize && in.peek() == EOF;
}


/// Como el modo texto de Windows, con el que KiCad lee sus archivos.
inline std::string Unix( std::string_view aText )
{
    std::string out( aText );

    if( out.find( '\r' ) != std::string::npos )
    {
        size_t to = 0;

        for( size_t from = 0; from < out.size(); ++from )
        {
            if( out[from] != '\r' || from + 1 == out.size() || out[from + 1] != '\n' )
                out[to++] = out[from];
        }

        out.resize( to );
    }

    return out;
}


/// Paquete que viene con el programa: junto a la carpeta de bibliotecas.
inline fs::path ShippedPath( const fs::path& aLibrary )
{
    fs::path library = aLibrary.has_filename() ? aLibrary : aLibrary.parent_path();
    fs::path root = library.parent_path();
    fs::path name = library.filename();
    name += ".pack";
    fs::path folder = root.filename();
    folder += "-pack";
    return root.parent_path() / folder / name;
}


/// Paquete del usuario: uno por ruta de biblioteca.
inline fs::path UserPath( const fs::path& aCache, const fs::path& aLibrary )
{
    uint64_t hash = 14695981039346656037ull;

    for( unsigned char c : Utf8( aLibrary.lexically_normal() ) )
        hash = ( hash ^ c ) * 1099511628211ull;

    char tail[32];
    std::snprintf( tail, sizeof( tail ), "%016llx.pack", static_cast<unsigned long long>( hash ) );
    return aCache / tail;
}


/// Contenido de un paquete. Los textos apuntan a la memoria de este objeto.
class PACK
{
public:
    /// Carga el paquete y comprueba que describe exactamente aItems.
    bool Load( const fs::path& aFile, const std::vector<ITEM>& aItems )
    {
        m_texts.clear();
        std::error_code ec;
        uintmax_t       size = fs::file_size( aFile, ec );

        if( ec )
            return false;

        const int64_t packTime = Ticks( fs::last_write_time( aFile, ec ) );
        uintmax_t     expected = 0;

        for( const ITEM& item : aItems )
            expected += item.size;

        if( ec || size < expected || !ReadAll( aFile, size, m_data ) )
            return false;

        std::string_view data( m_data );
        size_t           pos = 0;
        std::string_view line;
        int64_t          shipped = 0;
        uintmax_t        count = 0;

        auto nextLine = [&]() -> bool
        {
            size_t end = data.find( '\n', pos );

            if( end == std::string_view::npos )
                return false;

            line = data.substr( pos, end - pos );
            pos = end + 1;
            return true;
        };

        auto number = [&]( auto& aValue ) -> bool
        {
            auto [end, error] = std::from_chars( line.data(), line.data() + line.size(), aValue );

            if( error != std::errc() )
                return false;

            line.remove_prefix( static_cast<size_t>( end - line.data() ) );

            if( !line.empty() && line.front() == ' ' )
                line.remove_prefix( 1 );

            return true;
        };

        if( !nextLine() || line.substr( 0, MAGIC.size() ) != MAGIC
            || line.size() <= MAGIC.size() + 1 )
        {
            return false;
        }

        line.remove_prefix( MAGIC.size() + 1 );

        if( !number( shipped ) || !number( count ) || count != aItems.size() )
            return false;

        for( const ITEM& item : aItems )
        {
            uintmax_t itemSize = 0;
            int64_t   itemTime = 0;

            if( !nextLine() || !number( itemSize ) || !number( itemTime )
                || itemSize != item.size || line != Utf8( item.name )
                || ( shipped ? item.time > packTime : item.time != itemTime ) )
            {
                return false;
            }
        }

        if( data.size() - pos != expected )
            return false;

        for( const ITEM& item : aItems )
        {
            m_texts.push_back( data.substr( pos, static_cast<size_t>( item.size ) ) );
            pos += static_cast<size_t>( item.size );
        }

        return true;
    }

    std::string_view Text( size_t aIndex ) const { return m_texts[aIndex]; }

private:
    std::string                   m_data;
    std::vector<std::string_view> m_texts;
};


/// Guarda el paquete del usuario. Si algo falla no deja nada a medias.
inline bool Save( const fs::path& aFile, const std::vector<ITEM>& aItems,
                  const std::vector<std::string>& aTexts )
{
    if( aItems.size() != aTexts.size() || aItems.size() < MIN_FILES )
        return false;

    static std::atomic<unsigned> serial{ 0 };
    std::error_code              ec;
    fs::create_directories( aFile.parent_path(), ec );

    // Dos programas pueden guardar a la vez: cada uno escribe en su propio archivo.
    fs::path temp = aFile;
    temp += "." + std::to_string( reinterpret_cast<uintptr_t>( &ec ) ) + "-"
            + std::to_string( fs::file_time_type::clock::now().time_since_epoch().count() ) + "-"
            + std::to_string( serial++ ) + ".tmp";

    bool good = false;
    {
        std::ofstream out( temp, std::ios::binary | std::ios::trunc );
        out << MAGIC << " 0 " << aItems.size() << '\n';

        for( const ITEM& item : aItems )
            out << item.size << ' ' << item.time << ' ' << Utf8( item.name ) << '\n';

        for( size_t i = 0; i < aItems.size(); ++i )
        {
            if( aTexts[i].size() != aItems[i].size )
                out.setstate( std::ios::failbit );

            out.write( aTexts[i].data(), static_cast<std::streamsize>( aTexts[i].size() ) );
        }

        out.close();
        good = !out.fail();
    }

    if( good )
    {
        fs::rename( temp, aFile, ec );
        good = !ec;
    }

    if( !good )
        fs::remove( temp, ec );

    return good;
}

} // namespace AI_FP_PACK

#endif
