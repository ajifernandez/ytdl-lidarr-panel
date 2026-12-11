"""Consultas a YouTube Music y semillas para MusicBrainz."""

import re
import time
from pathlib import Path
from urllib.parse import quote_plus, urlencode

from config import AUDIO_EXTENSIONS, GROUP_TITLES, TYPE_LABELS
from matching import _clean_track_title, _normalize, _track_length, clean_title


_YT_TYPE_CACHE: dict[str, tuple[float, dict[str, str]]] = {}


_YT_TYPE_TTL = 3600


def yt_music_release_types(artist_name: str) -> dict[str, str]:
    """titulo normalizado -> 'Album'/'Single'/'EP' segun la propia YouTube Music (via ytmusicapi).

    Independiente de Lidarr/MusicBrainz: sirve para clasificar bien lo que
    Lidarr aun no tiene catalogado, en vez de adivinar por numero de archivos.
    """
    cached = _YT_TYPE_CACHE.get(artist_name)
    if cached and time.time() - cached[0] < _YT_TYPE_TTL:
        return cached[1]

    types: dict[str, str] = {}
    try:
        from ytmusicapi import YTMusic

        yt = YTMusic()
        results = yt.search(artist_name, filter="artists")
        if results:
            artist = yt.get_artist(results[0]["browseId"])

            def _shelf_items(shelf: dict) -> list[dict]:
                if shelf.get("params"):
                    try:
                        return yt.get_artist_albums(shelf["browseId"], shelf["params"])
                    except Exception:  # noqa: BLE001
                        return shelf.get("results", [])
                return shelf.get("results", [])

            for item in _shelf_items(artist.get("singles", {})):
                types[_normalize(item["title"])] = item.get("type") or "Single"
            for item in _shelf_items(artist.get("albums", {})):
                types[_normalize(item["title"])] = "Album"
    except Exception:  # noqa: BLE001
        pass

    _YT_TYPE_CACHE[artist_name] = (time.time(), types)
    return types


def search_ytmusic_albums(query: str) -> list[dict]:
    """Busca albumes/EPs/singles en YouTube Music y devuelve la playlist
    descargable de cada uno (para anadirla directamente a subscriptions.yaml)."""
    if not query.strip():
        return []
    try:
        from ytmusicapi import YTMusic
    except ImportError:
        return []
    out: list[dict] = []
    try:
        yt = YTMusic()
        results = yt.search(query, filter="albums", limit=15)
        for item in results:
            browse_id = item.get("browseId")
            if not browse_id:
                continue
            try:
                album = yt.get_album(browse_id)
            except Exception:  # noqa: BLE001
                continue
            playlist_id = album.get("audioPlaylistId")
            if not playlist_id:
                continue
            artists = item.get("artists") or []
            artist_name = artists[0]["name"] if artists else ""
            thumbs = item.get("thumbnails") or []
            out.append(
                {
                    "title": item.get("title", ""),
                    "artist": artist_name,
                    "year": item.get("year", ""),
                    "type": item.get("type", "Album"),
                    "thumb": thumbs[0]["url"] if thumbs else "",
                    "playlist_url": f"https://music.youtube.com/playlist?list={playlist_id}",
                }
            )
    except Exception:  # noqa: BLE001
        pass
    return out


def match_yt_type(folder_name: str, yt_types: dict[str, str]) -> str | None:
    """Solo coincidencia exacta, por la misma razon que match_album."""
    return yt_types.get(_normalize(clean_title(folder_name)))


def classify_release(
    folder_name: str, n_files: int, lidarr_album: dict | None, yt_type: str | None = None
) -> dict:
    """Devuelve info de tipo + estado de una carpeta.

    Orden de confianza: album de Lidarr (real) > tipo real de YouTube Music
    (via ytmusicapi) > adivinado por numero de archivos (ultimo recurso).
    """
    if lidarr_album is not None:
        label = TYPE_LABELS.get(lidarr_album.get("albumType", "Album"), lidarr_album.get("albumType", "Album"))
        if "Live" in (lidarr_album.get("secondaryTypes") or []):
            label += " (directo)"
        statistics = lidarr_album.get("statistics") or {}
        percent = statistics.get("percentOfTracks", 0)
        if percent >= 100:
            status = "imported"
        elif statistics.get("trackFileCount", 0) > 0:
            status = "partial"
        else:
            status = "pending"
        return {
            "type_label": label,
            "type_class": lidarr_album.get("albumType", "other").lower(),
            "estimated": False,
            "lidarr_status": status,
            "lidarr_percent": percent,
            "lidarr_title": lidarr_album["title"],
            "lidarr_album_id": lidarr_album["id"],
        }
    if yt_type:
        return {
            "type_label": TYPE_LABELS.get(yt_type, yt_type),
            "type_class": yt_type.lower(),
            "estimated": False,
            "lidarr_status": "none",
            "lidarr_percent": None,
            "lidarr_title": None,
            "lidarr_album_id": None,
        }
    if n_files >= 5:
        label, cls = "Album?", "album"
    elif n_files >= 2:
        label, cls = "EP?", "ep"
    else:
        label, cls = "Single?", "single"
    return {
        "type_label": label,
        "type_class": cls,
        "estimated": True,
        "lidarr_status": "none",
        "lidarr_percent": None,
        "lidarr_title": None,
        "lidarr_album_id": None,
    }


def build_musicbrainz_seed_url(
    artist_name: str, folder_name: str, folder_path: Path, release_type: str, artist_mbid: str | None
) -> str:
    """URL que abre el formulario 'Add Release' de MusicBrainz ya relleno.

    No envia nada: el usuario revisa y confirma el alta el mismo, con su
    propia cuenta. Ver https://musicbrainz.org/doc/Development/Release_Editor_Seeding
    """
    title = re.sub(r"^\[\d{4}\]\s*", "", folder_name)
    year_match = re.match(r"^\[(\d{4})\]", folder_name)

    params: dict[str, str] = {
        "name": title,
        "type": TYPE_LABELS.get(release_type, release_type),
        "mediums.0.format": "Digital Media",
        "artist_credit.names.0.name": artist_name,
    }
    if artist_mbid:
        params["artist_credit.names.0.mbid"] = artist_mbid
    if year_match:
        params["events.0.date.year"] = year_match.group(1)

    files = (
        sorted(f for f in folder_path.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS)
        if folder_path.is_dir()
        else []
    )
    for i, f in enumerate(files):
        _, clean_title = _clean_track_title(f.name, artist_name)
        params[f"mediums.0.track.{i}.name"] = clean_title
        length = _track_length(f)
        if length:
            params[f"mediums.0.track.{i}.length"] = length

    params["edit_note"] = "Datos obtenidos de YouTube Music; revisar antes de confirmar."

    # MusicBrainz espera indices como "._0_." en vez de ".0."
    seed_params = {re.sub(r"\.(\d+)\.", r"._\1_.", key): value for key, value in params.items()}
    return "https://musicbrainz.org/release/add?" + urlencode(seed_params)
