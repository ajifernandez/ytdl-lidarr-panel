"""Operaciones sobre la libreria ya importada.

Verificar que cada fichero es la cancion que dice ser, recolocar los que no,
elegir la edicion de MusicBrainz que cuadra con lo descargado y apartar los
restos de importaciones fallidas."""

import os
import re
import shutil
import time
from pathlib import Path

import requests

from config import (
    AUDIO_EXTENSIONS,
    LIDARR_STAGING_PATH,
    DURATION_TOLERANCE_S,
    LIBRARY_PATH,
    QUARANTINE_PATH,
    STAGING_PATH,
    local_path,
)
from lidarr_api import (
    lidarr_albums_for_artist,
    lidarr_artist_id,
    lidarr_get,
    lidarr_post,
    lidarr_put,
    monitored_release_id,
)
from matching import (
    _file_duration,
    _similarity,
    _normalize,
    _title_variants,
    _tracks_by_absolute_position,
    clean_title,
    match_album,
    match_file_to_track,
    resolve_album,
    suggest_album,
)
from notifications import notify_telegram
from staging import scan_staging
from state import get_override, load_dismissed, load_overrides, save_overrides
from ytmusic import classify_release
from tagging import retag_audio_file, retag_library, sync_lyrics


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
            # "Recolocable" significa que los ficheros MAL COLOCADOS tienen
            # sitio en alguna otra pista del album: eso lo arregla "Recolocar
            # pistas". Antes se miraba si el album entero cuadraba, y un disco
            # con 11 pistas bien y 1 rara salia como recolocable aunque esa
            # una no tuviese hueco en ninguna parte.
            libres = [
                e
                for t, d, e in zip(ts, durations, expected)
                if not (d and e and abs(d - e) <= DURATION_TOLERANCE_S)
            ]
            colocables = 0
            for _t, d, _e in bad:
                cands = [(abs(d - h), k) for k, h in enumerate(libres) if h and abs(d - h) <= DURATION_TOLERANCE_S]
                if cands:
                    colocables += 1
                    libres[min(cands)[1]] = None
            kind = "recolocable" if colocables == len(bad) else (
                f"{colocables} recolocable(s) de {len(bad)}" if colocables else "edicion distinta"
            )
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


# Orden de preferencia cuando la misma cancion esta en varios formatos:
# lossless primero, y el resto por calidad habitual. Es el criterio por
# defecto de una libreria de musica; como la limpieza mueve a cuarentena en
# vez de borrar, siempre se puede deshacer.
PREFERENCIA_FORMATO = [".flac", ".wav", ".m4a", ".mp3", ".aac", ".ogg", ".opus", ".webm"]


def _rango_formato(path: Path) -> int:
    try:
        return PREFERENCIA_FORMATO.index(path.suffix.lower())
    except ValueError:
        return len(PREFERENCIA_FORMATO)


def _titulo_de_fichero(path: Path) -> str:
    """Titulo de la cancion, de la etiqueta si la hay y si no del nombre.

    El nombre viene como '04 - Miedo.flac' o, cuando lo puso ytdl-sub,
    '04 - Leiva - Miedo.opus'; nos quedamos con el ultimo trozo."""
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(path, easy=True)
        if audio and audio.tags:
            valor = audio.tags.get("title")
            if valor and str(valor[0]).strip():
                return str(valor[0]).strip()
    except Exception:  # noqa: BLE001
        pass
    tronco = re.sub(r"^\d{1,3}\s*[-.]\s*", "", path.stem)
    return tronco.split(" - ")[-1].strip() or path.stem



def find_duplicate_tracks() -> list[dict]:
    """La misma cancion guardada dos veces en la misma carpeta de album.

    Pasa cuando un disco se ha traido dos veces en formatos distintos (un rip
    en FLAC y la descarga en opus). Lidarr enlaza uno solo, pero Navidrome y
    Jellyfin listan los dos, asi que cada cancion sale duplicada.

    Tambien recoge los ficheros basura '._algo' que deja macOS y los de
    tamano cero, que no son audio aunque lo parezcan por la extension.
    """
    hallazgos: list[dict] = []
    if not LIBRARY_PATH.is_dir():
        return hallazgos
    for artist_dir in sorted(LIBRARY_PATH.iterdir()):
        if not artist_dir.is_dir() or artist_dir.name.startswith("_"):
            continue
        for album_dir in sorted(artist_dir.iterdir()):
            if not album_dir.is_dir():
                continue
            basura, por_duracion = [], {}
            for f in sorted(album_dir.iterdir()):
                if not f.is_file() or f.suffix.lower() not in AUDIO_EXTENSIONS:
                    continue
                if f.name.startswith("._") or f.stat().st_size == 0:
                    basura.append(f)
                    continue
                d = _file_duration(f)
                if not d:
                    basura.append(f)
                    continue
                # Dos copias del mismo tema tienen que coincidir en titulo Y
                # en duracion. Solo por duracion no vale: dos canciones
                # distintas del mismo disco pueden durar lo mismo, y
                # apartariamos una cancion buena creyendo que sobra.
                titulo = _normalize(_titulo_de_fichero(f))
                # Con el titulo mandando, se puede ser mas laxo con la
                # duracion: dos codificaciones del mismo tema pueden diferir
                # unos segundos por el silencio del final.
                clave = next(
                    (
                        k
                        for k in por_duracion
                        if k[0] == titulo and abs(k[1] - d) <= DURATION_TOLERANCE_S
                    ),
                    (titulo, round(d, 1)),
                )
                por_duracion.setdefault(clave, []).append(f)
            sobran = []
            for _clave, files in por_duracion.items():
                if len(files) < 2:
                    continue
                files.sort(key=lambda f: (_rango_formato(f), -f.stat().st_size))
                sobran.extend(files[1:])
            if sobran or basura:
                hallazgos.append(
                    {
                        "artista": artist_dir.name,
                        "album": album_dir.name,
                        "sobran": sobran,
                        "basura": basura,
                        "se_queda": sorted({grupo[0].suffix.lower() for grupo in por_duracion.values() if len(grupo) > 1}),
                    }
                )
    return hallazgos


def tidy_duplicate_tracks(apply: bool = False) -> tuple[bool, str]:
    """Aparta (no borra) las copias sobrantes de la misma cancion."""
    hallazgos = find_duplicate_tracks()
    if not hallazgos:
        return True, "No hay canciones duplicadas dentro de ningun album."

    total = sum(len(h["sobran"]) for h in hallazgos)
    basura = sum(len(h["basura"]) for h in hallazgos)
    if not apply:
        detalle = "; ".join(
            f"{h['artista']} / {h['album']}: {len(h['sobran'])} de sobra"
            + (f", se queda {'/'.join(h['se_queda'])}" if h["sobran"] else "")
            for h in hallazgos[:8]
        )
        cola = f" y {basura} fichero(s) basura" if basura else ""
        return True, (
            f"{total} cancion(es) duplicadas en {len(hallazgos)} album(es){cola}. {detalle}"
        )

    movidos, errores = 0, []
    artistas: set[str] = set()
    for h in hallazgos:
        destino = QUARANTINE_PATH / h["artista"] / h["album"]
        try:
            destino.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            errores.append(f"{h['album']}: {exc}")
            continue
        for f in h["sobran"] + h["basura"]:
            objetivo = destino / f.name
            n = 1
            while objetivo.exists():
                objetivo = destino / f"{f.stem} ({n}){f.suffix}"
                n += 1
            try:
                # shutil.move y no Path.rename: la libreria y la cuarentena
                # estan en montajes distintos, y rename no cruza dispositivos
                # ("Invalid cross-device link").
                shutil.move(str(f), str(objetivo))
                movidos += 1
                artistas.add(h["artista"])
            except OSError as exc:
                errores.append(f"{f.name}: {exc}")

    for artista in artistas:
        aid = lidarr_artist_id(artista)
        if aid is not None:
            try:
                lidarr_post("/command", {"name": "RescanFolders", "artistIds": [aid]})
            except Exception:  # noqa: BLE001
                pass

    msg = (
        f"Apartadas {movidos} copia(s) duplicadas a '{QUARANTINE_PATH}/' (no se ha borrado nada). "
        "Se ha quedado la de mejor formato de cada cancion."
    )
    if errores:
        msg += f" Errores: {'; '.join(errores[:3])}"
    if movidos:
        notify_telegram(f"\U0001f9f9 Limpieza: {movidos} copia(s) duplicadas apartadas")
    return (not errores), msg


def find_orphan_files() -> dict[str, list[Path]]:
    """Ficheros de audio que ya no corresponde a ninguna pista de Lidarr.

    Pasan cuando 'Elegir edicion' cambia el numero de discos de un album: los
    ficheros del CD2 que ya no existe se quedan huerfanos dentro de su
    carpeta, y Navidrome los agrupa como un mini-album sin nombre porque
    nunca se reetiquetan (retag_library solo toca lo que Lidarr conoce)."""
    out: dict[str, list[Path]] = {}
    try:
        artists = lidarr_get("/artist")
    except requests.RequestException:
        return out
    for art in artists:
        artist_dir = LIBRARY_PATH / art["artistName"]
        if not artist_dir.is_dir():
            continue
        try:
            known = {
                str(local_path(f["path"]))
                for f in lidarr_get("/trackfile", artistId=art["id"])
                if f.get("path")
            }
        except requests.RequestException:
            continue
        huerfanos = [
            f
            for f in artist_dir.rglob("*")
            if f.is_file()
            and f.suffix.lower() in AUDIO_EXTENSIONS
            and f.parent != artist_dir  # la raiz ya la cubre find_loose_files
            and str(f) not in known
        ]
        if huerfanos:
            out[art["artistName"]] = huerfanos
    return out


def tidy_orphan_files(apply: bool = False) -> tuple[bool, str]:
    """Aparta (no borra) los ficheros huerfanos que encuentra find_orphan_files."""
    huerfanos = find_orphan_files()
    if not huerfanos:
        return True, "No hay ficheros huerfanos de discos/ediciones antiguas."
    total = sum(len(v) for v in huerfanos.values())
    if not apply:
        detalle = "; ".join(f"{a}: {len(fs)}" for a, fs in huerfanos.items())
        return True, f"{total} fichero(s) huerfano(s) en {len(huerfanos)} artista(s). {detalle}"

    movidos, errores = 0, []
    for artist, files in huerfanos.items():
        for f in files:
            dest_dir = QUARANTINE_PATH / artist / f.parent.name
            try:
                dest_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(dest_dir / f.name))
                movidos += 1
            except OSError as exc:
                errores.append(f"{f.name}: {exc}")
        # limpiar subcarpetas de disco que se han quedado vacias (CD2, etc.)
        for sub in {f.parent for f in files}:
            try:
                if sub.is_dir() and not any(sub.iterdir()):
                    sub.rmdir()
            except OSError:
                pass

    msg = f"Apartados {movidos} fichero(s) huerfano(s) a '{QUARANTINE_PATH}/' (no se ha borrado nada)."
    if errores:
        msg += f" Errores: {'; '.join(errores[:3])}"
    if movidos:
        notify_telegram(f"\U0001f9f9 Limpieza: {movidos} fichero(s) huerfano(s) apartados")
    return (not errores), msg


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
                shutil.move(str(path), str(dest))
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
        if not st.get("trackCount") or st.get("trackFileCount", 0) >= st["trackCount"]:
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
                    f"({stats.get('trackFileCount', 0)}/{stats.get('trackCount', 0)} pistas)"
                )
                # Las letras, solo de este album: son cuatro llamadas a
                # LRCLIB y asi lo nuevo entra ya con letra, sin tener que
                # acordarse de pulsar nada.
                try:
                    _ok, lyr = sync_lyrics(canonical_artist, album_id=album["id"])
                    result_msg += f" | {lyr}"
                except Exception:  # noqa: BLE001
                    pass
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
