"""Etiquetas y letras dentro de los ficheros.

Jellyfin y Navidrome agrupan por las etiquetas del fichero, no por la carpeta,
y un .lrc suelto se pierde en cuanto se renombra el audio: por eso todo lo
importante acaba dentro del propio fichero."""

import re
import threading
import time
from pathlib import Path

import requests

from config import LIBRARY_PATH, LRCLIB_URL, LYRICS_SWEEP_HOURS, local_path

from lidarr_api import lidarr_get

from matching import _normalize, _file_duration
from notifications import notify_telegram

# Claves que se borran antes de escribir: si unos ficheros del mismo disco
# las traen y otros no (o con valores distintos), Navidrome y Jellyfin parten
# el album en dos. Pasa con los MBID y con la fecha: 10 ficheros con
# date='2019' y 2 con '2019-03-22' salian como dos albumes 'Nuclear'.
_TAGS_TO_RESET = (
    "artist", "artists", "albumartist", "albumartists", "album", "title",
    "tracknumber", "track", "discnumber", "disc", "disctotal", "totaldiscs",
    "date", "year", "originaldate", "originalyear", "releasecountry",
    "musicbrainz_albumid", "musicbrainz_releasegroupid", "musicbrainz_artistid",
    "musicbrainz_albumartistid", "musicbrainz_trackid", "musicbrainz_releasetrackid",
    "musicbrainz_albumtype", "musicbrainz_albumstatus",
    "media", "label", "genre", "language", "encoder",
)

def retag_audio_file(
    path: Path,
    artist: str,
    album: str,
    title: str,
    track_num: int,
    disc_num: int | None = None,
    year: str | None = None,
    ids: dict | None = None,
) -> bool:
    """Reescribe las etiquetas con los valores reales de Lidarr.

    Jellyfin y Navidrome agrupan por la etiqueta ARTIST del fichero, no por la
    carpeta. Tal como vienen de YouTube aparecen como artistas distintos
    ('Mago de Oz', 'Mägo de Oz', 'Mago De Oz', 'Mägo de Oz ' con espacio) y los
    que vienen sin etiqueta caen en 'Desconocido'. Lidarr no sabe escribir
    etiquetas en Opus (su RetagFiles peta), asi que lo hacemos aqui."""
    if not path.is_file():
        return False
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(path, easy=True)
    except Exception:  # noqa: BLE001
        return False
    if audio is None:
        return False

    # ytdl-sub escribe variantes redundantes (ARTISTS, ALBUM_ARTIST, "ALBUM ARTIST"
    # con espacio...) que segun el reproductor pueden ganarle a la correcta.
    reset = {t.replace("_", "") for t in _TAGS_TO_RESET}
    try:
        raw = getattr(audio, "tags", None)
        if raw is not None and hasattr(raw, "keys"):
            for key in list(raw.keys()):
                if str(key).lower().replace(" ", "").replace("_", "") in reset:
                    try:
                        del raw[key]
                    except Exception:  # noqa: BLE001
                        pass
    except Exception:  # noqa: BLE001
        pass

    values = {
        "artist": artist,
        "albumartist": artist,
        "album": album,
        "tracknumber": str(track_num),
    }
    if title:
        values["title"] = title
    if disc_num:
        values["discnumber"] = str(disc_num)
    if year:
        values["date"] = year
    # Los identificadores de MusicBrainz son lo que usan los reproductores
    # para decidir que dos ficheros son el mismo disco. Escribirlos iguales en
    # todas las pistas es lo que evita que el album salga partido.
    for key, value in (ids or {}).items():
        if value:
            values[key] = value

    for key, value in values.items():
        try:
            audio[key] = value
        except Exception:  # noqa: BLE001
            pass
    try:
        audio.save()
    except Exception:  # noqa: BLE001
        return False
    return True

def retag_library(artist_name: str | None = None) -> tuple[bool, str]:
    """Normaliza las etiquetas de TODO lo que ya esta en la libreria usando
    los valores canonicos de Lidarr. Arregla los artistas duplicados y el
    'Desconocido' de los reproductores."""
    try:
        artists = lidarr_get("/artist")
    except requests.RequestException as exc:
        return False, f"No pude leer los artistas de Lidarr: {exc}"
    if artist_name:
        artists = [a for a in artists if _normalize(a["artistName"]) == _normalize(artist_name)]
        if not artists:
            return False, f"'{artist_name}' no esta en Lidarr."

    done = failed = missing = 0
    for art in artists:
        canonical = art["artistName"]
        try:
            albums = {a["id"]: a for a in lidarr_get("/album", artistId=art["id"])}
            tracks = lidarr_get("/track", artistId=art["id"])
            files = {f["id"]: f for f in lidarr_get("/trackfile", artistId=art["id"])}
        except requests.RequestException:
            continue
        # MBID de la edicion monitorizada de cada album (el que va en
        # musicbrainz_albumid y por el que agrupan los reproductores).
        release_info = {}
        for aid, al in albums.items():
            for r in al.get("releases", []):
                if r.get("monitored"):
                    release_info[aid] = r
                    break
        for t in tracks:
            fid = t.get("trackFileId")
            if not fid or fid not in files:
                continue
            lidarr_path = files[fid].get("path") or ""
            # La ruta que ve Lidarr y la que vemos aqui difieren en el prefijo
            # del montaje: /media/music/... vs /library/...
            rel = lidarr_path.split("/media/music/", 1)[-1] if "/media/music/" in lidarr_path else None
            if rel is None:
                continue
            path = LIBRARY_PATH / rel
            if not path.is_file():
                missing += 1
                continue
            al = albums.get(t.get("albumId")) or {}
            # Fecha completa (no solo el ano): Lidarr escribe 'YYYY-MM-DD' y si
            # unos ficheros llevan una y otros otra, el album sale partido.
            year = (al.get("releaseDate") or "")[:10] or None
            num = int(t["trackNumber"]) if str(t.get("trackNumber", "")).isdigit() else 1
            rel = release_info.get(t.get("albumId")) or {}
            ids = {
                "musicbrainz_artistid": art.get("foreignArtistId"),
                "musicbrainz_albumartistid": art.get("foreignArtistId"),
                "musicbrainz_releasegroupid": al.get("foreignAlbumId"),
                "musicbrainz_albumid": rel.get("foreignReleaseId"),
                "musicbrainz_trackid": t.get("foreignRecordingId"),
                "musicbrainz_releasetrackid": t.get("foreignTrackId"),
                "musicbrainz_albumtype": (al.get("albumType") or "").lower() or None,
                "musicbrainz_albumstatus": (rel.get("status") or "").lower() or None,
                "media": rel.get("format"),
                "disctotal": str(rel["mediumCount"]) if rel.get("mediumCount") else None,
                "genre": (al.get("genres") or [None])[0],
            }
            if retag_audio_file(
                path, canonical, al.get("title", ""), t.get("title", ""), num,
                t.get("mediumNumber"), year, ids,
            ):
                done += 1
            else:
                failed += 1

    msg = f"Etiquetas normalizadas en {done} fichero(s)"
    if failed:
        msg += f", {failed} fallaron"
    if missing:
        msg += f", {missing} no estaban en disco"
    if done:
        notify_telegram(f"\U0001f3f7\ufe0f Etiquetas normalizadas: {done} fichero(s)")
    return done > 0, msg

def _write_lyrics_tag(path: Path, text: str) -> bool:
    """Mete la letra dentro del fichero.

    Navidrome y Amperfy leen primero la letra embebida; un .lrc suelto se
    pierde en cuanto se renombra el audio (que es justo lo que hace la
    recolocacion de pistas), asi que la guardamos dentro."""
    try:
        from mutagen import File as MutagenFile
        from mutagen.id3 import ID3, USLT

        if path.suffix.lower() == ".mp3":
            try:
                tags = ID3(path)
            except Exception:  # noqa: BLE001
                from mutagen.id3 import ID3NoHeaderError  # noqa: F401

                tags = ID3()
            tags.delall("USLT")
            tags.add(USLT(encoding=3, lang="spa", desc="", text=text))
            tags.save(path)
            return True
        audio = MutagenFile(path)
        if audio is None:
            return False
        if audio.tags is None:
            audio.add_tags()
        audio.tags["LYRICS"] = text
        audio.save()
        return True
    except Exception:  # noqa: BLE001
        return False

def _read_lyrics_tag(path: Path) -> bool:
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(path)
        tags = getattr(audio, "tags", None)
        if not tags:
            return False
        keys = [str(k).lower() for k in tags.keys()]
        return any("lyric" in k or k.startswith("uslt") for k in keys)
    except Exception:  # noqa: BLE001
        return False

def _fetch_lrclib(artist: str, title: str, album: str, duration: float | None) -> str | None:
    """Busca la letra en LRCLIB (publico, sin clave). Se pide con la duracion
    para no traer la letra de otra version de la misma cancion."""
    params = {"artist_name": artist, "track_name": title, "album_name": album}
    if duration:
        params["duration"] = int(round(duration))
    try:
        resp = requests.get(LRCLIB_URL, params=params, timeout=20,
                            headers={"User-Agent": "ytdl-lidarr-panel"})
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:  # noqa: BLE001
        return None
    return data.get("syncedLyrics") or data.get("plainLyrics") or None

def sync_lyrics(
    artist_name: str | None = None,
    fetch_missing: bool = True,
    album_id: int | None = None,
) -> tuple[bool, str]:
    """Deja las letras dentro de los ficheros, para que se vean en Navidrome
    y en Amperfy.

    1) Embebe los .lrc que ya hay al lado del audio.
    2) Recupera los .lrc que quedaron huerfanos al renombrar, emparejandolos
       por duracion con el audio de la misma carpeta.
    3) Descarga de LRCLIB las que falten, usando artista/titulo/duracion de
       Lidarr para no traer la letra de otra version.

    Con `album_id` se limita a un solo album: eso es lo que se usa justo
    despues de importar, donde son cuatro llamadas y no merece la pena barrer
    la libreria entera.
    """
    try:
        artists = lidarr_get("/artist")
    except requests.RequestException as exc:
        return False, f"Fallo hablando con Lidarr: {exc}"
    if artist_name:
        target = _normalize(artist_name)
        artists = [a for a in artists if _normalize(a["artistName"]) == target]
        if not artists:
            return False, f"'{artist_name}' no esta en Lidarr."

    embedded_local = 0
    embedded_orphan = 0
    downloaded = 0
    already = 0
    missing: list[str] = []

    for art in artists:
        try:
            albums = {a["id"]: a for a in lidarr_get("/album", artistId=art["id"])}
            tracks = lidarr_get("/track", artistId=art["id"])
            tfiles = {f["id"]: f for f in lidarr_get("/trackfile", artistId=art["id"])}
        except requests.RequestException:
            continue
        for t in tracks:
            if album_id is not None and t.get("albumId") != album_id:
                continue
            fid = t.get("trackFileId")
            if not fid or fid not in tfiles:
                continue
            path = local_path(tfiles[fid].get("path") or "")
            if not path.is_file():
                continue
            if _read_lyrics_tag(path):
                already += 1
                continue

            # 1) .lrc con el mismo nombre
            text = None
            source = None
            lrc = path.with_suffix(".lrc")
            if not lrc.is_file():
                lrc = path.with_suffix(".txt")
            if lrc.is_file():
                try:
                    text = lrc.read_text(encoding="utf-8", errors="replace")
                    source = "local"
                except OSError:
                    text = None

            # 2) .lrc huerfano en la misma carpeta, emparejado por duracion
            if not text:
                duration = _file_duration(path)
                if duration:
                    for cand in path.parent.glob("*.lrc"):
                        if cand.with_suffix(path.suffix).is_file():
                            continue  # ya es de otro audio
                        num = cand.name.split(" - ", 1)[0].strip()
                        if num.isdigit() and int(num) == (t.get("trackNumber") or -1):
                            try:
                                text = cand.read_text(encoding="utf-8", errors="replace")
                                source = "orphan"
                            except OSError:
                                text = None
                            break

            # 3) LRCLIB
            if not text and fetch_missing:
                album = albums.get(t.get("albumId"), {})
                text = _fetch_lrclib(
                    art["artistName"],
                    str(t.get("title") or ""),
                    str(album.get("title") or ""),
                    (t.get("duration") or 0) / 1000 or _file_duration(path),
                )
                source = "lrclib" if text else None

            if not text or not text.strip():
                missing.append(f"{art['artistName']} - {t.get('title')}")
                continue
            if _write_lyrics_tag(path, text.strip()):
                if source == "local":
                    embedded_local += 1
                elif source == "orphan":
                    embedded_orphan += 1
                else:
                    downloaded += 1
            else:
                missing.append(f"{art['artistName']} - {t.get('title')} (no pude escribir la etiqueta)")

    msg = (
        f"Letras: {embedded_local} embebidas de .lrc locales, {embedded_orphan} recuperadas de .lrc "
        f"huerfanos, {downloaded} descargadas de LRCLIB, {already} ya la tenian. "
        f"Sin letra: {len(missing)}."
    )
    if missing:
        msg += " Ej.: " + "; ".join(missing[:3])
    return True, msg


def _lyrics_sweep_loop() -> None:
    while True:
        time.sleep(LYRICS_SWEEP_HOURS * 3600)
        try:
            _ok, msg = sync_lyrics()
            print(f"[letras] repaso periodico: {msg}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[letras] el repaso periodico fallo: {exc}", flush=True)


def start_lyrics_sweep() -> str:
    """Repaso de fondo cada LYRICS_SWEEP_HOURS horas.

    Solo pide a LRCLIB las que sigan sin letra, asi que reintenta las que
    antes no estaban (LRCLIB va anadiendo con el tiempo) sin repetir trabajo
    sobre las que ya la tienen dentro."""
    if LYRICS_SWEEP_HOURS <= 0:
        return "Repaso de letras desactivado (LYRICS_SWEEP_HOURS=0)."
    threading.Thread(target=_lyrics_sweep_loop, daemon=True).start()
    return f"Repaso de letras cada {LYRICS_SWEEP_HOURS:g} h."
