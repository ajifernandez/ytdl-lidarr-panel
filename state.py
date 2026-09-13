"""Estado que guarda el panel entre recargas.

Vive aparte porque lo usan tanto el emparejamiento como la vista, y meterlo
en cualquiera de los dos creaba un import circular."""

import json

from config import DISMISSED_PATH, OVERRIDES_PATH


def load_dismissed() -> set[str]:
    if not DISMISSED_PATH.is_file():
        return set()
    try:
        return set(json.loads(DISMISSED_PATH.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        return set()

def save_dismissed(items: set[str]) -> None:
    DISMISSED_PATH.write_text(json.dumps(sorted(items), ensure_ascii=False, indent=2), encoding="utf-8")

def load_overrides() -> dict[str, str]:
    """'artista/carpeta' -> MBID de release-group vinculado a mano."""
    if not OVERRIDES_PATH.is_file():
        return {}
    try:
        return json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}

def save_overrides(overrides: dict[str, str]) -> None:
    OVERRIDES_PATH.write_text(json.dumps(overrides, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

def get_override(artist_name: str, folder_name: str) -> tuple[str | None, int]:
    """Devuelve (mbid, numero_de_disco). Discos multiples (CD1/CD2) reinician
    la numeracion de pista en Lidarr, asi que hay que saber a cual de los
    medios corresponde la carpeta para no mezclar pistas."""
    ov = load_overrides().get(f"{artist_name}/{folder_name}")
    if ov is None:
        return None, 1
    if isinstance(ov, str):
        return ov, 1
    return ov.get("mbid"), int(ov.get("medium", 1) or 1)
