; Instalador de KiCad AI para Windows: por usuario, sin permisos de administrador.
; Uso: ISCC.exe /DArbol="C:\k\KiCad AI" /DSalida="C:\k" kicad\instalador.iss
; SPDX-License-Identifier: GPL-3.0-or-later
#ifndef Arbol
  #error Falta /DArbol con la carpeta que dejó empaquetar.ps1
#endif
#ifndef Salida
  #define Salida "."
#endif
#ifndef Hilos
  #define Hilos "4"
#endif
#define Version Trim(FileRead(FileOpen(AddBackslash(SourcePath) + "VERSION")))

[Setup]
AppId=KiCadAI
AppName=KiCad AI
AppVersion={#Version}
AppVerName=KiCad AI {#Version}
AppPublisher=KiCad AI
AppPublisherURL=https://github.com/Niko-Vanetti/kicad-ai-extension
DefaultDirName={autopf}\KiCad AI
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#Salida}
OutputBaseFilename=KiCad-AI-{#Version}-Instalador
#ifdef IconoExe
SetupIconFile={#IconoExe}
#endif
UninstallDisplayIcon={app}\bin\kicad.exe
WizardStyle=modern dynamic
Compression=lzma2/normal
LZMAUseSeparateProcess=yes
LZMANumBlockThreads={#Hilos}
SolidCompression=no
ChangesAssociations=yes
; El actualizador cambia la carpeta entera y conserva lo que no conoce: esta queda.
UninstallFilesDir={app}\desinstalar

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "escritorio"; Description: "{cm:CreateDesktopIcon}"
Name: "asociar"; Description: "{cm:AssocFileExtension,KiCad AI,.kicad_pro .kicad_sch .kicad_pcb}"

[InstallDelete]
Type: filesandordirs; Name: "{app}\bin\scripting\plugins\org.niko.kicad-ai"
; Hasta la 1.0.0 las bibliotecas venían dentro; ahora se bajan al usarlas.
Type: filesandordirs; Name: "{app}\share\kicad\symbols"
Type: filesandordirs; Name: "{app}\share\kicad\footprints"
Type: filesandordirs; Name: "{app}\share\kicad\footprints-pack"
Type: filesandordirs; Name: "{app}\share\kicad\3dmodels"
Type: filesandordirs; Name: "{app}\share\kicad\demos"

[Files]
Source: "{#Arbol}\*"; DestDir: "{app}"; Excludes: "__pycache__"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\KiCad AI"; Filename: "{app}\bin\kicad.exe"; WorkingDir: "{app}\bin"
Name: "{autodesktop}\KiCad AI"; Filename: "{app}\bin\kicad.exe"; WorkingDir: "{app}\bin"; Tasks: escritorio

[Registry]
#define Tipo(str Ext, str Clase, str Nombre, str Exe, str Num) \
  'Root: HKA; Subkey: "Software\Classes\' + Ext + '"; ValueType: string; ValueData: "' + Clase + '"; Flags: uninsdeletevalue; Tasks: asociar' + NewLine + \
  'Root: HKA; Subkey: "Software\Classes\' + Clase + '"; ValueType: string; ValueData: "' + Nombre + '"; Flags: uninsdeletekey; Tasks: asociar' + NewLine + \
  'Root: HKA; Subkey: "Software\Classes\' + Clase + '\DefaultIcon"; ValueType: string; ValueData: "{app}\bin\' + Exe + ',' + Num + '"; Tasks: asociar' + NewLine + \
  'Root: HKA; Subkey: "Software\Classes\' + Clase + '\shell\open\command"; ValueType: string; ValueData: """{app}\bin\' + Exe + '"" ""%1"""; Tasks: asociar'
#emit Tipo(".kicad_pro", "KiCadAI.Proyecto", "Proyecto de KiCad AI", "kicad.exe", "0")
#emit Tipo(".kicad_sch", "KiCadAI.Esquema", "Esquema de KiCad AI", "eeschema.exe", "0")
#emit Tipo(".kicad_pcb", "KiCadAI.Placa", "Placa de KiCad AI", "pcbnew.exe", "0")

[Run]
Filename: "{app}\bin\kicad.exe"; Description: "{cm:LaunchProgram,KiCad AI}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Lo que una actualización haya puesto y este instalador no conoce. Los proyectos no se tocan.
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\etc"
Type: filesandordirs; Name: "{app}\herramientas"
Type: filesandordirs; Name: "{app}\lib"
Type: filesandordirs; Name: "{app}\share"
