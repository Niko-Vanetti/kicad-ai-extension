# Notas de diseño y requisitos de Niko — KiCad AI

Documento vivo donde se registran las decisiones de arquitectura, UI y comportamiento indicadas por Niko.

---

## Requisitos registrados (2026-12-17)

### 1. Cero HTML para la interfaz del plugin
- La interfaz del chat, copiloto, simulador, componentes y fabricación **NO debe abrirse en navegador ni como HTML**.
- El único caso en el que se abre una página web/HTML es cuando corresponde **controlar un microcontrolador** (por ejemplo, el servidor web de un ESP32 simulado o real).

### 2. Integración interna en KiCad (sin ventanas externas)
- Todo debe formar parte **interna de KiCad**, no una ventana separada flotando al lado.
- **Panel izquierdo (Chat IA / Copiloto)**: integrado en la ventana de KiCad, reduciendo el área de trabajo sin deformar ni estirar la interfaz actual (comportamiento de panel dock nativo, igual que *Propiedades* o *Apariencia*).
- **Panel inferior (Simulaciones)**: zona reservada en la parte de abajo dentro de KiCad para simulaciones y cambio de modos.

### 3. Calidad visual / UI
- La UI de prueba con controles blancos por defecto de `wx` sobre fondo oscuro **no es aceptable**.
- Debe igualar el tema oscuro nativo de KiCad (fondos `#1e1e1e` / `#252526`, bordes sutiles, inputs oscuros, botones estilizados, tipografía y espaciado limpios).

### 4. Decisión de arquitectura: Fork C++ con seguimiento automático del KiCad oficial
- **Opción elegida**: Modificar KiCad en C++ para cubrir **Esquemático + PCB + Simulador** de forma 100 % nativa y permanente dentro de KiCad (sin ventanas externas ni HTML).
- **Requisito de distribución y actualizaciones**:
  - Debe mantenerse sincronizado y actualizarse **automáticamente** con las versiones oficiales de KiCad (no quedarse congelado en un fork viejo).
  - **Diseño recomendado (modelo Cursor/VS Code)**:
    - Mantener nuestros cambios C++ aislados en un módulo propio (p. ej. `ai_dock/`) con un enganche mínimo en `pcb_edit_frame.cpp` y `sch_edit_frame.cpp` (para minimizar conflictos al actualizar).
    - Pipeline automático (CI / GitHub Actions) que detecta cada nueva release/tag oficial de `kicad/kicad`, aplica el parche sobre el KiCad oficial, compila y publica la actualización automáticamente.
    - Integrar comprobación/descarga automática de actualizaciones dentro del propio KiCad modificado (igual que el flujo de actualización del KiCad oficial).

### 5. Panel inferior de simulaciones e instrumentos (estilo Circuit Wizard)
- **Panel inferior**: espacio reservado dentro de KiCad para mostrar **gráficos** (osciloscopio, señales) y **lecturas numéricas** (multímetro, tiempos, etc.).
- **Instrumentos limpios sobre el esquemático/PCB (sin tapar el circuito)**:
  - **Nada de cables/alambres** ni cajas de instrumentos flotando encima del plano.
  - **Multímetro**: solo **2 íconos pequeños** (punta positiva `+` y punta negativa `-`) que se colocan en los nodos/pads deseados; la lectura real aparece en el **panel inferior**.
  - **Osciloscopio**: **una sola sonda/ícono** por canal sobre el nodo/pad (sin alambre del osciloscopio); las gráficas y mediciones aparecen en el **panel inferior**.

### 6. Separación de paneles y edición en vivo
- **Panel izquierdo**: dedicado exclusivamente a la **IA** (chat, conversación, propuestas del copiloto).
- **Panel inferior**: **control total del simulador y de todas las funciones que NO son IA** (play/pause/paso, instrumentos, sondas, gráficas, lecturas, vistas técnicas como componentes/fabricación).
- **Edición de la placa en vivo**: los cambios y marcas del copiloto/IA deben verse **directamente sobre el propio editor de KiCad** en tiempo real, no en un visor o ventana duplicada aparte.
- **UI**: descartar completamente el prototipo feo de `native_ui.py` en Python; diseñar una interfaz C++/wxWidgets cuidada, oscura y coherente con el diseño nativo de KiCad (pendiente de diseño visual detallado).

---

## Notas técnicas (arquitectura real en KiCad 10.0)

- **Plugins IPC (`plugin.json`)**: corren en un proceso externo (`pythonw.exe`), por lo que **no pueden** inyectar paneles dentro de KiCad.
- **Opción 1 — In-process vía `pcbnew` + `wxAuiManager` (Editor de placas)**:
  - Verificado: KiCad 10.0 todavía trae `pcbnew.py` in-process con `wx`.
  - Permite inyectar paneles `wxAuiPaneInfo` (`Left()` y `Bottom()`) directamente dentro del `wxAuiManager` del Editor de placas **sin recompilar KiCad**.
  - Limitación: solo cubre el Editor de placas (`pcbnew`), no el Editor de esquemas (`eeschema`).
- **Opción 2 — Fork / modificación directa del código C++ de KiCad 10**:
  - Modifica KiCad *per se* (`pcbnew` + `eeschema` + ventana principal) agregando paneles nativos `wxAuiPaneInfo` compilados dentro del propio binario de KiCad.
  - Cubre esquemático + PCB + simulador de forma 100 % nativa y permanente.
