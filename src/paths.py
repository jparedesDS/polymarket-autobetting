"""
Rutas del proyecto. Uso en scripts:

  from pathlib import Path
  PROJECT_ROOT = get_project_root(Path(__file__).resolve())
"""
from pathlib import Path


def get_project_root(script_path: Path) -> Path:
    """
    Raíz del repo (carpeta que contiene 'scripts/').
    script_path: Path(__file__).resolve() desde el script que se ejecuta.
    """
    p = script_path.parent
    while p.name != "scripts" and p != p.parent:
        p = p.parent
    return p.parent if p.name == "scripts" else p
