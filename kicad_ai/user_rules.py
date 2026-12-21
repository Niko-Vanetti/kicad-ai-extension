"""Reglas de diseño de la persona, leídas de su propia computadora.

Quien ya tiene sus reglas escritas (por ejemplo, una skill de Claude Code con
un manual de diseño de PCB) no tiene que copiarlas a la extensión: el agente
las lee de donde estén y las sigue. Nada de esto se guarda en el repositorio.

Dónde busca, en este orden:
1. Las carpetas o archivos de KICAD_AI_RULES (separados por ";" en Windows y
   ":" en Linux y macOS).
2. ~/.claude/skills/niko-pcb, si existe.

De ~/.claude/skills/niko-cad solo se ofrecen los manuales (carcasa, tolerancias), sin
meter sus reglas de SOLIDWORKS en las instrucciones del asistente.

En cada carpeta:
- SKILL.md (o REGLAS.md): reglas cortas que van siempre en las instrucciones
  del agente, sin el encabezado YAML.
- references/*.md: manuales largos. No van enteros en las instrucciones; el
  agente lee la sección que necesita con la herramienta rules_section.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DIRS = [Path.home() / ".claude" / "skills" / "niko-pcb"]
# Solo manuales de consulta: sus reglas cortas no van en las instrucciones.
MANUAL_DIRS = [Path.home() / ".claude" / "skills" / "niko-cad"]
SUMMARY_NAMES = ("SKILL.md", "REGLAS.md")
MAX_SUMMARY_CHARS = 8000
MAX_SECTION_CHARS = 12000

_HEADING = re.compile(r"^(#{2,3})\s+(.+?)\s*$", re.MULTILINE)


@dataclass
class Section:
    manual: str          # nombre del archivo, sin .md
    key: str             # "9.2" o el título si no tiene número
    title: str
    text: str


def rule_dirs() -> list[Path]:
    raw = os.environ.get("KICAD_AI_RULES", "")
    paths = [Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip()]
    paths += DEFAULT_DIRS
    seen: list[Path] = []
    for path in paths:
        if path.exists() and path not in seen:
            seen.append(path)
    return seen


def _strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            return text[end + 4:].lstrip()
    return text


def _summaries() -> list[tuple[str, str]]:
    out = []
    for path in rule_dirs():
        files = [path] if path.is_file() else [path / n for n in SUMMARY_NAMES]
        for file in files:
            if file.is_file() and file.suffix.lower() == ".md":
                out.append((file.parent.name if path.is_dir() else file.stem,
                            _strip_frontmatter(file.read_text(encoding="utf-8",
                                                              errors="replace"))))
                break
    return out


def _manuals() -> list[Path]:
    found = []
    for path in rule_dirs() + [d for d in MANUAL_DIRS if d.exists()]:
        if path.is_dir():
            found += sorted((path / "references").glob("*.md"))
    return found


def sections() -> list[Section]:
    out: list[Section] = []
    for manual in _manuals():
        text = manual.read_text(encoding="utf-8", errors="replace")
        heads = list(_HEADING.finditer(text))
        for i, head in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            title = head.group(2)
            number = re.match(r"^(\d+(?:\.\d+)*)\.?\s", title)
            out.append(Section(manual.stem, number.group(1) if number else title, title,
                               text[head.start():end].strip()))
    return out


def read_section(query: str, manual: str = "") -> dict:
    """Por número ("9.2", "10") o por palabras del título ("ESD"). `manual` elige entre
    varios que numeran igual (basta parte del nombre, p. ej. "CAD")."""
    query = query.strip()
    all_sections = [s for s in sections() if manual.lower() in s.manual.lower()]
    if not all_sections:
        return {"error": "No hay manuales de reglas en esta computadora."}
    exact = [s for s in all_sections if s.key == query]
    if exact and "." not in query:
        # la sección 10 incluye sus apartados 10.x
        start = all_sections.index(exact[0])
        parts = [exact[0]] + [s for s in all_sections[start + 1:]
                              if s.manual == exact[0].manual and s.key.startswith(query + ".")]
        text = "\n\n".join(s.text for s in parts)
        return {"manual": exact[0].manual, "section": exact[0].title,
                "text": text[:MAX_SECTION_CHARS]}
    if exact:
        s = exact[0]
        return {"manual": s.manual, "section": s.title, "text": s.text[:MAX_SECTION_CHARS]}
    words = query.lower().split()
    hits = [s for s in all_sections if all(w in s.title.lower() for w in words)]
    if not hits:
        return {"error": f"No encontré la sección {query!r}.",
                "sections": [s.title for s in all_sections]}
    s = hits[0]
    return {"manual": s.manual, "section": s.title, "text": s.text[:MAX_SECTION_CHARS],
            "other_matches": [h.title for h in hits[1:6]]}


def system_rules() -> str:
    """Texto que se añade a las instrucciones del agente. Vacío si no hay reglas."""
    summaries = _summaries()
    if not summaries:
        return ""
    parts = ["\nReglas de diseño de la persona (las escribió ella y mandan sobre las "
             "tuyas, salvo que choquen con la seguridad o con el datasheet oficial; si "
             "chocan, explícale el conflicto):"]
    for name, text in summaries:
        parts.append(f"--- {name} ---\n{text.strip()}")
    if _manuals():
        parts.append("Cuando estas reglas mandan a una sección del manual, léela con "
                     "rules_section antes de dar cifras. rules_list da el índice.")
    return "\n\n".join(parts)[:MAX_SUMMARY_CHARS]


def register_rule_tools(tool) -> None:
    @tool("rules_list",
          "Índice de los manuales de reglas de diseño de la persona (si tiene). "
          "Devuelve manual, número y título de cada sección.")
    def _(args):
        found = sections()
        if not found:
            return {"sections": [], "note": "No hay manuales de reglas en esta computadora."}
        return {"sections": [{"manual": s.manual, "key": s.key, "title": s.title}
                             for s in found]}

    @tool("rules_section",
          "Lee una sección del manual de reglas de diseño de la persona, por número "
          "(\"9.2\", \"10\") o por palabras del título (\"ESD\").",
          {"query": {"type": "string", "description": "Número o palabras del título"},
           "manual": {"type": "string", "description": "Parte del nombre del manual si hay "
                      "varios: PCB (primero por defecto) o CAD (carcasas y tolerancias)"}},
          ["query"])
    def _(args):
        return read_section(args["query"], args.get("manual") or "")
