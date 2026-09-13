"""Catalogo de enlaces Lidarr <-> YouTube Music.

El panel emparejaba carpeta con album cada vez, por nombre, y ese emparejamiento
se perdia en cuanto algo se renombraba. Aqui queda escrito: que artista de
Lidarr es que artista de YouTube Music, y que album de Lidarr es que playlist.
El fichero se puede subir al repo, asi que el emparejamiento sobrevive a
reinstalar el contenedor.

`rebuild_catalog()` lo construye consultando ambos lados. `recheck_catalog()`
vuelve a mirar y dice en que se han desincronizado.
"""

import json
import time
from datetime import datetime, timezone

import requests

from config import CATALOG_PATH
from lidarr_api import lidarr_albums_for_artist, lidarr_get, monitored_release_id
from matching import _normalize, _similarity, clean_title

YT_ALBUM_URL = "https://music.youtube.com/playlist?list="
YT_ARTIST_URL = "https://music.youtube.com/channel/"

# Por debajo de esto no damos por bueno un emparejamiento automatico: mejor
# dejarlo marcado como dudoso que escribir un enlace equivocado en el catalogo.
LINK_THRESHOLD = 0.82


def load_catalog() -> dict:
    try:
        return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"generated": None, "artists": {}}


def save_catalog(data: dict) -> None:
    CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CATALOG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def fetch_ytmusic_artist(artist_name: str) -> dict:
    """Artista de YouTube Music con todos sus lanzamientos.

    Devuelve el browseId del artista (para poder comprobar que es EL artista,
    no otro con el mismo nombre) y la lista de albumes con su playlistId, que
    es el enlace que de verdad importa."""
    out: dict = {"name": None, "browseId": None, "releases": [], "error": None}
    try:
        from ytmusicapi import YTMusic

        yt = YTMusic()
        hits = yt.search(artist_name, filter="artists")
        if not hits:
            out["error"] = "YouTube Music no encuentra ese artista"
            return out
        best = hits[0]
        out["name"] = best.get("artist")
        out["browseId"] = best.get("browseId")
        artist = yt.get_artist(best["browseId"])

        def shelf_items(shelf: dict) -> list[dict]:
            if not shelf:
                return []
            if shelf.get("params"):
                try:
                    return yt.get_artist_albums(shelf["browseId"], shelf["params"])
                except Exception:  # noqa: BLE001
                    return shelf.get("results", [])
            return shelf.get("results", [])

        seen = set()
        for key, default_type in (("albums", "Album"), ("singles", "Single")):
            for item in shelf_items(artist.get(key, {})):
                pid = item.get("playlistId")
                bid = item.get("browseId")
                tracks = None
                # La estanteria de albumes llega sin playlistId, solo con el
                # browseId; hay que pedir el album para sacar la playlist de
                # verdad. De paso viene el numero de pistas, que es lo que
                # permite comparar con Lidarr.
                if not pid and bid:
                    try:
                        det = yt.get_album(bid)
                        pid = det.get("audioPlaylistId")
                        tracks = det.get("trackCount") or len(det.get("tracks") or [])
                    except Exception:  # noqa: BLE001
                        pass
                clave = pid or bid
                if not clave or clave in seen:
                    continue
                seen.add(clave)
                out["releases"].append(
                    {
                        "title": item.get("title"),
                        "year": item.get("year"),
                        "type": item.get("type") or default_type,
                        "playlistId": pid,
                        "browseId": bid,
                        "tracks": tracks,
                        "url": (YT_ALBUM_URL + pid) if pid else f"https://music.youtube.com/browse/{bid}",
                    }
                )
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def _clave(rel: dict) -> str:
    """Identidad estable de un lanzamiento de YouTube Music."""
    return rel.get("playlistId") or rel.get("browseId") or (rel.get("title") or "")


def _best_release(lidarr_title: str, releases: list[dict]) -> tuple[dict | None, float]:
    target = _normalize(clean_title(lidarr_title))
    best, score = None, 0.0
    for rel in releases:
        s = _similarity(target, _normalize(clean_title(rel.get("title") or "")))
        if s > score:
            best, score = rel, s
    return best, score


def rebuild_catalog(artist_name: str | None = None) -> tuple[bool, str]:
    """Reconstruye el catalogo cruzando Lidarr con YouTube Music."""
    try:
        artists = lidarr_get("/artist")
    except requests.RequestException as exc:
        return False, f"Fallo hablando con Lidarr: {exc}"
    if artist_name:
        target = _normalize(artist_name)
        artists = [a for a in artists if _normalize(a["artistName"]) == target]
        if not artists:
            return False, f"'{artist_name}' no esta en Lidarr."

    data = load_catalog()
    data.setdefault("artists", {})
    linked = dudosos = huerfanos = 0

    for art in artists:
        yt = fetch_ytmusic_artist(art["artistName"])
        entry = {
            "lidarr": {
                "id": art["id"],
                "name": art["artistName"],
                "mbid": art.get("foreignArtistId"),
                "path": art.get("path"),
            },
            "ytmusic": {
                "name": yt["name"],
                "browseId": yt["browseId"],
                "url": (YT_ARTIST_URL + yt["browseId"]) if yt["browseId"] else None,
                "error": yt["error"],
            },
            # Si YouTube Music devuelve otro nombre, puede ser un homonimo:
            # se marca para revisarlo a mano en vez de darlo por bueno.
            "misma_persona": (
                None
                if not yt["name"]
                else _similarity(_normalize(art["artistName"]), _normalize(yt["name"])) >= 0.9
            ),
            "albums": {},
        }

        try:
            albums = lidarr_albums_for_artist(art["id"])
        except requests.RequestException:
            albums = []
        usadas: set[str] = set()
        for al in albums:
            st = al.get("statistics") or {}
            libres = [r for r in yt["releases"] if _clave(r) not in usadas]
            rel, score = _best_release(al["title"], libres)
            record = {
                "title": al["title"],
                "mbid": al.get("foreignAlbumId"),
                "type": al.get("albumType"),
                "year": (al.get("releaseDate") or "")[:4],
                "tracks": st.get("trackCount"),
                "have": st.get("trackFileCount"),
                "release_mbid": None,
                "ytmusic": None,
                "confianza": round(score, 2),
            }
            rid = monitored_release_id(al)
            for r in al.get("releases", []):
                if r.get("id") == rid:
                    record["release_mbid"] = r.get("foreignReleaseId")
                    record["release_tracks"] = r.get("trackCount")
            if rel and score >= LINK_THRESHOLD:
                usadas.add(_clave(rel))
                record["ytmusic"] = rel
                linked += 1
            elif rel:
                record["candidato"] = rel
                dudosos += 1
            else:
                huerfanos += 1
            entry["albums"][str(al["id"])] = record

        # Lo que YouTube Music tiene y Lidarr no: es la lista de lo que falta
        # por dar de alta, que es justo lo que se pierde de vista.
        entry["solo_en_ytmusic"] = [r for r in yt["releases"] if _clave(r) not in usadas]
        data["artists"][str(art["id"])] = entry

    data["generated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_catalog(data)
    total_yt = sum(len(a.get("solo_en_ytmusic", [])) for a in data["artists"].values())
    return True, (
        f"Catalogo reconstruido: {linked} album(es) enlazados, {dudosos} dudosos, "
        f"{huerfanos} sin equivalente en YouTube Music, {total_yt} lanzamiento(s) de "
        f"YouTube Music que Lidarr no tiene. Guardado en {CATALOG_PATH}."
    )


def recheck_catalog() -> tuple[bool, list[dict], str]:
    """Compara el catalogo guardado con como estan hoy los dos lados.

    No toca nada: solo dice donde se han separado, que es lo que hace falta
    para fiarse de lo que muestra el panel."""
    data = load_catalog()
    if not data.get("artists"):
        return False, [], "El catalogo esta vacio. Pulsa 'Reconstruir catalogo' primero."

    filas: list[dict] = []
    for entry in data["artists"].values():
        nombre = entry["lidarr"]["name"]
        yt = entry.get("ytmusic") or {}
        if yt.get("error"):
            filas.append({"artista": nombre, "album": "-", "estado": "error",
                          "detalle": f"YouTube Music: {yt['error']}"})
        elif entry.get("misma_persona") is False:
            filas.append({"artista": nombre, "album": "-", "estado": "revisar",
                          "detalle": f"YouTube Music devuelve '{yt.get('name')}', puede ser otro artista",
                          "url": yt.get("url")})

        try:
            albums = {str(a["id"]): a for a in lidarr_albums_for_artist(entry["lidarr"]["id"])}
        except requests.RequestException as exc:
            filas.append({"artista": nombre, "album": "-", "estado": "error",
                          "detalle": f"Lidarr: {exc}"})
            continue

        for aid, rec in entry.get("albums", {}).items():
            al = albums.get(aid)
            if al is None:
                filas.append({"artista": nombre, "album": rec["title"], "estado": "desaparecido",
                              "detalle": "estaba en el catalogo y ya no esta en Lidarr"})
                continue
            st = al.get("statistics") or {}
            have, total = st.get("trackFileCount", 0), st.get("trackCount", 0)
            if rec.get("ytmusic") is None:
                estado = "dudoso" if rec.get("candidato") else "sin enlace"
                detalle = (
                    f"candidato: {rec['candidato']['title']} ({rec['confianza']:.0%})"
                    if rec.get("candidato")
                    else "no hay nada parecido en YouTube Music"
                )
                filas.append({"artista": nombre, "album": rec["title"], "estado": estado,
                              "detalle": detalle,
                              "url": (rec.get("candidato") or {}).get("url")})
            elif total and have < total:
                filas.append({"artista": nombre, "album": rec["title"], "estado": "incompleto",
                              "detalle": f"{have}/{total} pistas",
                              "url": rec["ytmusic"]["url"]})
            if rec.get("release_mbid") != _release_mbid_now(al):
                filas.append({"artista": nombre, "album": rec["title"], "estado": "edicion cambiada",
                              "detalle": "la edicion monitorizada en Lidarr ya no es la del catalogo"})

        for rel in entry.get("solo_en_ytmusic", []):
            filas.append({"artista": nombre, "album": rel["title"], "estado": "falta en Lidarr",
                          "detalle": f"{rel.get('type') or 'Album'} {rel.get('year') or ''}".strip(),
                          "url": rel["url"]})

    orden = {"error": 0, "revisar": 1, "desaparecido": 2, "edicion cambiada": 3,
             "sin enlace": 4, "dudoso": 5, "incompleto": 6, "falta en Lidarr": 7}
    filas.sort(key=lambda f: (orden.get(f["estado"], 9), f["artista"], f["album"]))
    resumen: dict[str, int] = {}
    for f in filas:
        resumen[f["estado"]] = resumen.get(f["estado"], 0) + 1
    texto = ", ".join(f"{v} {k}" for k, v in sorted(resumen.items(), key=lambda x: orden.get(x[0], 9)))
    generado = data.get("generated") or "?"
    return True, filas, (f"Catalogo del {generado}: {texto}." if filas else
                         f"Catalogo del {generado}: todo cuadra.")


def _release_mbid_now(album: dict) -> str | None:
    rid = monitored_release_id(album)
    for r in album.get("releases", []):
        if r.get("id") == rid:
            return r.get("foreignReleaseId")
    return None
