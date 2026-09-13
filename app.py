#!/usr/bin/env python3
"""Panel web: anadir canales de YouTube Music a ytdl-sub y ver el progreso,
sin tocar SSH ni YAML a mano.

No descarga nada por si mismo: escribe en subscriptions.yaml (montado
compartido con el contenedor ytdl-sub) y deja que su propio cron lo recoja.
Tampoco intenta emparejar pistas automaticamente en Lidarr -- su matcher
falla con titulos "sucios" de YouTube (repite el artista, "(Lyric Video)",
etc.), asi que ese ultimo paso lo hace una persona en la UI de Lidarr,
para lo cual este panel da el enlace y la ruta ya calculados.

Lo unico que SI automatiza contra Lidarr es anadir el artista (accion segura:
solo registra la entidad, no importa audio a ciegas).
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import unicodedata
from pathlib import Path
from difflib import SequenceMatcher
from urllib.parse import urlencode

import requests
import yaml
from flask import Flask, redirect, render_template_string, request, url_for

app = Flask(__name__)

SUBSCRIPTIONS_PATH = Path(os.environ.get("SUBSCRIPTIONS_PATH", "/ytdl-config/subscriptions.yaml"))
DISMISSED_PATH = Path(os.environ.get("DISMISSED_PATH", "/ytdl-config/dismissed.json"))
OVERRIDES_PATH = Path(os.environ.get("OVERRIDES_PATH", "/ytdl-config/overrides.json"))
STAGING_PATH = Path(os.environ.get("STAGING_PATH", "/staging"))
MUSIC_DIRECTORY = os.environ.get("MUSIC_DIRECTORY", "/music")  # como lo ve ytdl-sub

LIDARR_URL = os.environ.get("LIDARR_URL", "http://lidarr:8686").rstrip("/")
LIDARR_API_KEY = os.environ.get("LIDARR_API_KEY", "")
LIDARR_WEB_URL = os.environ.get("LIDARR_WEB_URL", "http://192.168.1.136:8686").rstrip("/")
LIDARR_QUALITY_PROFILE_ID = int(os.environ.get("LIDARR_QUALITY_PROFILE_ID", "1"))
LIDARR_ROOT_FOLDER_ID = int(os.environ.get("LIDARR_ROOT_FOLDER_ID", "1"))
LIDARR_STAGING_PATH = os.environ.get("LIDARR_STAGING_PATH", "/media/youtube-music")
LIBRARY_PATH = Path(os.environ.get("LIBRARY_PATH", "/library"))

YTDL_SUB_CONTAINER = os.environ.get("YTDL_SUB_CONTAINER", "ytdl-sub")
YTDL_SUB_RUN_USER = os.environ.get("YTDL_SUB_RUN_USER", "568:568")
# Lidarr no manda notificaciones de las importaciones manuales (solo de las
# que vienen de un cliente de descarga), asi que avisamos desde aqui.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

DEFAULT_CATEGORY = "Rock Espanol"


# --------------------------------------------------------------------------
# subscriptions.yaml
# --------------------------------------------------------------------------


def load_subscriptions() -> dict:
    if not SUBSCRIPTIONS_PATH.is_file():
        return {"__preset__": {"overrides": {"music_directory": MUSIC_DIRECTORY}}, "YouTube Releases": {}}
    with SUBSCRIPTIONS_PATH.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    data.setdefault("__preset__", {"overrides": {"music_directory": MUSIC_DIRECTORY}})
    data.setdefault("YouTube Releases", {})
    return data


def save_subscriptions(data: dict) -> None:
    tmp = SUBSCRIPTIONS_PATH.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False, default_flow_style=False)
    tmp.replace(SUBSCRIPTIONS_PATH)


def list_artists() -> list[tuple[str, str, str]]:
    """Devuelve [(categoria, artista, url), ...] de todas las categorias."""
    data = load_subscriptions()
    releases = data.get("YouTube Releases", {}) or {}
    out = []
    for category, artists in releases.items():
        cat_label = category[2:] if category.startswith("= ") else category
        for name, url in (artists or {}).items():
            out.append((cat_label, name, url))
    return out


def add_artist(name: str, url: str, category: str) -> None:
    """Anade una URL a un artista. Si el artista ya existe (en cualquier
    categoria) con otra URL, la agrega a una lista en vez de sobreescribirla
    -- ytdl-sub acepta una lista de URLs por artista y las descarga todas
    bajo la misma carpeta."""
    data = load_subscriptions()
    releases = data.setdefault("YouTube Releases", {})

    for artists in releases.values():
        if name in (artists or {}):
            existing = artists[name]
            urls = list(existing) if isinstance(existing, list) else [existing]
            if url not in urls:
                urls.append(url)
            artists[name] = urls
            save_subscriptions(data)
            return

    cat_key = f"= {category}"
    releases.setdefault(cat_key, {})
    releases[cat_key][name] = url
    save_subscriptions(data)


# --------------------------------------------------------------------------
# staging progress
# --------------------------------------------------------------------------


AUDIO_EXTENSIONS = {".opus", ".m4a", ".mp3", ".flac", ".ogg", ".wav", ".aac", ".webm"}


def scan_staging() -> dict[str, dict]:
    """artist -> {"releases": [(album, n_files, size_bytes, mtime)], "total_size": int}"""
    result: dict[str, dict] = {}
    if not STAGING_PATH.is_dir():
        return result
    for artist_dir in sorted(STAGING_PATH.iterdir()):
        if not artist_dir.is_dir():
            continue
        releases = []
        total_size = 0
        for album_dir in sorted(artist_dir.iterdir()):
            if not album_dir.is_dir():
                continue
            files = [f for f in album_dir.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS]
            all_files = [f for f in album_dir.iterdir() if f.is_file()]
            size = sum(f.stat().st_size for f in files)
            mtime = max((f.stat().st_mtime for f in all_files), default=album_dir.stat().st_mtime)
            releases.append((album_dir.name, len(files), size, mtime))
            total_size += size
        result[artist_dir.name] = {"releases": releases, "total_size": total_size}
    return result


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


_MBID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def extract_mbid(text: str) -> str | None:
    """Acepta un MBID suelto o una URL de Lidarr/MusicBrainz que lo contenga."""
    m = _MBID_RE.search(text or "")
    return m.group(0).lower() if m else None


TYPE_LABELS = {"Album": "Album", "EP": "EP", "Single": "Single", "Broadcast": "Directo", "Other": "Otro"}
GROUP_ORDER = ["album", "ep", "single", "broadcast", "other"]
GROUP_TITLES = {"album": "Albumes", "ep": "EPs", "single": "Singles", "broadcast": "Directos", "other": "Otros"}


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
        percent = lidarr_album["statistics"].get("percentOfTracks", 0)
        if percent >= 100:
            status = "imported"
        elif lidarr_album["statistics"]["trackFileCount"] > 0:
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
        }
    if yt_type:
        return {
            "type_label": TYPE_LABELS.get(yt_type, yt_type),
            "type_class": yt_type.lower(),
            "estimated": False,
            "lidarr_status": "none",
            "lidarr_percent": None,
            "lidarr_title": None,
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
    }


# --------------------------------------------------------------------------
# Forzar ytdl-sub (via docker socket)
# --------------------------------------------------------------------------


_YTDL_ARTIST_RE = re.compile(r"Beginning subscription download for (.+)")
_YTDL_ALBUM_RE = re.compile(r"Downloading playlist: Album - (.+)")
_YTDL_ENTRY_RE = re.compile(r"Downloading entry (\d+)/(\d+): (.+)")


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def _describe_ytdl_sub_activity(log_tail: str) -> str:
    """Reconstruye un estado legible (artista - album - pista) mirando
    hacia atras en las ultimas lineas del log de ytdl-sub."""
    log_tail = _ANSI_RE.sub("", log_tail)
    lines = log_tail.splitlines()
    artist = album = entry = None
    for line in reversed(lines):
        if entry is None:
            m = _YTDL_ENTRY_RE.search(line)
            if m:
                entry = f"{m.group(3).strip()} ({m.group(1)}/{m.group(2)})"
                continue
        if album is None:
            m = _YTDL_ALBUM_RE.search(line)
            if m:
                album = m.group(1).strip()
                continue
        if artist is None:
            m = _YTDL_ARTIST_RE.search(line)
            if m:
                artist = m.group(1).strip()
                continue
        if artist and album and entry:
            break
    parts = [p for p in (artist, album, entry) if p]
    return " - ".join(parts) if parts else (lines[-1].strip() if lines else "")


def is_ytdl_sub_running() -> tuple[bool, str]:
    """Devuelve (esta_corriendo, descripcion_legible) mirando los procesos
    del contenedor ytdl-sub via el socket de docker."""
    try:
        import docker
    except ImportError:
        return False, ""
    try:
        client = docker.from_env()
        container = client.containers.get(YTDL_SUB_CONTAINER)
        top = container.top()
        running = any(
            "ytdl-sub" in " ".join(str(c) for c in proc) and "sub" in " ".join(str(c) for c in proc)
            for proc in top.get("Processes", [])
        )
        status = ""
        try:
            exit_code, output = container.exec_run(cmd=["tail", "-n", "300", "/config/.cron.log"])
            status = _describe_ytdl_sub_activity(output.decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            pass
        return running, status
    except Exception:  # noqa: BLE001
        return False, ""


def delete_staging_folder(artist: str, folder: str) -> tuple[bool, str]:
    """Borra del todo una carpeta de staging (para basura tipo
    'Artista - Videos' del canal, que nunca va a ser un album)."""
    if not artist or not folder or "/" in folder or ".." in folder or ".." in artist:
        return False, "Nombre de artista o carpeta no valido."
    target = (STAGING_PATH / artist / folder).resolve()
    try:
        base = STAGING_PATH.resolve()
        if not str(target).startswith(str(base) + os.sep):
            return False, "Ruta fuera de la carpeta de descargas, cancelado."
    except Exception:  # noqa: BLE001
        return False, "No pude resolver la ruta."
    if not target.is_dir():
        return False, f"La carpeta '{folder}' ya no existe."
    import shutil

    try:
        n = sum(1 for f in target.rglob("*") if f.is_file())
        shutil.rmtree(target)
    except Exception as exc:  # noqa: BLE001
        return False, f"No pude borrar '{folder}': {exc}"
    dismissed = load_dismissed()
    dismissed.discard(f"{artist}/{folder}")
    save_dismissed(dismissed)
    return True, f"Carpeta '{folder}' borrada ({n} archivo(s))."


# Cuanto puede desviarse la duracion de un fichero respecto a la que Lidarr
# espera para seguir considerandolo la misma grabacion.
DURATION_TOLERANCE_S = 5


def local_path(path) -> Path:
    """Traduce una ruta tal y como la ve Lidarr a la que ve este contenedor.

    Lidarr monta la libreria en /media/music y el staging en
    /media/youtube-music; aqui son LIBRARY_PATH y STAGING_PATH. Sin esta
    traduccion, leer la duracion de un fichero devuelto por /manualimport
    fallaba en silencio y el emparejamiento se quedaba sin su guardia de
    duracion (asi se colaron albumes enteros desplazados una pista)."""
    text = str(path)
    if text.startswith("/media/music/"):
        return LIBRARY_PATH / text[len("/media/music/"):]
    if text.startswith("/media/youtube-music/"):
        return STAGING_PATH / text[len("/media/youtube-music/"):]
    return Path(text)


def _file_duration(path: Path) -> float | None:
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(local_path(path))
        if audio is not None and audio.info and audio.info.length:
            return float(audio.info.length)
    except Exception:  # noqa: BLE001
        pass
    return None


def _title_variants(filename: str) -> list[str]:
    """Formas en que puede venir el titulo dentro del nombre del fichero.

    ytdl-sub guarda los singles como '01 - Leiva, Fer Casillas - Iceberg.opus',
    con los colaboradores metidos por medio, asi que probamos varios cortes.
    """
    stem = Path(filename).stem
    stem = re.sub(r"^\d{1,3}\s*-\s*", "", stem)
    stem = _TRACK_NOISE_SUFFIXES.sub("", stem)
    out = [stem]
    if " - " in stem:
        out.append(stem.rsplit(" - ", 1)[-1])
        out.append(stem.split(" - ", 1)[-1])
    return [_normalize(v) for v in out if v.strip()]


def fill_gaps_with_singles(artist_name: str) -> tuple[bool, str]:
    """Mete los singles sueltos en el hueco que les toca dentro de un album.

    Muchos adelantos se publican como single y luego entran en el disco:
    quedan descargados como carpetas de una pista mientras al album le faltan
    justo esas pistas. Aqui los emparejamos por TITULO (no por numero) y los
    importamos a su sitio."""
    artist_id = lidarr_artist_id(artist_name)
    if artist_id is None:
        return False, f"'{artist_name}' no esta anadido en Lidarr todavia."
    albums = lidarr_albums_for_artist(artist_id)
    staging = scan_staging().get(artist_name)
    if not staging or not albums:
        return False, f"No hay nada que cruzar para '{artist_name}'."

    # Huecos: pistas sin fichero de albumes incompletos.
    gaps = []  # (album, release_id, track)
    for al in albums:
        st = al.get("statistics") or {}
        if not st.get("totalTrackCount") or st.get("trackFileCount", 0) >= st["totalTrackCount"]:
            continue
        release_id = monitored_release_id(al)
        if release_id is None:
            continue
        try:
            for t in lidarr_get("/track", albumReleaseId=release_id):
                if not t.get("hasFile") and t.get("title"):
                    gaps.append((al, release_id, t))
        except requests.RequestException:
            continue
    if not gaps:
        return False, f"'{artist_name}' no tiene huecos de pista que rellenar."

    # Carpetas sueltas pequenas que no son ya un album emparejado.
    loose = []
    for folder, n_files, _size, _mtime in staging["releases"]:
        if not 1 <= n_files <= 3:
            continue
        if resolve_album(artist_name, folder, albums):
            continue
        loose.append(folder)
    if not loose:
        return False, f"'{artist_name}' no tiene singles sueltos sin emparejar."

    canonical_artist = lidarr_get(f"/artist/{artist_id}").get("artistName", artist_name)
    imported, used_tracks, rejected = [], set(), []
    for folder in loose:
        folder_path = f"{LIDARR_STAGING_PATH}/{artist_name}/{folder}"
        try:
            candidates = lidarr_get("/manualimport", folder=folder_path, filterExistingFiles="false")
        except requests.RequestException:
            continue
        files = []
        for c in candidates:
            fname = c["path"].rsplit("/", 1)[-1]
            variants = _title_variants(fname) + [_normalize(clean_title(folder))]
            best = None
            best_score = 0.0
            for al, release_id, track in gaps:
                if track["id"] in used_tracks:
                    continue
                target = _normalize(track["title"])
                score = max((_similarity(v, target) for v in variants), default=0.0)
                if any(v == target or v.endswith(" " + target) for v in variants):
                    score = 1.0
                if score > best_score:
                    best, best_score = (al, release_id, track), score
            if best is None or best_score < 0.90:
                continue
            al, release_id, track = best
            # Un single suelto suele ser otra version (mezcla distinta, con
            # colaboracion, edit de radio...). Si la duracion no cuadra con la
            # que Lidarr espera, no es la grabacion del album: mejor dejarlo
            # fuera que meter una version que no toca.
            expected = (track.get("duration") or 0) / 1000
            actual = _file_duration(STAGING_PATH / artist_name / folder / fname)
            if expected and actual and abs(actual - expected) > DURATION_TOLERANCE_S:
                rejected.append(
                    f"{track.get('title')} ({actual:.0f}s vs {expected:.0f}s esperados)"
                )
                continue
            used_tracks.add(track["id"])
            try:
                retag_audio_file(
                    STAGING_PATH / artist_name / folder / fname,
                    canonical_artist,
                    al["title"],
                    track.get("title", ""),
                    int(track["trackNumber"]) if str(track.get("trackNumber", "")).isdigit() else 1,
                )
            except Exception:  # noqa: BLE001
                pass
            files.append(
                (
                    {
                        "id": c["id"],
                        "path": c["path"],
                        "artistId": artist_id,
                        "albumId": al["id"],
                        "albumReleaseId": release_id,
                        "trackIds": [track["id"]],
                        "quality": c["quality"],
                        "disableReleaseSwitching": False,
                    },
                    f"{folder} -> {al['title']} #{track.get('trackNumber')} {track.get('title')}",
                )
            )
        if not files:
            continue
        status, resp = lidarr_post(
            "/command", {"name": "ManualImport", "files": [f for f, _ in files], "importMode": "move"}
        )
        if status in (200, 201):
            imported.extend(label for _, label in files)

    nota = ""
    if rejected:
        nota = (
            f" | {len(rejected)} descartado(s) porque la duracion no cuadra "
            f"(otra version): {'; '.join(rejected[:4])}"
        )
    if not imported:
        return False, (
            f"No encontre ningun single de '{artist_name}' que encaje en un hueco.{nota}"
        )
    notify_telegram(f"\U0001f9e9 {artist_name}: {len(imported)} single(s) colocados en su album")
    detail = "; ".join(imported[:5]) + (f" y {len(imported) - 5} mas" if len(imported) > 5 else "")
    return True, f"{len(imported)} single(s) colocados en su album: {detail}{nota}"


def verify_library(artist_name: str | None = None) -> tuple[bool, str]:
    """Compara la duracion real de cada fichero de la libreria con la que
    Lidarr espera para la pista a la que esta enlazado. Detecta ficheros
    mal identificados (audio de una cancion guardado como otra), que es el
    fallo mas dificil de ver: el reproductor muestra un titulo y suena otra
    cosa."""
    try:
        artists = lidarr_get("/artist")
    except requests.RequestException as exc:
        return False, f"Fallo hablando con Lidarr: {exc}"
    if artist_name:
        target = _normalize(artist_name)
        artists = [a for a in artists if _normalize(a["artistName"]) == target]
        if not artists:
            return False, f"'{artist_name}' no esta en Lidarr."

    checked = 0
    problems: list[str] = []
    for art in artists:
        try:
            albums = {a["id"]: a for a in lidarr_get("/album", artistId=art["id"])}
            tracks = lidarr_get("/track", artistId=art["id"])
            tfiles = {f["id"]: f for f in lidarr_get("/trackfile", artistId=art["id"])}
        except requests.RequestException:
            continue
        by_album: dict[int, list[dict]] = {}
        for t in tracks:
            fid = t.get("trackFileId")
            if fid and fid in tfiles:
                by_album.setdefault(t["albumId"], []).append(t)
        for aid, ts in by_album.items():
            durations = []
            for t in ts:
                lp = tfiles[t["trackFileId"]].get("path") or ""
                if "/media/music/" not in lp:
                    durations.append(None)
                    continue
                durations.append(_file_duration(LIBRARY_PATH / lp.split("/media/music/", 1)[-1]))
            expected = [(t.get("duration") or 0) / 1000 for t in ts]
            pairs = [(d, e) for d, e in zip(durations, expected) if d and e]
            checked += len(pairs)
            bad = [
                (t, d, e)
                for t, d, e in zip(ts, durations, expected)
                if d and e and abs(d - e) > DURATION_TOLERANCE_S
            ]
            if not bad:
                continue
            # Si cada fichero encaja por duracion con ALGUNA otra pista del
            # mismo album, el audio es correcto y solo estan en la ranura
            # equivocada: eso lo arregla "Recolocar pistas".
            pool = list(expected)
            reseats = 0
            for d in durations:
                if not d:
                    continue
                cands = [(abs(d - e), k) for k, e in enumerate(pool) if e and abs(d - e) <= DURATION_TOLERANCE_S]
                if cands:
                    reseats += 1
                    pool[min(cands)[1]] = None
            have = len([d for d in durations if d])
            kind = "recolocable" if have and reseats >= have * 0.8 else "edicion distinta"
            problems.append(
                f"{art['artistName']} / {albums.get(aid, {}).get('title', '?')}: "
                f"{len(bad)} de {len(pairs)} mal ({kind})"
            )

    if not problems:
        return True, f"Verificacion OK: {checked} pista(s) comprobadas, ninguna mal identificada."
    head = f"{len(problems)} album(es) con pistas mal identificadas de {checked} comprobadas. "
    return False, head + " | ".join(problems[:12]) + (" ..." if len(problems) > 12 else "")


def choose_best_release(artist_name: str, album_title: str) -> tuple[bool, str]:
    """Cambia la edicion (release) monitorizada del album a la que mejor
    encaja con los ficheros que hay en disco.

    MusicBrainz suele tener varias ediciones del mismo disco (CD simple,
    2xCD, digital con bonus...). Si Lidarr monitoriza una de 26 pistas y lo
    que trae YouTube Music son las 16 del disco original, el album se queda
    para siempre "incompleto" y las pistas se colocan corridas. Aqui se elige
    la edicion cuyo numero de pistas y duraciones cuadran con lo descargado.
    """
    artist_id = lidarr_artist_id(artist_name)
    if artist_id is None:
        return False, f"'{artist_name}' no esta en Lidarr."
    try:
        albums = lidarr_albums_for_artist(artist_id)
    except requests.RequestException as exc:
        return False, f"Fallo leyendo albumes: {exc}"
    target = _normalize(clean_title(album_title))
    album = next((a for a in albums if _normalize(a["title"]) == target), None) or match_album(
        album_title, albums
    )
    if album is None:
        return False, f"No encuentro el album '{album_title}' en Lidarr."

    releases = album.get("releases") or []
    if len(releases) < 2:
        return False, f"'{album['title']}' solo tiene una edicion en MusicBrainz, no hay nada que elegir."

    current_id = monitored_release_id(album)
    try:
        tfiles = {f["id"]: f for f in lidarr_get("/trackfile", artistId=artist_id)}
        current_tracks = lidarr_get("/track", albumReleaseId=current_id) if current_id else []
    except requests.RequestException as exc:
        return False, f"Fallo leyendo pistas: {exc}"

    durations = []
    folder = ""
    for t in current_tracks:
        fid = t.get("trackFileId")
        if fid and fid in tfiles:
            path = tfiles[fid].get("path") or ""
            if path and not folder:
                folder = path.rsplit("/", 1)[0]
            d = _file_duration(path)
            if d:
                durations.append(d)
    if not durations:
        return False, (
            f"'{album['title']}' no tiene ficheros con duracion legible; "
            "sin eso no puedo saber que edicion es la buena."
        )

    scored = []
    for rel in releases:
        try:
            ts = lidarr_get("/track", albumReleaseId=rel["id"])
        except requests.RequestException:
            continue
        pool = [(t.get("duration") or 0) / 1000 for t in ts]
        hits = 0
        for d in durations:
            cands = [(abs(d - e), k) for k, e in enumerate(pool) if e and abs(d - e) <= DURATION_TOLERANCE_S]
            if cands:
                hits += 1
                pool[min(cands)[1]] = None
        count = rel.get("trackCount") or len(ts)
        # Primero: cuantos ficheros encajan. Luego: que la edicion no tenga
        # pistas de sobra (una edicion con bonus deja el album incompleto
        # para siempre). Por ultimo, preferimos Digital Media, que es lo que
        # sirve YouTube Music.
        scored.append(
            (
                hits,
                -abs(count - len(durations)),
                1 if (rel.get("format") or "").lower().startswith("digital") else 0,
                rel,
            )
        )
    if not scored:
        return False, f"No pude leer las ediciones de '{album['title']}'."
    scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    best = scored[0][3]

    if best["id"] == current_id:
        return True, (
            f"'{album['title']}' ya esta en la mejor edicion disponible "
            f"({best.get('trackCount')} pistas, {best.get('format')})."
        )

    for rel in album["releases"]:
        rel["monitored"] = rel["id"] == best["id"]
    try:
        lidarr_put(f"/album/{album['id']}", album)
    except Exception as exc:  # noqa: BLE001
        return False, f"Lidarr rechazo el cambio de edicion: {exc}"

    old = next((r for r in releases if r["id"] == current_id), {})
    head = (
        f"'{album['title']}': edicion cambiada de {old.get('trackCount', '?')} a "
        f"{best.get('trackCount')} pistas ({best.get('format')}), "
        f"{scored[0][0]}/{len(durations)} ficheros casan por duracion."
    )
    # Al cambiar de edicion Lidarr suelta los ficheros: hay que volver a
    # enlazarlos con las pistas de la edicion nueva.
    if not folder:
        return True, head + " No se donde estan los ficheros para re-enlazarlos."
    try:
        album = next(
            (a for a in lidarr_albums_for_artist(artist_id) if a["id"] == album["id"]), album
        )
    except requests.RequestException:
        pass
    n, skipped = relink_library_folder(artist_name, album, folder, artist_id)
    msg = head + f" Re-enlazados {n} fichero(s)."
    if skipped:
        msg += f" Sin enlazar: {'; '.join(skipped[:3])}"
    if n:
        ok2, slots = fix_album_slots(artist_name, album["title"])
        msg += f" {slots}"
    notify_telegram(f"\U0001f4bf Edicion corregida: {artist_name} - {album['title']} ({n} pista(s))")
    return bool(n), msg


# La cuarentena NO puede vivir dentro de la libreria: Lidarr indexa esa
# carpeta y volveria a enlazar los ficheros apartados, y Navidrome/Jellyfin
# los mostrarian como un album fantasma. Va al lado del staging.
QUARANTINE_PATH = STAGING_PATH / "_sueltos"


LRCLIB_URL = "https://lrclib.net/api/get"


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


def sync_lyrics(artist_name: str | None = None, fetch_missing: bool = True) -> tuple[bool, str]:
    """Deja las letras dentro de los ficheros, para que se vean en Navidrome
    y en Amperfy.

    1) Embebe los .lrc que ya hay al lado del audio.
    2) Recupera los .lrc que quedaron huerfanos al renombrar, emparejandolos
       por duracion con el audio de la misma carpeta.
    3) Descarga de LRCLIB las que falten, usando artista/titulo/duracion de
       Lidarr para no traer la letra de otra version.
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


def find_loose_files() -> dict[str, dict]:
    """Ficheros de audio tirados sueltos en la raiz de la carpeta de un
    artista, fuera de cualquier album.

    Son restos de importaciones fallidas. Navidrome y Jellyfin los muestran
    como un album fantasma y, cuando el mismo audio existe tambien dentro de
    su carpeta de album, cada cancion sale duplicada.

    Devuelve, por artista, cuales son duplicado exacto de algo ya bien
    colocado (se pueden apartar) y cuales no existen en ningun album (esos
    hay que importarlos, no tirarlos).
    """
    out: dict[str, dict] = {}
    if not LIBRARY_PATH.is_dir():
        return out
    for artist_dir in sorted(LIBRARY_PATH.iterdir()):
        if not artist_dir.is_dir() or artist_dir.name.startswith("_"):
            continue
        loose = [f for f in sorted(artist_dir.iterdir()) if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS]
        if not loose:
            continue
        inside: dict[int, str] = {}
        for sub in artist_dir.iterdir():
            if not sub.is_dir():
                continue
            for f in sub.iterdir():
                if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
                    d = _file_duration(f)
                    if d:
                        inside.setdefault(round(d), f"{sub.name}/{f.name}")
        dups, uniques = [], []
        for f in loose:
            d = _file_duration(f)
            twin = None
            if d:
                for k in (round(d) - 1, round(d), round(d) + 1):
                    if k in inside:
                        twin = inside[k]
                        break
            (dups if twin else uniques).append((f, twin))
        out[artist_dir.name] = {"duplicates": dups, "uniques": uniques}
    return out


def tidy_loose_files(apply: bool = False) -> tuple[bool, str]:
    """Aparta los sueltos que son duplicado exacto de una pista ya colocada.

    No borra: los mueve a '<libreria>/_sueltos/<artista>/', asi que siempre
    se pueden recuperar. Los que no tienen equivalente se dejan donde estan
    y se listan, porque esos son musica que solo existe suelta.
    """
    report = find_loose_files()
    if not report:
        return True, "No hay ficheros sueltos en la raiz de ningun artista."

    total_dup = sum(len(v["duplicates"]) for v in report.values())
    total_uni = sum(len(v["uniques"]) for v in report.values())
    if not apply:
        detail = "; ".join(
            f"{a}: {len(v['duplicates'])} dup / {len(v['uniques'])} unicos"
            for a, v in report.items()
        )
        return True, (
            f"{total_dup} suelto(s) son duplicado de una pista ya colocada y se pueden apartar; "
            f"{total_uni} no existen en ningun album (esos hay que importarlos). {detail}"
        )

    moved, errors = 0, []
    touched_artists: set[str] = set()
    for artist, data in report.items():
        if not data["duplicates"]:
            continue
        dest_dir = QUARANTINE_PATH / artist
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            errors.append(f"{artist}: {exc}")
            continue
        for path, _twin in data["duplicates"]:
            dest = dest_dir / path.name
            n = 1
            while dest.exists():
                dest = dest_dir / f"{path.stem} ({n}){path.suffix}"
                n += 1
            try:
                path.rename(dest)
                moved += 1
                touched_artists.add(artist)
            except OSError as exc:
                errors.append(f"{path.name}: {exc}")

    for artist in touched_artists:
        aid = lidarr_artist_id(artist)
        if aid is not None:
            try:
                lidarr_post("/command", {"name": "RescanFolders", "artistIds": [aid]})
            except Exception:  # noqa: BLE001
                pass

    msg = (
        f"Apartados {moved} duplicado(s) sueltos a '{QUARANTINE_PATH}/' "
        f"(no se ha borrado nada). Quedan {total_uni} suelto(s) sin equivalente en ningun album; "
        "esos hay que importarlos."
    )
    if errors:
        msg += f" Errores: {'; '.join(errors[:3])}"
    if moved:
        notify_telegram(f"\U0001f9f9 Limpieza: {moved} duplicado(s) sueltos apartados")
    return (not errors), msg


def relink_library_folder(
    artist_name: str, album: dict, folder: str, artist_id: int
) -> tuple[int, list[str]]:
    """Enlaza los ficheros de una carpeta de la libreria con las pistas del
    album, emparejando por titulo y duracion. Se usa despues de cambiar de
    edicion, cuando Lidarr se queda con el album sin ningun fichero."""
    release_id = monitored_release_id(album)
    if release_id is None:
        return 0, ["el album no tiene edicion monitorizada"]
    try:
        tracks = lidarr_get("/track", albumReleaseId=release_id)
        candidates = lidarr_get("/manualimport", folder=folder, filterExistingFiles="false")
    except requests.RequestException as exc:
        return 0, [f"Lidarr: {exc}"]
    if not candidates:
        return 0, [f"Lidarr no ve ficheros en '{folder}'"]

    track_by_abs = _tracks_by_absolute_position(tracks)
    track_by_num = {int(t["trackNumber"]): t for t in tracks if str(t.get("trackNumber", "")).isdigit()}
    files, skipped, taken = [], [], set()
    for c in candidates:
        fname = c["path"].rsplit("/", 1)[-1]
        track, why = match_file_to_track(
            fname, Path(c["path"]), artist_name, track_by_num, track_by_abs, taken, tracks
        )
        if track is None:
            skipped.append(f"{fname} ({why})")
            continue
        taken.add(track["id"])
        files.append(
            {
                "id": c["id"],
                "path": c["path"],
                "artistId": artist_id,
                "albumId": album["id"],
                "albumReleaseId": release_id,
                "trackIds": [track["id"]],
                "quality": c["quality"],
                "disableReleaseSwitching": False,
            }
        )
    if not files:
        return 0, skipped or ["ningun fichero encajo con las pistas"]
    status, resp = lidarr_post("/command", {"name": "ManualImport", "files": files, "importMode": "move"})
    if status not in (200, 201):
        return 0, [f"Lidarr rechazo la importacion ({status})"]
    cmd_id = (resp or {}).get("id")
    if cmd_id:
        for _ in range(15):
            time.sleep(2)
            try:
                if lidarr_get(f"/command/{cmd_id}").get("status") == "completed":
                    break
            except requests.RequestException:
                break
    return len(files), skipped


def fix_album_slots(artist_name: str, album_title: str) -> tuple[bool, str]:
    """Recoloca por duracion los ficheros que YA estan en la libreria.

    Para cuando el audio es bueno pero esta guardado bajo el titulo de otra
    cancion (pasa cuando la version de YouTube Music tiene menos pistas que
    la edicion de MusicBrainz: todo queda corrido una posicion).

    No borra ni descarga nada: renombra dentro de la misma carpeta, reescribe
    las etiquetas con los datos correctos de Lidarr y le pide a Lidarr que
    reescanee. Lidarr vuelve a enlazar por las etiquetas MusicBrainz.
    """
    artist_id = lidarr_artist_id(artist_name)
    if artist_id is None:
        return False, f"'{artist_name}' no esta en Lidarr."
    try:
        albums = lidarr_albums_for_artist(artist_id)
    except requests.RequestException as exc:
        return False, f"Fallo leyendo albumes: {exc}"
    target = _normalize(clean_title(album_title))
    album = next((a for a in albums if _normalize(a["title"]) == target), None) or match_album(
        album_title, albums
    )
    if album is None:
        return False, f"No encuentro el album '{album_title}' en Lidarr."

    release_id = monitored_release_id(album)
    if release_id is None:
        return False, f"'{album['title']}' no tiene edicion monitorizada."
    try:
        tracks = lidarr_get("/track", albumReleaseId=release_id)
        tfiles = {f["id"]: f for f in lidarr_get("/trackfile", artistId=artist_id)}
        release = next(
            (r for r in album.get("releases", []) if r.get("id") == release_id), {}
        )
        art = lidarr_get(f"/artist/{artist_id}")
    except requests.RequestException as exc:
        return False, f"Fallo leyendo pistas: {exc}"

    linked: list[tuple[dict, Path]] = []
    for t in tracks:
        fid = t.get("trackFileId")
        if not fid or fid not in tfiles:
            continue
        lp = tfiles[fid].get("path") or ""
        if lp:
            linked.append((t, local_path(lp)))
    if not linked:
        return False, f"'{album['title']}' no tiene ficheros enlazados que recolocar."

    # Duracion real de cada fichero y duracion esperada de cada pista.
    durations = {str(p): _file_duration(p) for _t, p in linked}
    expected = {t["id"]: (t.get("duration") or 0) / 1000 for t in tracks}

    # Emparejamiento avaro por duracion: el par mas ajustado primero.
    pairs = []
    for _t, p in linked:
        d = durations.get(str(p))
        if not d:
            continue
        for t in tracks:
            e = expected.get(t["id"]) or 0
            if e and abs(d - e) <= DURATION_TOLERANCE_S:
                pairs.append((abs(d - e), str(p), t["id"]))
    pairs.sort()
    used_files: set[str] = set()
    used_tracks: set[int] = set()
    mapping: dict[str, int] = {}
    for _diff, sp, tid in pairs:
        if sp in used_files or tid in used_tracks:
            continue
        used_files.add(sp)
        used_tracks.add(tid)
        mapping[sp] = tid

    unmatched = [p.name for _t, p in linked if str(p) not in mapping]
    if not mapping:
        return False, (
            f"Ningun fichero de '{album['title']}' casa por duracion con sus pistas. "
            "Probablemente sea otra edicion distinta, no una recolocacion."
        )

    by_id = {t["id"]: t for t in tracks}
    year = (album.get("releaseDate") or "")[:10]
    moved, retagged, errors = 0, 0, []
    staged: list[tuple[Path, Path, dict]] = []

    # Fase 1: a nombres temporales, para no chocar entre ellos al rotar.
    for _t, p in linked:
        sp = str(p)
        if sp not in mapping:
            continue
        track = by_id[mapping[sp]]
        num = track.get("trackNumber")
        safe = re.sub(r'[/\\:*?"<>|]', "-", str(track.get("title") or "")).strip()
        try:
            n = f"{int(num):02d}"
        except (TypeError, ValueError):
            n = str(num)
        final = p.with_name(f"{n} - {safe}{p.suffix}")
        if final == p and durations.get(sp) and abs(
            durations[sp] - (expected.get(track["id"]) or 0)
        ) <= DURATION_TOLERANCE_S and _normalize(p.stem.split(" - ", 1)[-1]) == _normalize(safe):
            continue  # ya esta donde toca
        tmp = p.with_name(f".recolocar-{p.name}")
        try:
            p.rename(tmp)
        except OSError as exc:
            errors.append(f"{p.name}: {exc}")
            continue
        staged.append((tmp, final, track))

    # Fase 2: nombre definitivo + etiquetas canonicas.
    for tmp, final, track in staged:
        try:
            tmp.rename(final)
            moved += 1
        except OSError as exc:
            errors.append(f"{final.name}: {exc}")
            try:
                tmp.rename(tmp.with_name(tmp.name[len(".recolocar-"):]))
            except OSError:
                pass
            continue
        ids = {
            "musicbrainz_artistid": art.get("foreignArtistId"),
            "musicbrainz_albumartistid": art.get("foreignArtistId"),
            "musicbrainz_releasegroupid": album.get("foreignAlbumId"),
            "musicbrainz_albumid": release.get("foreignReleaseId"),
            "musicbrainz_trackid": track.get("foreignRecordingId"),
            "musicbrainz_releasetrackid": track.get("foreignTrackId"),
        }
        try:
            if retag_audio_file(
                final,
                artist_name,
                album["title"],
                str(track.get("title") or ""),
                int(track.get("trackNumber") or 0),
                track.get("mediumNumber"),
                year,
                ids,
            ):
                retagged += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"etiquetas {final.name}: {exc}")

    if moved:
        try:
            lidarr_post("/command", {"name": "RescanFolders", "artistIds": [artist_id]})
        except Exception:  # noqa: BLE001
            pass

    msg = f"'{album['title']}': {moved} fichero(s) recolocados, {retagged} reetiquetados"
    if unmatched:
        msg += f"; {len(unmatched)} sin pareja por duracion ({', '.join(unmatched[:3])})"
    if errors:
        msg += f"; errores: {'; '.join(errors[:3])}"
    if moved:
        notify_telegram(
            f"\U0001f3af Pistas recolocadas: {artist_name} - {album['title']} ({moved})"
        )
    return (not errors), msg


def auto_link_artist(artist_name: str) -> tuple[bool, str]:
    """Aplica de golpe todas las sugerencias de emparejamiento fiables del
    artista, para no tener que ir carpeta por carpeta pegando MBIDs."""
    artist_id = lidarr_artist_id(artist_name)
    if artist_id is None:
        return False, f"'{artist_name}' no esta anadido en Lidarr todavia."
    albums = lidarr_albums_for_artist(artist_id)
    if not albums:
        return False, f"'{artist_name}' no tiene albumes en Lidarr."

    staging = scan_staging().get(artist_name)
    if not staging:
        return False, f"No hay nada descargado de '{artist_name}'."

    overrides = load_overrides()
    taken = set()
    pending = []
    for folder, n_files, _size, _mtime in staging["releases"]:
        if n_files == 0:
            continue
        existing = resolve_album(artist_name, folder, albums)
        if existing:
            taken.add(existing.get("foreignAlbumId"))
        else:
            pending.append((folder, n_files))

    linked = []
    for folder, n_files in sorted(pending, key=lambda x: -x[1]):
        cand, score = suggest_album(folder, albums, taken, n_files)
        if cand is None:
            continue
        overrides[f"{artist_name}/{folder}"] = {"mbid": cand["foreignAlbumId"], "medium": 1}
        taken.add(cand.get("foreignAlbumId"))
        linked.append(f"{folder} -> {cand['title']} ({score:.0%})")

    if not linked:
        return False, f"No encontre ninguna sugerencia fiable para '{artist_name}'."
    save_overrides(overrides)
    detail = "; ".join(linked[:6]) + (f" y {len(linked) - 6} mas" if len(linked) > 6 else "")
    return True, f"{len(linked)} carpeta(s) vinculadas automaticamente: {detail}"


def direct_ytdlp_download(artist: str, folder: str, url: str) -> tuple[bool, str]:
    """Descarga directa con yt-dlp dentro del contenedor de ytdl-sub,
    sin pasar por su sistema de suscripciones/archive. Sirve quan ytdl-sub
    se atasca (solo trae 1 pista nueva por ciclo en playlists ya conocidas)."""
    try:
        import docker
    except ImportError:
        return False, "Falta el paquete 'docker' en el panel."
    dest = f"/music/{artist}/{folder}"
    try:
        client = docker.from_env()
        container = client.containers.get(YTDL_SUB_CONTAINER)
        mk = container.exec_run(cmd=["mkdir", "-p", dest], user=YTDL_SUB_RUN_USER)
        if mk.exit_code != 0:
            return False, f"No pude crear la carpeta destino: {mk.output.decode('utf-8', errors='replace')[:200]}"
        container.exec_run(
            cmd=[
                "yt-dlp",
                "-x",
                "--audio-format",
                "opus",
                "-o",
                f"{dest}/%(playlist_index)02d - %(title)s.%(ext)s",
                url,
            ],
            user=YTDL_SUB_RUN_USER,
            detach=True,
        )
        notify_telegram(f"\u2b07\ufe0f Descarga directa lanzada: {artist} - {folder}")
        return True, (
            f"Descarga directa lanzada para '{folder}' (bypass del archive de ytdl-sub). "
            "Puede tardar varios minutos; revisa la carpeta despues."
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"No se pudo lanzar la descarga directa: {exc}"


def repair_lidarr_link(artist_name: str, folder_name: str) -> tuple[bool, str]:
    """Para cuando el archivo YA esta en la libreria de Lidarr pero este
    perdio el vinculo (trackFileCount en 0 pese a que el fichero sigue en
    disco). Reconstruye el ManualImport apuntando directamente a la carpeta
    de la libreria, con el campo 'id' del candidato (sin el, Lidarr a veces
    dice 'completado' sin enlazar nada)."""
    artist_id = lidarr_artist_id(artist_name)
    if artist_id is None:
        return False, f"'{artist_name}' no esta anadido en Lidarr todavia."

    albums = lidarr_albums_for_artist(artist_id)
    album = resolve_album(artist_name, folder_name, albums)
    if album is None:
        return False, f"No encuentro en Lidarr un album que coincida con '{folder_name}'."

    release_id = monitored_release_id(album)
    if release_id is None:
        return False, f"El album '{album['title']}' no tiene ninguna edicion (release) en Lidarr."

    try:
        tracks = lidarr_get("/track", albumReleaseId=release_id)
    except requests.RequestException as exc:
        return False, f"Fallo leyendo pistas de Lidarr: {exc}"

    _mbid, medium = get_override(artist_name, folder_name)
    track_by_abs = _tracks_by_absolute_position(tracks)
    # El numero que lleva el nombre del fichero se interpreta dentro del disco
    # indicado, pero el emparejamiento por titulo y duracion mira el album
    # entero: una carpeta de YouTube Music suele traer pistas de los dos CDs
    # mezcladas, y limitarlo a un disco dejaba fuera la mitad.
    all_tracks = tracks
    tracks = [t for t in tracks if t.get("mediumNumber", 1) == medium]
    track_by_num = {int(t["trackNumber"]): t for t in tracks if str(t.get("trackNumber", "")).isdigit()}

    try:
        artist_path = lidarr_get(f"/artist/{artist_id}").get("path", "").rstrip("/")
    except requests.RequestException as exc:
        return False, f"Fallo leyendo el artista en Lidarr: {exc}"

    folder_path = f"{artist_path}/{folder_name}"
    try:
        candidates = lidarr_get("/manualimport", folder=folder_path, filterExistingFiles="false")
    except requests.RequestException as exc:
        return False, f"Fallo leyendo la carpeta en Lidarr: {exc}"

    if not candidates:
        return False, f"Lidarr no encuentra archivos en '{folder_path}'."

    files = []
    skipped = []
    taken_ids: set = set()
    for c in candidates:
        fname = c["path"].rsplit("/", 1)[-1]
        track, why = match_file_to_track(
            fname, Path(c["path"]), artist_name, track_by_num, track_by_abs, taken_ids, all_tracks
        )
        if track is None:
            skipped.append(f"{fname} ({why})")
            continue
        taken_ids.add(track["id"])
        files.append(
            {
                "id": c["id"],
                "path": c["path"],
                "artistId": artist_id,
                "albumId": album["id"],
                "albumReleaseId": release_id,
                "trackIds": [track["id"]],
                "quality": c["quality"],
                "disableReleaseSwitching": False,
            }
        )

    if not files:
        return False, f"No pude emparejar ningun archivo de '{folder_path}' con pistas de '{album['title']}'."

    if not album.get("monitored"):
        try:
            album["monitored"] = True
            lidarr_put(f"/album/{album['id']}", album)
        except Exception:  # noqa: BLE001
            pass

    status, resp = lidarr_post("/command", {"name": "ManualImport", "files": files, "importMode": "move"})
    if status not in (200, 201):
        return False, f"Lidarr rechazo la reparacion ({status}): {str(resp)[:200]}"

    cmd_id = (resp or {}).get("id")
    result_msg = f"Reparacion lanzada para {len(files)} pista(s) de '{album['title']}'"
    if skipped:
        result_msg += f" ({len(skipped)} sin numero de pista reconocible, omitidos)"
    if cmd_id:
        for _ in range(10):
            time.sleep(2)
            try:
                cmd = lidarr_get(f"/command/{cmd_id}")
            except requests.RequestException:
                break
            if cmd.get("status") == "completed":
                result_msg = f"{cmd.get('message', result_msg)} ({album['title']})"
                break
    notify_telegram(f"\U0001f527 Vinculo reparado: {artist_name} - {album['title']} ({len(files)} pista(s))")
    return True, result_msg


def force_redownload_folder(artist: str, folder: str) -> tuple[bool, str]:
    """Limpia del 'download archive' de ytdl-sub cualquier rastro de esta
    carpeta (para que no la de por ya-descargada aunque este vacia o
    incompleta) y borra lo que quede en disco, para forzar una descarga
    desde cero en el siguiente ciclo."""
    archive_path = STAGING_PATH / f".ytdl-sub-{artist}-download-archive.json"
    removed = 0
    if archive_path.is_file():
        try:
            import json as _json

            data = _json.loads(archive_path.read_text(encoding="utf-8"))
            needle = f"{artist}/{folder}/"
            keep = {}
            for video_id, entry in data.items():
                if any(needle in fn for fn in entry.get("file_names", [])):
                    removed += 1
                else:
                    keep[video_id] = entry
            if removed:
                archive_path.with_suffix(".json.bak").write_text(
                    _json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                archive_path.write_text(_json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            return False, f"No pude leer el archive de ytdl-sub: {exc}"

    folder_path = STAGING_PATH / artist / folder
    deleted_files = 0
    if folder_path.is_dir():
        for f in folder_path.iterdir():
            if f.is_file() and f.suffix.lower() != ".jpg":
                f.unlink(missing_ok=True)
                deleted_files += 1

    ok, run_msg = force_run_ytdl_sub()
    msg = f"{removed} entrada(s) del archive y {deleted_files} archivo(s) locales limpiados. {run_msg}"
    return ok, msg


def notify_telegram(text: str) -> None:
    """Aviso best-effort: si falla no debe romper la accion que lo dispara."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            data={"chat_id": TELEGRAM_CHAT_ID, "text": text[:3500]},
            timeout=10,
        )
    except Exception:  # noqa: BLE001
        pass


def force_run_ytdl_sub() -> tuple[bool, str]:
    try:
        import docker
    except ImportError:
        return False, "Falta el paquete 'docker' en el panel (rebuild de la imagen pendiente)."
    try:
        client = docker.from_env()
        container = client.containers.get(YTDL_SUB_CONTAINER)
        container.exec_run(
            cmd=["sh", "-c", "cd /config && ytdl-sub sub >> /config/.cron.log 2>&1"],
            user=YTDL_SUB_RUN_USER,
            detach=True,
        )
        return True, "Descarga lanzada en segundo plano. Tardara unos minutos en aparecer aqui."
    except Exception as exc:  # noqa: BLE001
        return False, f"No se pudo lanzar ytdl-sub: {exc}"


# --------------------------------------------------------------------------
# Lidarr
# --------------------------------------------------------------------------


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    return text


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


_FOLDER_NOISE = re.compile(
    r"^\s*(?:album|ep|single|lp)\s*[-:]\s*|\s*[-:]\s*(?:ep|single|lp)\s*$",
    re.IGNORECASE,
)
_PAREN_NOISE = re.compile(
    r"\s*[\(\[](?:remasterizado|remastered|deluxe|edicion especial|special edition|"
    r"bonus track[s]?|version extendida|explicit|album|lp|ep)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)


def clean_title(name: str) -> str:
    """Quita el ruido que mete ytdl-sub/YouTube en los nombres de carpeta:
    prefijo de anio '[2019] ', prefijos 'Album - '/'EP - ', sufijos '- EP',
    y parentesis de edicion. Sin esto, 'Album - BCN' nunca emparejaba con el
    'BCN' de Lidarr aunque fuese exactamente el mismo disco."""
    title = re.sub(r"^\[\d{4}\]\s*", "", name)
    title = _FOLDER_NOISE.sub("", title)
    title = _PAREN_NOISE.sub("", title)
    return title.strip()


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


# Por encima de este parecido damos el emparejamiento por bueno sin preguntar.
AUTO_MATCH_THRESHOLD = 0.93
# Entre este y el anterior lo ofrecemos como sugerencia de un clic.
SUGGEST_MATCH_THRESHOLD = 0.72


def match_album(folder_name: str, albums: list[dict]) -> dict | None:
    """Empareja carpeta -> album de Lidarr.

    Primero exacto (tras limpiar ruido y normalizar), y si no, por parecido
    muy alto. Nunca por subcadena: eso causaba falsos positivos graves, ej.
    'Nuclear' emparejando con 'Madrid Nuclear En Directo'.
    """
    target = _normalize(clean_title(folder_name))
    if not target:
        return None
    for album in albums:
        if _normalize(clean_title(album["title"])) == target:
            return album
    best, best_score = None, 0.0
    for album in albums:
        score = _similarity(target, _normalize(clean_title(album["title"])))
        if score > best_score:
            best, best_score = album, score
    return best if best_score >= AUTO_MATCH_THRESHOLD else None


def suggest_album(
    folder_name: str,
    albums: list[dict],
    taken: set[str] | None = None,
    n_files: int | None = None,
) -> tuple[dict | None, float]:
    """Mejor candidato aunque no llegue al umbral de automatico, para
    ofrecerlo como sugerencia de un clic en la interfaz."""
    target = _normalize(clean_title(folder_name))
    if not target:
        return None, 0.0
    taken = taken or set()
    best, best_score = None, 0.0
    for album in albums:
        if album.get("foreignAlbumId") in taken:
            continue
        # Si la carpeta trae bastantes mas ficheros de los que tiene el album
        # entero, no es ese disco por mucho que el nombre se parezca
        # (ej. 'La Maqueta' con 8 pistas NO es el single 'Niebla (Maqueta)').
        if n_files:
            total = (album.get("statistics") or {}).get("totalTrackCount", 0)
            if total and n_files > total + 2:
                continue
        other = _normalize(clean_title(album["title"]))
        score = _similarity(target, other)
        # Un titulo que es prefijo completo del otro en limite de palabra
        # ('Malicia' -> 'Malicia: La noche de las brujas') casi siempre es el
        # mismo disco. Solo lo usamos como SUGERENCIA, nunca automatico: un
        # emparejamiento por subcadena suelta fue lo que causo que 'Nuclear'
        # se mezclase con 'Madrid Nuclear' y corrompiese la libreria.
        if target and other:
            if other.startswith(target + " ") or target.startswith(other + " "):
                score = max(score, 0.80)
        if score > best_score:
            best, best_score = album, score
    if best is not None and best_score >= SUGGEST_MATCH_THRESHOLD:
        return best, best_score
    return None, 0.0


def resolve_album(artist_name: str, folder_name: str, albums: list[dict]) -> dict | None:
    """Como match_album, pero mirando antes un vinculo manual guardado
    (para cuando el nombre no coincide pero sabemos que es el mismo album,
    ej. 'Madrid Nuclear - En Directo' vs el 'Madrid nuclear' de Lidarr)."""
    mbid, _medium = get_override(artist_name, folder_name)
    if mbid:
        for album in albums:
            if album.get("foreignAlbumId") == mbid:
                return album
    return match_album(folder_name, albums)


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


_TRACK_NOISE_SUFFIXES = re.compile(
    r"\s*\((?:Audio|Audio Oficial|Lyric Video|Official Video|Official Music Video|"
    r"Video Oficial|Video Lyric|Visualizer|Official Audio)\)\s*$",
    re.IGNORECASE,
)


def _clean_track_title(filename: str, artist_name: str) -> tuple[int | None, str]:
    """'01 - Leiva - Godzilla ft. X (Audio).opus' -> (1, 'Godzilla ft. X')."""
    stem = Path(filename).stem
    m = re.match(r"^(\d{1,3})\s*-\s*(.+)$", stem)
    num, title = (int(m.group(1)), m.group(2)) if m else (None, stem)
    prefix = re.match(rf"^{re.escape(artist_name)}\s*-\s*", title, re.IGNORECASE)
    if prefix:
        title = title[prefix.end() :]
    title = _TRACK_NOISE_SUFFIXES.sub("", title).strip()
    return num, title


def _track_length(path: Path) -> str | None:
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(path)
        if audio is not None and audio.info and audio.info.length:
            total_seconds = int(audio.info.length)
            return f"{total_seconds // 60}:{total_seconds % 60:02d}"
    except Exception:  # noqa: BLE001
        pass
    return None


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


def monitored_release_id(album: dict) -> int | None:
    for release in album.get("releases", []):
        if release.get("monitored"):
            return release["id"]
    releases = album.get("releases", [])
    return releases[0]["id"] if releases else None


def match_file_to_track(
    fname: str,
    path: Path,
    artist_name: str,
    track_by_num: dict[int, dict],
    track_by_abs: dict[int, dict],
    taken: set,
    all_tracks: list[dict],
) -> tuple[dict | None, str]:
    """Decide a que pista de Lidarr corresponde un fichero.

    La posicion por si sola no basta: la edicion de YouTube Music y la de
    MusicBrainz no siempre llevan las mismas pistas. En 'Fireworks &
    Rollerblades' YouTube trae 15 pistas y MusicBrainz 16, asi que el fichero
    15 ('What Do You Want') caia en la ranura 15 ('Pretty Slowly') y se
    guardaba con el nombre equivocado. Aqui mandan el titulo y la duracion, y
    la posicion solo se usa cuando no contradicen."""
    variants = _title_variants(fname)
    duration = _file_duration(path)

    def dur_matches(track: dict) -> bool | None:
        expected = (track.get("duration") or 0) / 1000
        if not expected or duration is None:
            return None
        return abs(duration - expected) <= DURATION_TOLERANCE_S

    def title_score(track: dict) -> float:
        target = _normalize(track.get("title", ""))
        if not target:
            return 0.0
        return max((_similarity(v, target) for v in variants), default=0.0)

    # 1) Por titulo: es la senal mas fiable cuando el nombre viene completo.
    best, best_score = None, 0.0
    for t in all_tracks:
        if t["id"] in taken:
            continue
        score = title_score(t)
        if score > best_score:
            best, best_score = t, score
    if best is not None and best_score >= 0.85 and dur_matches(best) is not False:
        return best, "titulo"

    # 2) Por posicion, pero solo si el titulo o la duracion lo respaldan.
    m = re.match(r"^(\d{1,3})\s*-\s*", fname)
    num = int(m.group(1)) if m else None
    for candidate in (track_by_num.get(num) if num else None, track_by_abs.get(num) if num else None):
        if candidate is None or candidate["id"] in taken:
            continue
        by_dur = dur_matches(candidate)
        if by_dur is True:
            return candidate, "posicion+duracion"
        if by_dur is False:
            continue
        if title_score(candidate) >= 0.55 or not any(variants):
            return candidate, "posicion"

    if best is not None and best_score >= 0.70 and dur_matches(best) is not False:
        return best, f"titulo aproximado ({best_score:.0%})"
    return None, "sin coincidencia fiable"


def _tracks_by_absolute_position(tracks: list[dict]) -> dict[int, dict]:
    """Posicion 1..N a lo largo de TODOS los discos de la edicion.

    Cubre dos casos en los que el numero de pista del fichero no vale tal cual:
    los discos dobles (ytdl-sub numera 01..28 seguidos mientras Lidarr numera
    1..14 por cada CD) y las ediciones en vinilo, donde Lidarr numera por cara
    ('A1'..'A5', 'B1'..'B5') y no hay ningun numero que emparejar."""

    def key(item):
        idx, t = item
        num = t.get("absoluteTrackNumber")
        if not isinstance(num, int):
            raw = str(t.get("trackNumber", ""))
            num = int(raw) if raw.isdigit() else idx + 1
        return (t.get("mediumNumber", 1), num)

    ordered = [t for _, t in sorted(enumerate(tracks), key=key)]
    return {i + 1: t for i, t in enumerate(ordered)}


def import_album(artist_name: str, folder_name: str, wait: bool = True) -> tuple[bool, str]:
    artist_id = lidarr_artist_id(artist_name)
    if artist_id is None:
        return False, f"'{artist_name}' no esta anadido en Lidarr todavia."

    albums = lidarr_albums_for_artist(artist_id)
    album = resolve_album(artist_name, folder_name, albums)
    if album is None:
        return False, (
            f"No encuentro en Lidarr un album que coincida con '{folder_name}'. "
            "Puede que MusicBrainz no lo tenga catalogado para este artista: usa Importacion Manual en Lidarr."
        )

    release_id = monitored_release_id(album)
    if release_id is None:
        return False, f"El album '{album['title']}' no tiene ninguna edicion (release) en Lidarr."

    try:
        tracks = lidarr_get("/track", albumReleaseId=release_id)
    except requests.RequestException as exc:
        return False, f"Fallo leyendo pistas de Lidarr: {exc}"

    _mbid, medium = get_override(artist_name, folder_name)
    track_by_abs = _tracks_by_absolute_position(tracks)
    # El numero que lleva el nombre del fichero se interpreta dentro del disco
    # indicado, pero el emparejamiento por titulo y duracion mira el album
    # entero: una carpeta de YouTube Music suele traer pistas de los dos CDs
    # mezcladas, y limitarlo a un disco dejaba fuera la mitad.
    all_tracks = tracks
    tracks = [t for t in tracks if t.get("mediumNumber", 1) == medium]
    track_by_num = {int(t["trackNumber"]): t for t in tracks if str(t.get("trackNumber", "")).isdigit()}

    folder_path = f"{LIDARR_STAGING_PATH}/{artist_name}/{folder_name}"
    try:
        candidates = lidarr_get("/manualimport", folder=folder_path, filterExistingFiles="false")
    except requests.RequestException as exc:
        return False, f"Fallo leyendo la carpeta en Lidarr: {exc}"

    if not candidates:
        return False, (
            f"No hay archivos de audio en '{folder_name}' (puede que ya se hayan importado antes, "
            "o que ytdl-sub todavia no los haya descargado)."
        )

    canonical_artist = lidarr_get(f"/artist/{artist_id}").get("artistName", artist_name)

    files = []
    skipped = []
    local_folder = STAGING_PATH / artist_name / folder_name
    taken_ids: set = set()
    for c in candidates:
        fname = c["path"].rsplit("/", 1)[-1]
        track, why = match_file_to_track(
            fname, local_folder / fname, artist_name, track_by_num, track_by_abs, taken_ids, all_tracks
        )
        if track is None:
            skipped.append(f"{fname} ({why})")
            continue
        taken_ids.add(track["id"])
        num = int(track["trackNumber"]) if str(track.get("trackNumber", "")).isdigit() else 1
        try:
            retag_audio_file(local_folder / fname, canonical_artist, album["title"], track.get("title", ""), num)
        except Exception:  # noqa: BLE001
            pass  # el import sigue igual aunque el reetiquetado falle
        files.append(
            {
                "id": c["id"],
                "path": c["path"],
                "artistId": artist_id,
                "albumId": album["id"],
                "albumReleaseId": release_id,
                "trackIds": [track["id"]],
                "quality": c["quality"],
                "disableReleaseSwitching": False,
            }
        )

    if not files:
        return False, (
            f"No pude emparejar ningun archivo de '{folder_name}' con pistas de '{album['title']}' "
            "(revisa que los nombres empiecen por el numero de pista, ej. '01 - Titulo.opus')."
        )

    # Si el album esta sin monitorear, Lidarr acepta el ManualImport pero no
    # enlaza los archivos (falla en silencio, sin devolver error). Nos
    # aseguramos de que este monitoreado antes de importar.
    if not album.get("monitored"):
        try:
            album["monitored"] = True
            lidarr_put(f"/album/{album['id']}", album)
        except Exception:  # noqa: BLE001
            pass

    status, resp = lidarr_post("/command", {"name": "ManualImport", "files": files, "importMode": "move"})
    if status not in (200, 201):
        return False, f"Lidarr rechazo la importacion ({status}): {str(resp)[:200]}"

    cmd_id = (resp or {}).get("id")
    result_msg = f"Importacion lanzada para {len(files)} pista(s) de '{album['title']}'"
    if skipped:
        result_msg += f" ({len(skipped)} omitido(s): {'; '.join(skipped[:3])})"
    if cmd_id and wait:
        for _ in range(10):
            time.sleep(2)
            try:
                cmd = lidarr_get(f"/command/{cmd_id}")
            except requests.RequestException:
                break
            if cmd.get("status") == "completed":
                result_msg = f"{cmd.get('message', result_msg)} ({album['title']})"
                break
        # Verificacion final: comprobamos que de verdad se enlazaron archivos,
        # porque Lidarr a veces reporta 'completed' sin haber hecho nada.
        try:
            fresh = lidarr_get(f"/album/{album['id']}")
            stats = fresh.get("statistics", {})
            if stats.get("trackFileCount", 0) == 0:
                result_msg += (
                    " -- AVISO: Lidarr dijo que termino pero no hay pistas enlazadas. "
                    "Prueba con 'Reparar vinculo con Lidarr'."
                )
                notify_telegram(
                    f"\u26a0\ufe0f {canonical_artist} - {album['title']}: la importacion no enlazo ninguna pista."
                )
            else:
                notify_telegram(
                    f"\u2705 Importado: {canonical_artist} - {album['title']} "
                    f"({stats.get('trackFileCount', 0)}/{stats.get('totalTrackCount', 0)} pistas)"
                )
        except Exception:  # noqa: BLE001
            pass
    return True, result_msg


def import_bulk(artist_name: str, type_class: str | None) -> tuple[bool, str]:
    """Importa todos los lanzamientos pendientes/parciales de un artista, opcionalmente filtrando por tipo."""
    artist_id = lidarr_artist_id(artist_name)
    if artist_id is None:
        return False, f"'{artist_name}' no esta anadido en Lidarr todavia."

    albums = lidarr_albums_for_artist(artist_id)
    artist_dir = STAGING_PATH / artist_name
    if not artist_dir.is_dir():
        return False, f"No hay carpeta de descargas para '{artist_name}'."

    dismissed = load_dismissed()
    targets = []
    for album_dir in sorted(artist_dir.iterdir()):
        if not album_dir.is_dir():
            continue
        if f"{artist_name}/{album_dir.name}" in dismissed:
            continue
        n_files = len([f for f in album_dir.iterdir() if f.is_file()])
        match = match_album(album_dir.name, albums)
        r = classify_release(album_dir.name, n_files, match)
        if r["lidarr_status"] not in ("pending", "partial"):
            continue
        if type_class and r["type_class"] != type_class:
            continue
        targets.append(album_dir.name)

    if not targets:
        return True, f"Nada pendiente de importar para {artist_name}."

    ok_count = 0
    fail_msgs = []
    for folder in targets:
        ok, msg = import_album(artist_name, folder, wait=False)
        if ok:
            ok_count += 1
        else:
            fail_msgs.append(f"{folder}: {msg}")

    summary = f"Lanzada importacion de {ok_count}/{len(targets)} lanzamiento(s) de {artist_name}."
    if fail_msgs:
        shown = "; ".join(fail_msgs[:3])
        summary += f" Fallos: {shown}"
        if len(fail_msgs) > 3:
            summary += f" (+{len(fail_msgs) - 3} mas)"
    return ok_count > 0, summary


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


# --------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------

PAGE = """
<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="20">
<title>YouTube -&gt; Lidarr</title>
<style>
  body { font-family: system-ui, sans-serif; max-width: 1200px; margin: 2rem auto; padding: 0 1rem; background: #111; color: #eee; }
  * { box-sizing: border-box; }
  h1 { font-size: 1.4rem; }
  h2 { font-size: 1.1rem; margin-top: 2rem; border-bottom: 1px solid #444; padding-bottom: .3rem; }
  h4 { font-size: .95rem; margin: 1.2rem 0 .3rem; color: #ccc; }
  h4 small { font-weight: normal; color: #777; }
  details.lidarr-only { margin: .6rem 0; border: 1px solid #2a2a2a; border-radius: 6px; padding: .4rem .6rem; }
  details.lidarr-only summary { cursor: pointer; color: #aaa; font-size: .85rem; }
  details.lidarr-only table { margin-top: .5rem; }
  details.artist summary { cursor: pointer; list-style: none; }
  details.artist summary::-webkit-details-marker { display: none; }
  details.artist summary h3::before { content: "▸"; display: inline-block; margin-right: .4rem; color: #777; transition: transform .1s; font-size: 1rem; }
  details.artist[open] summary h3::before { transform: rotate(90deg); }
  details.group-toggle { margin: 1.2rem 0 .3rem; }
  details.group-toggle summary { cursor: pointer; list-style: none; }
  details.group-toggle summary::-webkit-details-marker { display: none; }
  details.group-toggle summary h4::before { content: "▸"; display: inline-block; margin-right: .4rem; color: #777; transition: transform .1s; font-size: .9rem; }
  details.group-toggle[open] summary h4::before { transform: rotate(90deg); }
  form.add { display: flex; gap: .5rem; flex-wrap: wrap; margin: 1rem 0 2rem; }
  form.add input { padding: .4rem; border-radius: 4px; border: 1px solid #444; background: #1c1c1c; color: #eee; }
  form.add input[name=name] { width: 160px; }
  form.add input[name=url] { flex: 1; min-width: 260px; }
  form.add input[name=category] { width: 140px; }
  button { padding: .4rem .9rem; border-radius: 4px; border: none; background: #2d6cdf; color: white; cursor: pointer; }
  button.small { padding: .2rem .6rem; font-size: .85rem; }
  .artist { border: 1px solid #333; border-radius: 6px; padding: .8rem 1rem; margin-bottom: 1rem; }
  .artist h3, h4 { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
  .artist h3 { margin: 0 0 .4rem; }
  .badge { font-size: .75rem; padding: .1rem .5rem; border-radius: 10px; margin-left: .5rem; white-space: nowrap; }
  .badge.ok { background: #1e5c2a; }
  .badge.warn { background: #5c4a1e; }
  .badge.type-album { background: #1e3f5c; color: #cfe6ff; }
  .badge.type-ep { background: #4a1e5c; color: #ecd6ff; }
  .badge.type-single { background: #3a3a3a; color: #ccc; }
  .badge.type-broadcast, .badge.type-other { background: #5c3a1e; color: #ffd9b3; }
  .badge.estimated { opacity: .65; font-style: italic; }
  .badge.status-imported { background: #1e5c2a; color: #cfe }
  .badge.status-pending { background: #5c4a1e; color: #ffe9b3; }
  .badge.status-none { background: #3a3a3a; color: #999; }
  table { width: 100%; border-collapse: collapse; font-size: .9rem; table-layout: fixed; }
  td, th { text-align: left; padding: .4rem; border-bottom: 1px solid #2a2a2a; overflow-wrap: break-word; vertical-align: top; }
  .table-scroll { overflow-x: auto; }
  table.releases { min-width: 1100px; }
  table.releases col.col-release { width: 210px; }
  table.releases col.col-status { width: 92px; }
  table.releases col.col-tracks { width: 52px; }
  table.releases col.col-size { width: 70px; }
  table.releases col.col-updated { width: 84px; }
  table.releases col.col-actions { width: auto; }
  table.releases td:last-child { white-space: nowrap; }
  table.subs col.col-cat { width: 18%; }
  table.subs col.col-artist { width: 18%; }
  table.subs col.col-url { width: 64%; }
  table.subs td { overflow-wrap: anywhere; }
  tr.dismissed { opacity: .45; }
  code { background: #1c1c1c; padding: .1rem .3rem; border-radius: 3px; overflow-wrap: anywhere; }
  .path-row { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
  .msg { padding: .6rem 1rem; border-radius: 6px; margin-bottom: 1rem; }
  .msg.ok { background: #1e5c2a; }
  .msg.err { background: #6b1e1e; }
  a { color: #7ba9ff; }
  small { color: #999; }
  .btn-row { display: flex; flex-wrap: nowrap; gap: .35rem; align-items: center; }
  .btn-row .grp { display: flex; gap: .25rem; align-items: center; flex: 0 0 auto; }
  .btn-row .grp.secondary button, .btn-row .grp.secondary a.ghost-link { opacity: .72; }
  .btn-row .grp.secondary:hover button, .btn-row .grp.secondary:hover a.ghost-link { opacity: 1; }
  .btn-row .sep { flex: 0 0 auto; width: 1px; align-self: stretch; background: #3a3a3a; margin: 0 .2rem; }
  .btn-row .sep.strong { width: 2px; background: #555; margin: 0 .5rem; }
  .btn-row form { display: flex; gap: .2rem; flex-wrap: nowrap; align-items: center; margin: 0; }
  .btn-row input[type=text] { flex: 0 0 auto; width: 120px; padding: .25rem .4rem; border-radius: 4px; border: 1px solid #444; background: #1c1c1c; color: #eee; font-size: .8rem; }
  .btn-row input[type=number] { width: 3.5rem; flex: 0 0 auto; padding: .25rem .3rem; border-radius: 4px; border: 1px solid #444; background: #1c1c1c; color: #eee; font-size: .8rem; }
  button.ghost, a.ghost-link { background: #333; }
  a.ghost-link { display: inline-block; padding: .2rem .6rem; border-radius: 4px; color: #eee; text-decoration: none; font-size: .85rem; white-space: nowrap; }
</style>
</head>
<body>
<h1>YouTube Music -&gt; Lidarr</h1>
<small>Se recarga solo cada 20s. El cron de ytdl-sub corre a diario, pero puedes forzarlo aqui.</small>

{% if message %}
<div class="msg {{ 'ok' if ok else 'err' }}">{{ message }}</div>
{% endif %}

{% if ytdl_running %}
<div class="msg ok" style="background:#243b24;border-color:#3a6b3a;">
  &#9203; ytdl-sub esta descargando ahora mismo...
  {% if ytdl_last_line %}<br><small style="opacity:.85;">{{ ytdl_last_line }}</small>{% endif %}
</div>
{% endif %}

<div style="display:flex;gap:.5rem;flex-wrap:wrap;">
<form method="post" action="{{ url_for('force_run') }}">
  <button type="submit">Forzar descarga de ytdl-sub ahora</button>
</form>
<form method="post" action="{{ url_for('sync_lyrics_route') }}" onsubmit="return confirm('Embebe las letras dentro de los ficheros y descarga de LRCLIB las que falten. Puede tardar varios minutos. Continuar?');">
  <button class="ghost" type="submit" title="Mete la letra dentro del fichero para que se vea en Navidrome y Amperfy, y descarga de LRCLIB las que falten">Sincronizar letras</button>
</form>
<form method="post" action="{{ url_for('tidy_loose') }}">
  <button class="ghost" type="submit" title="Lista los ficheros de audio tirados sueltos en la raiz de cada artista, que salen como album fantasma y duplican canciones">Revisar sueltos</button>
</form>
<form method="post" action="{{ url_for('tidy_loose') }}" onsubmit="return confirm('Aparta a la carpeta _sueltos los ficheros sueltos que son duplicado exacto de una pista ya colocada. No borra nada. Continuar?');">
  <input type="hidden" name="apply" value="1">
  <button class="ghost" type="submit" title="Mueve (no borra) los duplicados sueltos a <libreria>/_sueltos/">Apartar duplicados sueltos</button>
</form>
<form method="post" action="{{ url_for('verify_library_route') }}">
  <button class="ghost" type="submit" title="Compara la duracion real de cada fichero con la que Lidarr espera, para detectar audio guardado bajo el titulo de otra cancion">Verificar libreria</button>
</form>
<form method="post" action="{{ url_for('retag_library_route') }}" onsubmit="return confirm('Reescribe las etiquetas de toda la libreria con los datos de Lidarr. Arregla artistas duplicados y el Desconocido en Jellyfin/Navidrome. Continuar?');">
  <button class="ghost" type="submit" title="Normaliza ARTIST/ALBUM/TITLE de todos los ficheros ya importados usando los valores canonicos de Lidarr">Normalizar etiquetas de la libreria</button>
</form>
</div>

<div style="display:flex;flex-wrap:wrap;gap:.6rem;margin:1rem 0;">
  <div style="flex:1 1 150px;border:1px solid #2a2a2a;border-radius:6px;padding:.6rem .8rem;background:#161616;">
    <div style="font-size:1.5rem;font-weight:600;">{{ totals.tracks_have }}<span style="opacity:.5;font-size:1rem;">/{{ totals.tracks_total }}</span></div>
    <small style="opacity:.7;">pistas en Lidarr
      {%- if totals.tracks_total %} ({{ (100 * totals.tracks_have / totals.tracks_total)|round|int }}%){% endif %}</small>
  </div>
  <div style="flex:1 1 150px;border:1px solid #2a2a2a;border-radius:6px;padding:.6rem .8rem;background:#161616;">
    <div style="font-size:1.5rem;font-weight:600;color:{{ '#4a9eff' if totals.importable else '#666' }};">{{ totals.importable }}</div>
    <small style="opacity:.7;">listas para importar</small>
  </div>
  <div style="flex:1 1 150px;border:1px solid #2a2a2a;border-radius:6px;padding:.6rem .8rem;background:#161616;">
    <div style="font-size:1.5rem;font-weight:600;color:{{ '#d9a441' if totals.suggestions else '#666' }};">{{ totals.suggestions }}</div>
    <small style="opacity:.7;">con vinculo sugerido</small>
  </div>
  <div style="flex:1 1 150px;border:1px solid #2a2a2a;border-radius:6px;padding:.6rem .8rem;background:#161616;">
    <div style="font-size:1.5rem;font-weight:600;color:{{ '#c8553d' if totals.gaps else '#666' }};">{{ totals.gaps }}</div>
    <small style="opacity:.7;">albumes incompletos</small>
  </div>
</div>

<h2>Buscar en YouTube Music</h2>
<form class="add" method="get" action="{{ url_for('index') }}">
  <input name="q" placeholder="Artista o album, ej. Leiva Nuclear" value="{{ search_query }}" style="min-width:300px;">
  <button type="submit">Buscar</button>
</form>

{% if search_query %}
  {% if search_results %}
  <div style="display:flex;flex-wrap:wrap;gap:.75rem;margin:.75rem 0;">
    {% for item in search_results %}
    <div style="width:160px;border:1px solid #333;border-radius:6px;padding:.5rem;">
      {% if item.thumb %}<img src="{{ item.thumb }}" style="width:100%;border-radius:4px;">{% endif %}
      <div style="font-weight:600;font-size:.85rem;margin-top:.35rem;">{{ item.title }}</div>
      <div style="opacity:.75;font-size:.8rem;">{{ item.artist }} &middot; {{ item.year }} &middot; {{ item.type }}</div>
      <form method="post" action="{{ url_for('add') }}">
        <input type="hidden" name="name" value="{{ item.artist }}">
        <input type="hidden" name="url" value="{{ item.playlist_url }}">
        <input type="hidden" name="category" value="{{ default_category }}">
        <button class="small" type="submit" style="width:100%;margin-top:.35rem;">Anadir</button>
      </form>
    </div>
    {% endfor %}
  </div>
  {% else %}
  <p><small>Sin resultados para "{{ search_query }}".</small></p>
  {% endif %}
{% endif %}

<h2>Anadir canal nuevo</h2>
<form class="add" method="post" action="{{ url_for('add') }}">
  <input name="name" placeholder="Nombre del artista" required>
  <input name="url" placeholder="https://music.youtube.com/@canal/releases" required>
  <input name="category" placeholder="Categoria" value="{{ default_category }}">
  <button type="submit">Anadir a subscriptions.yaml</button>
</form>

<h2>Progreso</h2>
<p>
  {% if show_dismissed %}
    <a href="{{ url_for('index') }}">Ocultar descartados</a>
  {% else %}
    <a href="{{ url_for('index', show_dismissed=1) }}">Ver descartados ({{ dismissed_count }})</a>
  {% endif %}
  &middot;
  <button type="button" class="small ghost" onclick="document.querySelectorAll('details.artist').forEach(d => d.open = false)">Colapsar todo</button>
  <button type="button" class="small ghost" onclick="document.querySelectorAll('details.artist').forEach(d => d.open = true)">Expandir todo</button>
</p>
{% for artist in artists %}
<details class="artist" open>
  <summary>
    <h3>{{ artist.name }}
    <span onclick="event.stopPropagation()">
    {% if artist.name|norm in lidarr_names %}
      <span class="badge ok">En Lidarr</span>
    {% else %}
      <span class="badge warn">No esta en Lidarr</span>
      <form style="display:inline" method="post" action="{{ url_for('add_to_lidarr') }}">
        <input type="hidden" name="name" value="{{ artist.name }}">
        <button class="small" type="submit">Anadir a Lidarr</button>
      </form>
    {% endif %}
    {% if artist.importable_total > 0 %}
    <form style="display:inline" method="post" action="{{ url_for('import_now_bulk') }}">
      <input type="hidden" name="artist" value="{{ artist.name }}">
      <button class="small" type="submit">Importar todo ({{ artist.importable_total }})</button>
    </form>
    {% endif %}
    {% if artist.suggestions_total > 0 %}
    <form style="display:inline" method="post" action="{{ url_for('auto_link') }}">
      <input type="hidden" name="artist" value="{{ artist.name }}">
      <button class="small" type="submit" title="Aplica de golpe todos los vinculos sugeridos fiables de este artista">Vincular todo ({{ artist.suggestions_total }})</button>
    </form>
    {% endif %}
    {% if artist.gaps %}
    <form style="display:inline" method="post" action="{{ url_for('fill_gaps') }}">
      <input type="hidden" name="artist" value="{{ artist.name }}">
      <button class="small" type="submit" title="Busca singles sueltos descargados que sean pistas que faltan en un album, y los coloca en su sitio">Rellenar huecos con singles</button>
    </form>
    {% endif %}
    <span class="badge" style="background:#222;color:#999;">{{ artist.tracks_have }}/{{ artist.tracks_total }} pistas</span>
    </span>
    </h3>
  </summary>
  <div class="path-row">
    <small>Ruta para Importacion Manual en Lidarr:</small>
    <code>{{ lidarr_staging_path }}/{{ artist.name }}</code>
    {% if artist.name|norm in lidarr_names %}
      <a href="{{ lidarr_urls.get(artist.name, lidarr_web_url) }}" target="_blank">Abrir en Lidarr &rarr;</a>
    {% endif %}
  </div>
  {% if artist.lidarr_only %}
  <details class="lidarr-only">
    <summary>Albumes en Lidarr sin vincular a ninguna carpeta ({{ artist.lidarr_only|length }})</summary>
    <table>
      <colgroup><col style="width:24%"><col style="width:10%"><col style="width:7%"><col style="width:24%"><col style="width:35%"></colgroup>
      <tr><th>Titulo</th><th>Tipo</th><th>Año</th><th>MBID</th><th>Descargar de YouTube Music</th></tr>
      {% for a in artist.lidarr_only %}
      <tr>
        <td>{{ a.title }}</td>
        <td>{{ a.albumType }}{% if 'Live' in (a.secondaryTypes or []) %} (directo){% endif %}</td>
        <td>{{ a.releaseDate[:4] if a.releaseDate else '?' }}</td>
        <td><code>{{ a.foreignAlbumId }}</code> <a href="{{ lidarr_web_url }}/album/{{ a.foreignAlbumId }}" target="_blank">abrir</a></td>
        <td>
          <form method="post" action="{{ url_for('add') }}" style="display:flex;gap:.3rem;flex-wrap:wrap;">
            <input type="hidden" name="name" value="{{ artist.name }}">
            <input type="hidden" name="category" value="{{ default_category }}">
            <input type="url" name="url" placeholder="URL de music.youtube.com" required style="flex:1 1 140px;min-width:100px;padding:.2rem .4rem;border-radius:4px;border:1px solid #444;background:#1c1c1c;color:#eee;font-size:.8rem;">
            <button class="small ghost" type="submit">Añadir</button>
          </form>
        </td>
      </tr>
      {% endfor %}
    </table>
  </details>
  {% endif %}
  {% if artist.gaps %}
  <details class="lidarr-only">
    <summary>Albumes incompletos en Lidarr ({{ artist.gaps|length }}) &mdash; les faltan pistas</summary>
    <table class="releases">
      <tr><th>Album</th><th>Ano</th><th>Pistas</th><th>Buscar</th></tr>
      {% for g in artist.gaps %}
      <tr>
        <td>{{ g.title }}</td>
        <td>{{ g.year }}</td>
        <td>
          <span class="badge {{ 'status-pending' if g.have else 'status-none' }}">{{ g.have }}/{{ g.total }}</span>
        </td>
        <td>
          <div class="btn-row">
            <a class="ghost-link" href="{{ (artist.name, g.title)|yt_search_url }}" target="_blank">&#9654; YT Music</a>
            <a class="ghost-link" href="{{ url_for('index', q=artist.name ~ ' ' ~ g.title) }}">Buscar y anadir</a>
            <a class="ghost-link" href="{{ lidarr_web_url }}/album/{{ g.mbid }}" target="_blank">Lidarr</a>
          </div>
        </td>
      </tr>
      {% endfor %}
    </table>
  </details>
  {% endif %}
  {% for group in artist.groups %}
  <details class="group-toggle" data-key="{{ artist.name }}::{{ group.key }}">
  <summary><h4 style="display:inline-block;margin:0;">{{ group.title }} <small>({{ group.releases|length }})</small></h4>
    {% if group.importable > 0 %}
    <form style="display:inline" method="post" action="{{ url_for('import_now_bulk') }}" onclick="event.stopPropagation()">
      <input type="hidden" name="artist" value="{{ artist.name }}">
      <input type="hidden" name="type_class" value="{{ group.key }}">
      <button class="small" type="submit">Importar todo ({{ group.importable }})</button>
    </form>
    {% endif %}
  </summary>
  <div class="table-scroll">
  <table class="releases">
    <colgroup>
      <col class="col-release"><col class="col-status"><col class="col-tracks">
      <col class="col-size"><col class="col-updated"><col class="col-actions">
    </colgroup>
    <tr><th>Lanzamiento</th><th>En Lidarr</th><th>Pistas</th><th>Tamano</th><th>Actualizado</th><th>Acciones</th></tr>
    {% for item in group.releases %}
    {% set r = item.r %}
    <tr{% if r.dismissed %} class="dismissed"{% endif %}>
      <td>
        {{ item.album }}
        <a class="ghost-link" href="{{ (artist.name, item.album)|yt_search_url }}" target="_blank" title="Buscar en YouTube Music">&#9654; YT Music</a>
        {% if r.estimated %}<span class="badge type-{{ r.type_class }} estimated">{{ r.type_label }}</span>{% endif %}
        {% if r.lidarr_title %} <small>(Lidarr: {{ r.lidarr_title }})</small>{% endif %}
      </td>
      <td>
        {% if r.lidarr_status == 'imported' %}
          <span class="badge status-imported">Importado</span>
        {% elif r.lidarr_status == 'partial' %}
          <span class="badge status-pending">Parcial ({{ r.lidarr_percent|round|int }}%)</span>
        {% elif r.lidarr_status == 'pending' %}
          <span class="badge status-pending">Pendiente</span>
        {% else %}
          <span class="badge status-none">No encontrado</span>
        {% endif %}
      </td>
      <td>{{ item.n_files }}</td>
      <td>{{ '%.1f'|format(item.size / 1048576) }} MB</td>
      <td>{{ item.mtime|timeago }}</td>
      <td>
        <div class="btn-row">
        <span class="grp" title="1. Descargar">
          <form method="post" action="{{ url_for('direct_download') }}" onsubmit="return !!this.url.value;">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="folder" value="{{ item.album }}">
            <input type="text" name="url" placeholder="URL playlist" title="Descarga directa con yt-dlp, sin pasar por el archive de ytdl-sub">
            <button class="small ghost" type="submit" title="Descarga directa con yt-dlp (util si ytdl-sub se atasca)">&#8681; Descargar</button>
          </form>
        </span>
        <span class="sep"></span>
        <span class="grp" title="2. Vincular con el album de Lidarr">
          {% if r.suggestion %}
          <form method="post" action="{{ url_for('link_album') }}">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="folder" value="{{ item.album }}">
            <input type="hidden" name="mbid_or_url" value="{{ r.suggestion.mbid }}">
            <button class="small" type="submit" style="background:#8a6d1f;" title="Vincular a este album de Lidarr">&#8594; {{ r.suggestion.title }} ({{ r.suggestion.score }}%)</button>
          </form>
          {% endif %}
          {% if artist.name|norm in lidarr_names and r.lidarr_status == 'none' %}
          <form method="post" action="{{ url_for('link_album') }}">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="folder" value="{{ item.album }}">
            <input type="text" name="mbid_or_url" placeholder="MBID o URL">
            <input type="number" name="medium" min="1" value="1" title="Numero de disco/CD (solo si el album tiene varios)">
            <button class="small ghost" type="submit">&#128279; Vincular</button>
          </form>
          {% endif %}
        </span>
        <span class="sep"></span>
        <span class="grp" title="3. Importar a Lidarr">
          {% if artist.name|norm in lidarr_names and r.lidarr_status in ('pending', 'partial') %}
          <form method="post" action="{{ url_for('import_now') }}">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="folder" value="{{ item.album }}">
            <button class="small" type="submit" title="Emparejar pista a pista y mandar a Lidarr">&#10003; Importar</button>
          </form>
          {% endif %}
        </span>
        <span class="sep strong"></span>
        <span class="grp secondary" title="Otras acciones">
          {% if artist.name|norm in lidarr_names and r.lidarr_status in ('pending', 'partial') %}
          <form method="post" action="{{ url_for('repair_link') }}">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="folder" value="{{ item.album }}">
            <button class="small ghost" type="submit" title="Para cuando Lidarr dice que ya importo pero las pistas siguen sin archivo enlazado">Reparar vinculo</button>
          </form>
          {% endif %}
          {% if r.lidarr_title %}
          <form method="post" action="{{ url_for('fix_slots') }}">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="album" value="{{ r.lidarr_title }}">
            <button class="small ghost" type="submit" title="Re-empareja por duracion los ficheros ya importados, para cuando el audio esta bajo el titulo de otra cancion">Recolocar pistas</button>
          </form>
          <form method="post" action="{{ url_for('choose_release') }}">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="album" value="{{ r.lidarr_title }}">
            <button class="small ghost" type="submit" title="Cambia la edicion de MusicBrainz que monitoriza Lidarr a la que cuadra con lo descargado (evita albumes eternamente incompletos)">Elegir edicion</button>
          </form>
          {% endif %}
          <form method="post" action="{{ url_for('force_redownload') }}" onsubmit="return confirm('Esto borra los archivos locales de esta carpeta y limpia el cache de ytdl-sub para volver a descargarla desde cero. Continuar?');">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="folder" value="{{ item.album }}">
            <button class="small ghost" type="submit" title="Borra lo local y el cache de ytdl-sub, y relanza la descarga desde cero">Forzar re-descarga</button>
          </form>
          {% if r.mb_url %}
          <a class="ghost-link" href="{{ r.mb_url }}" target="_blank" title="Dar de alta el disco en MusicBrainz para que Lidarr pueda verlo">MusicBrainz</a>
          {% endif %}
          <form method="post" action="{{ url_for('dismiss') }}">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="folder" value="{{ item.album }}">
            <input type="hidden" name="show_dismissed" value="{{ '1' if show_dismissed else '0' }}">
            {% if r.dismissed %}
              <input type="hidden" name="action" value="restore">
              <button class="small ghost" type="submit">Restaurar</button>
            {% else %}
              <input type="hidden" name="action" value="dismiss">
              <button class="small ghost" type="submit">Descartar</button>
            {% endif %}
          </form>
          <form method="post" action="{{ url_for('delete_folder') }}" onsubmit="return confirm('BORRAR definitivamente la carpeta {{ item.album }} y sus {{ item.n_files }} archivo(s) de audio? Esto no se puede deshacer.');">
            <input type="hidden" name="artist" value="{{ artist.name }}">
            <input type="hidden" name="folder" value="{{ item.album }}">
            <button class="small ghost" type="submit" style="color:#c8553d;" title="Borra la carpeta de descargas (para basura que nunca sera un album)">Borrar</button>
          </form>
        </span>
        </div>
      </td>
    </tr>
    {% endfor %}
  </table>
  </div>
  </details>
  {% endfor %}
</details>
{% else %}
<p><small>Aun no hay nada descargado.</small></p>
{% endfor %}

<h2>Subscripciones actuales</h2>
<table class="subs">
  <colgroup><col class="col-cat"><col class="col-artist"><col class="col-url"></colgroup>
  <tr><th>Categoria</th><th>Artista</th><th>URL</th></tr>
  {% for category, name, url in subscriptions %}
  <tr><td>{{ category }}</td><td>{{ name }}</td><td><a href="{{ url }}" target="_blank">{{ url }}</a></td></tr>
  {% endfor %}
</table>

<script>
(function () {
  var STORAGE_KEY = 'ytdl-lidarr-group-state';
  var state = {};
  try { state = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}'); } catch (e) { state = {}; }
  document.querySelectorAll('details.group-toggle[data-key]').forEach(function (d) {
    var key = d.getAttribute('data-key');
    if (state[key] === true) d.open = true;
    d.addEventListener('toggle', function () {
      state[key] = d.open;
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (e) {}
    });
  });
})();
</script>

</body>
</html>
"""


@app.template_filter("norm")
def norm_filter(text: str) -> str:
    return _normalize(text)


@app.template_filter("yt_search_url")
def yt_search_url_filter(artist_and_album: tuple[str, str]) -> str:
    artist, album_dir = artist_and_album
    title = re.sub(r"^\[\d{4}\]\s*", "", album_dir)
    title = re.sub(r"^Album\s*-\s*", "", title, flags=re.IGNORECASE)
    query = f"{artist} {title}"
    return "https://music.youtube.com/search?q=" + urlencode({"q": query})[2:]


@app.template_filter("timeago")
def timeago(mtime: float) -> str:
    delta = time.time() - mtime
    if delta < 60:
        return "hace un momento"
    if delta < 3600:
        return f"hace {int(delta / 60)} min"
    if delta < 86400:
        return f"hace {int(delta / 3600)} h"
    return f"hace {int(delta / 86400)} dias"


@app.route("/")
def index():
    ytdl_running, ytdl_last_line = is_ytdl_sub_running()
    search_query = request.args.get("q", "").strip()
    search_results = search_ytmusic_albums(search_query) if search_query else []
    staging = scan_staging()
    lidarr_names = lidarr_artist_names()
    lidarr_urls = {a: lidarr_artist_url(a) for a in staging if _normalize(a) in lidarr_names}
    dismissed = load_dismissed()
    show_dismissed = request.args.get("show_dismissed") == "1"

    artists: list[dict] = []
    for artist, info in staging.items():
        artist_id = lidarr_artist_id(artist) if _normalize(artist) in lidarr_names else None
        albums = lidarr_albums_for_artist(artist_id) if artist_id else []
        yt_types = yt_music_release_types(artist)
        artist_mbid = lidarr_artist_mbid(artist) if artist_id else None

        # Primera pasada: resuelve el match "en bruto" de cada carpeta. Cuando
        # dos carpetas distintas (ej. un single suelto y el album completo)
        # coinciden con el MISMO album de Lidarr por tener el mismo titulo,
        # solo se queda con el match la que tiene mas archivos (la que de
        # verdad es ese album); a la otra se le retira el match para que se
        # reclasifique por tipo real de YouTube Music o por heuristica.
        raw_matches: dict[str, dict | None] = {}
        best_by_mbid: dict[str, tuple[str, int]] = {}
        for album_dir, n_files, size, mtime in info["releases"]:
            match = resolve_album(artist, album_dir, albums) if albums else None
            raw_matches[album_dir] = match
            if match:
                mbid = match.get("foreignAlbumId")
                current = best_by_mbid.get(mbid)
                if current is None or n_files > current[1]:
                    best_by_mbid[mbid] = (album_dir, n_files)

        groups: dict[str, list] = {}
        matched_mbids: set[str] = set()
        for album_dir, n_files, size, mtime in info["releases"]:
            key = f"{artist}/{album_dir}"
            is_dismissed = key in dismissed
            match = raw_matches.get(album_dir)
            demoted = bool(match) and best_by_mbid.get(match.get("foreignAlbumId"), (None,))[0] != album_dir
            if demoted:
                match = None
            if match:
                # Cuenta como vinculado aunque la carpeta este descartada de
                # la vista: descartar es solo "ocultar", no debe hacer que el
                # album reaparezca como "sin vincular" en Lidarr.
                matched_mbids.add(match.get("foreignAlbumId"))
            if is_dismissed and not show_dismissed:
                continue
            # Si se le retiro el match por ser un duplicado de titulo, tampoco
            # nos fiamos del tipo de YouTube Music (misma ambiguedad de
            # nombre); mejor la heuristica por numero de archivos.
            yt_type = None if (match or demoted) else match_yt_type(album_dir, yt_types)
            r = classify_release(album_dir, n_files, match, yt_type)
            r["dismissed"] = is_dismissed
            if r["lidarr_status"] == "none":
                release_type = {"album": "Album", "ep": "EP", "single": "Single"}.get(r["type_class"], "Album")
                r["mb_url"] = build_musicbrainz_seed_url(
                    artist, album_dir, STAGING_PATH / artist / album_dir, release_type, artist_mbid
                )
                # Sugerencia de vinculo de un clic cuando el nombre no cuadra
                # exacto pero se parece mucho (ej. 'Album - BCN' vs 'BCN').
                if albums and n_files > 0:
                    cand, score = suggest_album(album_dir, albums, matched_mbids, n_files)
                    if cand is not None:
                        r["suggestion"] = {
                            "title": cand["title"],
                            "mbid": cand["foreignAlbumId"],
                            "score": round(score * 100),
                        }
            groups.setdefault(r["type_class"], []).append(
                {"album": album_dir, "n_files": n_files, "size": size, "mtime": mtime, "r": r}
            )

        ordered_groups = [
            {
                "key": cls,
                "title": GROUP_TITLES.get(cls, cls.title()),
                "releases": groups[cls],
                "importable": sum(1 for it in groups[cls] if it["r"]["lidarr_status"] in ("pending", "partial")),
            }
            for cls in GROUP_ORDER + sorted(set(groups) - set(GROUP_ORDER))
            if cls in groups
        ]
        importable_total = sum(g["importable"] for g in ordered_groups)
        suggestions_total = sum(
            1 for g in ordered_groups for it in g["releases"] if it["r"].get("suggestion")
        )

        lidarr_only = sorted(
            (a for a in albums if a.get("foreignAlbumId") not in matched_mbids),
            key=lambda a: a.get("releaseDate") or "",
        )
        # Lo que de verdad duele: albumes de verdad (no singles sueltos de
        # MusicBrainz) que estan incompletos o vacios en Lidarr.
        gaps = []
        for al in albums:
            st = al.get("statistics") or {}
            have, total = st.get("trackFileCount", 0), st.get("totalTrackCount", 0)
            if total >= 4 and have < total:
                gaps.append(
                    {
                        "title": al["title"],
                        "have": have,
                        "total": total,
                        "mbid": al.get("foreignAlbumId"),
                        "year": (al.get("releaseDate") or "")[:4],
                    }
                )
        gaps.sort(key=lambda g: (g["total"] - g["have"]), reverse=True)

        artist_tracks_have = sum((a.get("statistics") or {}).get("trackFileCount", 0) for a in albums)
        artist_tracks_total = sum((a.get("statistics") or {}).get("totalTrackCount", 0) for a in albums)

        artists.append(
            {
                "name": artist,
                "groups": ordered_groups,
                "importable_total": importable_total,
                "suggestions_total": suggestions_total,
                "lidarr_only": lidarr_only,
                "gaps": gaps,
                "tracks_have": artist_tracks_have,
                "tracks_total": artist_tracks_total,
            }
        )

    return render_template_string(
        PAGE,
        artists=artists,
        subscriptions=list_artists(),
        lidarr_names=lidarr_names,
        lidarr_urls=lidarr_urls,
        lidarr_web_url=LIDARR_WEB_URL,
        lidarr_staging_path=LIDARR_STAGING_PATH,
        default_category=DEFAULT_CATEGORY,
        show_dismissed=show_dismissed,
        dismissed_count=len(dismissed),
        ytdl_running=ytdl_running,
        ytdl_last_line=ytdl_last_line,
        search_query=search_query,
        search_results=search_results,
        totals={
            "tracks_have": sum(a["tracks_have"] for a in artists),
            "tracks_total": sum(a["tracks_total"] for a in artists),
            "importable": sum(a["importable_total"] for a in artists),
            "suggestions": sum(a["suggestions_total"] for a in artists),
            "gaps": sum(len(a["gaps"]) for a in artists),
        },
        message=request.args.get("message"),
        ok=request.args.get("ok") == "1",
    )


@app.route("/dismiss", methods=["POST"])
def dismiss():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    action = request.form.get("action", "dismiss")
    if not artist or not folder:
        return redirect(url_for("index", message="Falta artista o carpeta.", ok=0))
    dismissed = load_dismissed()
    key = f"{artist}/{folder}"
    if action == "restore":
        dismissed.discard(key)
        msg = f"'{folder}' restaurado a la lista."
    else:
        dismissed.add(key)
        msg = f"'{folder}' descartado (sigue en disco, solo se oculta de la lista)."
    save_dismissed(dismissed)
    show = "1" if request.form.get("show_dismissed") == "1" else "0"
    return redirect(url_for("index", message=msg, ok=1, show_dismissed=show))


@app.route("/link_album", methods=["POST"])
def link_album():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    ref = request.form.get("mbid_or_url", "").strip()
    medium_raw = request.form.get("medium", "1").strip()
    medium = int(medium_raw) if medium_raw.isdigit() and int(medium_raw) > 0 else 1
    if not artist or not folder or not ref:
        return redirect(url_for("index", message="Falta artista, carpeta o el MBID/URL.", ok=0))

    mbid = extract_mbid(ref)
    if not mbid:
        return redirect(url_for("index", message=f"No encuentro un MBID valido en '{ref}'.", ok=0))

    artist_id = lidarr_artist_id(artist)
    if artist_id is None:
        return redirect(url_for("index", message=f"'{artist}' no esta anadido en Lidarr todavia.", ok=0))

    albums = lidarr_albums_for_artist(artist_id)
    album = next((a for a in albums if a.get("foreignAlbumId") == mbid), None)
    if album is None:
        return redirect(
            url_for(
                "index",
                message=f"Ese MBID no corresponde a ningun album de '{artist}' en Lidarr (revisa que sea el artista correcto).",
                ok=0,
            )
        )

    overrides = load_overrides()
    overrides[f"{artist}/{folder}"] = {"mbid": mbid, "medium": medium}
    save_overrides(overrides)
    disco_msg = f" (disco {medium})" if medium != 1 else ""
    return redirect(url_for("index", message=f"'{folder}' vinculado a '{album['title']}'{disco_msg}.", ok=1))


@app.route("/add", methods=["POST"])
def add():
    name = request.form.get("name", "").strip()
    url = request.form.get("url", "").strip()
    category = request.form.get("category", "").strip() or DEFAULT_CATEGORY
    if not name or not url:
        return redirect(url_for("index", message="Falta nombre o URL.", ok=0))
    try:
        add_artist(name, url, category)
    except Exception as exc:  # noqa: BLE001
        return redirect(url_for("index", message=f"Error escribiendo subscriptions.yaml: {exc}", ok=0))
    return redirect(
        url_for("index", message=f"Anadido '{html.escape(name)}'. Se descargara en el proximo ciclo de cron.", ok=1)
    )


@app.route("/lidarr/add", methods=["POST"])
def add_to_lidarr():
    name = request.form.get("name", "").strip()
    if not name:
        return redirect(url_for("index", message="Falta el nombre.", ok=0))
    ok, msg = add_artist_to_lidarr(name)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/force-run", methods=["POST"])
def force_run():
    ok, msg = force_run_ytdl_sub()
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/force_redownload", methods=["POST"])
def force_redownload():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    if not artist or not folder:
        return redirect(url_for("index", message="Falta artista o carpeta.", ok=0))
    ok, msg = force_redownload_folder(artist, folder)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/delete_folder", methods=["POST"])
def delete_folder():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    if not artist or not folder:
        return redirect(url_for("index", message="Falta artista o carpeta.", ok=0))
    ok, msg = delete_staging_folder(artist, folder)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/retag_library", methods=["POST"])
def retag_library_route():
    artist = request.form.get("artist", "").strip() or None
    ok, msg = retag_library(artist)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/fill_gaps", methods=["POST"])
def fill_gaps():
    artist = request.form.get("artist", "").strip()
    if not artist:
        return redirect(url_for("index", message="Falta artista.", ok=0))
    ok, msg = fill_gaps_with_singles(artist)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/auto_link", methods=["POST"])
def auto_link():
    artist = request.form.get("artist", "").strip()
    if not artist:
        return redirect(url_for("index", message="Falta artista.", ok=0))
    ok, msg = auto_link_artist(artist)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/direct_download", methods=["POST"])
def direct_download():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    url = request.form.get("url", "").strip()
    if not artist or not folder or not url:
        return redirect(url_for("index", message="Falta artista, carpeta o URL.", ok=0))
    ok, msg = direct_ytdlp_download(artist, folder, url)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/verify_library", methods=["POST"])
def verify_library_route():
    artist = request.form.get("artist", "").strip() or None
    ok, msg = verify_library(artist)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/sync_lyrics", methods=["POST"])
def sync_lyrics_route():
    artist = request.form.get("artist", "").strip() or None
    ok, msg = sync_lyrics(artist)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/tidy_loose", methods=["POST"])
def tidy_loose():
    apply = request.form.get("apply") == "1"
    ok, msg = tidy_loose_files(apply=apply)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/choose_release", methods=["POST"])
def choose_release():
    artist = request.form.get("artist", "").strip()
    album = request.form.get("album", "").strip()
    if not artist or not album:
        return redirect(url_for("index", message="Falta artista o album.", ok=0))
    ok, msg = choose_best_release(artist, album)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/fix_slots", methods=["POST"])
def fix_slots():
    artist = request.form.get("artist", "").strip()
    album = request.form.get("album", "").strip()
    if not artist or not album:
        return redirect(url_for("index", message="Falta artista o album.", ok=0))
    ok, msg = fix_album_slots(artist, album)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/repair_link", methods=["POST"])
def repair_link():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    if not artist or not folder:
        return redirect(url_for("index", message="Falta artista o carpeta.", ok=0))
    ok, msg = repair_lidarr_link(artist, folder)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/import", methods=["POST"])
def import_now():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    if not artist or not folder:
        return redirect(url_for("index", message="Falta artista o carpeta.", ok=0))
    ok, msg = import_album(artist, folder)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


@app.route("/import_bulk", methods=["POST"])
def import_now_bulk():
    artist = request.form.get("artist", "").strip()
    type_class = request.form.get("type_class", "").strip() or None
    if not artist:
        return redirect(url_for("index", message="Falta artista.", ok=0))
    ok, msg = import_bulk(artist, type_class)
    return redirect(url_for("index", message=msg, ok=1 if ok else 0))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
