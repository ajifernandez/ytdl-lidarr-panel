"""La carpeta de descargas y el control de ytdl-sub."""

import json

import os

import re

import shutil

import subprocess

import time

from pathlib import Path

import yaml

from config import (
    AUDIO_EXTENSIONS,
    DEFAULT_CATEGORY,
    DISMISSED_PATH,
    MUSIC_DIRECTORY,
    OVERRIDES_PATH,
    STAGING_PATH,
    SUBSCRIPTIONS_PATH,
    YTDL_SUB_CONTAINER,
    YTDL_SUB_RUN_USER,
)

from matching import _normalize, extract_mbid
from state import load_dismissed, save_dismissed

from notifications import notify_telegram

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
    bajo la misma carpeta.

    La clave se compara sin distinguir mayusculas ni tildes ('Mago de Oz',
    'Mago De Oz' y 'Mägo de Oz' son el mismo artista): ytdl-sub crea una
    carpeta de staging POR CLAVE EXACTA, y anadir el mismo artista con una
    variante distinta de acentuacion partia la descarga en varias carpetas
    que ni Lidarr ni el panel volvian a juntar."""
    data = load_subscriptions()
    releases = data.setdefault("YouTube Releases", {})
    target = _normalize(name)

    for artists in releases.values():
        for existing_name in list(artists or {}):
            if _normalize(existing_name) == target:
                existing = artists[existing_name]
                urls = list(existing) if isinstance(existing, list) else [existing]
                if url not in urls:
                    urls.append(url)
                artists[existing_name] = urls
                save_subscriptions(data)
                return

    cat_key = f"= {category}"
    releases.setdefault(cat_key, {})
    releases[cat_key][name] = url
    save_subscriptions(data)

def scan_staging() -> dict[str, dict]:
    """artist -> {"releases": [(album, n_files, size_bytes, mtime)], "total_size": int}"""
    result: dict[str, dict] = {}
    if not STAGING_PATH.is_dir():
        return result
    for artist_dir in sorted(STAGING_PATH.iterdir()):
        # '_sueltos' es la cuarentena de tidy_loose_files/tidy_duplicate_tracks,
        # no un artista: sin este filtro salia listada como una mas en la vista.
        if not artist_dir.is_dir() or artist_dir.name.startswith("_"):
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


def _carpeta_existente_de(artist: str) -> str | None:
    """Nombre de carpeta ya existente para este artista, comparando sin
    distinguir mayusculas ni tildes."""
    if not STAGING_PATH.is_dir():
        return None
    target = _normalize(artist)
    for d in STAGING_PATH.iterdir():
        if d.is_dir() and _normalize(d.name) == target:
            return d.name
    return None


def direct_ytdlp_download(artist: str, folder: str, url: str, job=None) -> tuple[bool, str]:
    """Descarga directa con yt-dlp dentro del contenedor de ytdl-sub, sin
    pasar por su sistema de suscripciones/archive. Sirve cuando ytdl-sub se
    atasca (solo trae 1 pista nueva por ciclo en playlists ya conocidas).

    Se queda esperando y va contando pistas: antes se lanzaba en modo
    'detach' y la unica forma de saber como iba era mirar la carpeta por
    SSH."""
    try:
        import docker
    except ImportError:
        return False, "Falta el paquete 'docker' en el panel."
    # Si ya hay una carpeta de este artista con otra mayuscula/tilde, se
    # reutiliza esa: crear una carpeta nueva por 'Mago de Oz' vs 'Mägo de Oz'
    # partia las descargas de un mismo artista en carpetas que Lidarr no
    # volvia a juntar.
    artist = _carpeta_existente_de(artist) or artist
    dest = f"/music/{artist}/{folder}"
    destino_local = STAGING_PATH / artist / folder

    def cuenta() -> int:
        try:
            return len([f for f in destino_local.iterdir() if f.suffix.lower() in AUDIO_EXTENSIONS])
        except OSError:
            return 0

    try:
        client = docker.from_env()
        container = client.containers.get(YTDL_SUB_CONTAINER)
        mk = container.exec_run(cmd=["mkdir", "-p", dest], user=YTDL_SUB_RUN_USER)
        if mk.exit_code != 0:
            return False, f"No pude crear la carpeta destino: {mk.output.decode('utf-8', errors='replace')[:200]}"

        antes = cuenta()
        if job is not None:
            from jobs import log as _log

            _log(job, f"Descargando en {folder} (ya habia {antes} pista(s))...")

        _res, stream = container.exec_run(
            cmd=[
                "yt-dlp",
                "--newline",
                "--no-warnings",
                "-x",
                "--audio-format",
                "opus",
                "-o",
                f"{dest}/%(playlist_index)02d - %(title)s.%(ext)s",
                url,
            ],
            user=YTDL_SUB_RUN_USER,
            stream=True,
        )
        ultimo = ""
        for trozo in stream:
            texto = trozo.decode("utf-8", errors="replace")
            for linea in texto.splitlines():
                linea = _ANSI_RE.sub("", linea).strip()
                if not linea:
                    continue
                # Las lineas de porcentaje llegan a cientos: solo interesan
                # los hitos (cada fichero nuevo) y los errores.
                if linea.startswith("[download] Destination:") or "Deleting original" in linea:
                    ultimo = linea.split("/")[-1]
                elif linea.lower().startswith("error"):
                    ultimo = linea
                elif "Downloading item" in linea or "[ExtractAudio]" in linea:
                    ultimo = linea.split("/")[-1]
                else:
                    continue
                if job is not None:
                    from jobs import log as _log

                    _log(job, f"{cuenta()} pista(s) | {ultimo[:90]}")

        ahora = cuenta()
        nuevas = ahora - antes
        notify_telegram(f"\u2b07\ufe0f Descarga directa: {artist} - {folder} ({nuevas} pista(s) nuevas)")
        return True, (
            f"'{folder}': {nuevas} pista(s) nuevas, {ahora} en total en la carpeta. "
            "Ya se puede importar."
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"La descarga directa fallo: {exc}"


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
