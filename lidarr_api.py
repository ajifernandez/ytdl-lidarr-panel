"""Envoltorio fino sobre la API de Lidarr."""

import requests

from config import (
    LIDARR_API_KEY,
    LIDARR_QUALITY_PROFILE_ID,
    LIDARR_ROOT_FOLDER_ID,
    LIDARR_URL,
    LIDARR_WEB_URL,
)
from matching import _normalize


def lidarr_get(path: str, **params):
    r = requests.get(f"{LIDARR_URL}/api/v1{path}", headers={"X-Api-Key": LIDARR_API_KEY}, params=params, timeout=15)
    r.raise_for_status()
    return r.json()


def lidarr_post(path: str, body: dict):
    r = requests.post(f"{LIDARR_URL}/api/v1{path}", headers={"X-Api-Key": LIDARR_API_KEY}, json=body, timeout=20)
    return r.status_code, (r.json() if r.content else None)


def lidarr_put(path: str, body: dict):
    r = requests.put(f"{LIDARR_URL}/api/v1{path}", headers={"X-Api-Key": LIDARR_API_KEY}, json=body, timeout=20)
    return r.status_code, (r.json() if r.content else None)


def lidarr_artist_id(name: str) -> int | None:
    try:
        artists = lidarr_get("/artist")
    except requests.RequestException:
        return None
    target = _normalize(name)
    for a in artists:
        if _normalize(a["artistName"]) == target:
            return a["id"]
    return None


def lidarr_albums_for_artist(artist_id: int) -> list[dict]:
    try:
        return lidarr_get("/album", artistId=artist_id)
    except requests.RequestException:
        return []


def lidarr_artist_names() -> set[str]:
    """Nombres normalizados (sin acentos) de los artistas ya anadidos en Lidarr."""
    try:
        artists = lidarr_get("/artist")
    except requests.RequestException:
        return set()
    return {_normalize(a["artistName"]) for a in artists}


def lidarr_artist_url(name: str) -> str | None:
    try:
        artists = lidarr_get("/artist")
    except requests.RequestException:
        return None
    target = _normalize(name)
    for a in artists:
        if _normalize(a["artistName"]) == target:
            return f"{LIDARR_WEB_URL}/artist/{a.get('foreignArtistId', a['id'])}"
    return None


def lidarr_artist_mbid(name: str) -> str | None:
    try:
        artists = lidarr_get("/artist")
    except requests.RequestException:
        return None
    target = _normalize(name)
    for a in artists:
        if _normalize(a["artistName"]) == target:
            return a.get("foreignArtistId")
    return None


def add_artist_to_lidarr(name: str) -> tuple[bool, str]:
    try:
        results = lidarr_get("/artist/lookup", term=name)
    except requests.RequestException as exc:
        return False, f"Fallo buscando en Lidarr: {exc}"
    if not results:
        return False, "Lidarr no encontro ningun artista con ese nombre en MusicBrainz."
    best = results[0]
    payload = {
        **best,
        "qualityProfileId": LIDARR_QUALITY_PROFILE_ID,
        "metadataProfileId": best.get("metadataProfileId", 1),
        "rootFolderPath": "/media/music",
        "monitored": True,
        "monitorNewItems": "none",
        "addOptions": {"monitor": "all", "searchForMissingAlbums": False},
    }
    status, resp = lidarr_post("/artist", payload)
    if status in (200, 201):
        return True, f"Anadido: {best['artistName']}"
    return False, f"Lidarr devolvio {status}: {str(resp)[:200]}"


def monitored_release_id(album: dict) -> int | None:
    for release in album.get("releases", []):
        if release.get("monitored"):
            return release["id"]
    releases = album.get("releases", [])
    return releases[0]["id"] if releases else None
