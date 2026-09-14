"""Panel web entre YouTube Music (ytdl-sub) y Lidarr.

Aqui solo viven la app Flask y las rutas. La logica esta repartida en:
  config.py         rutas, credenciales y umbrales
  lidarr_api.py     llamadas a Lidarr
  matching.py       emparejar carpetas y ficheros con lo que Lidarr espera
  tagging.py        etiquetas y letras dentro de los ficheros
  staging.py        carpeta de descargas y control de ytdl-sub
  ytmusic.py        consultas a YouTube Music y semillas de MusicBrainz
  library.py        verificar, recolocar y limpiar la libreria ya importada
  templates.py      la plantilla HTML
"""

import html
import re
import time
from urllib.parse import quote_plus, urlencode

import requests
from flask import Flask, Response, redirect, render_template_string, request, send_file, url_for

from config import (
    DEFAULT_CATEGORY,
    GROUP_ORDER,
    GROUP_TITLES,
    LIDARR_API_KEY,
    LIDARR_STAGING_PATH,
    LIDARR_WEB_URL,
    STAGING_PATH,
)
from lidarr_api import (
    add_artist_to_lidarr,
    lidarr_albums_for_artist,
    lidarr_artist_id,
    lidarr_artist_mbid,
    lidarr_artist_names,
    lidarr_artist_url,
    lidarr_get,
    monitored_release_id,
)
import jobs
from library import (
    auto_link_artist,
    choose_best_release,
    fill_gaps_with_singles,
    fix_album_slots,
    import_album,
    import_bulk,
    repair_lidarr_link,
    tidy_duplicate_tracks,
    tidy_loose_files,
    tidy_orphan_files,
    verify_library,
)
from matching import _normalize, clean_title, extract_mbid, match_album, resolve_album, suggest_album
from state import get_override, load_dismissed, load_overrides, save_dismissed, save_overrides
from staging import (
    add_artist,
    delete_staging_folder,
    direct_ytdlp_download,
    force_redownload_folder,
    force_run_ytdl_sub,
    is_ytdl_sub_running,
    list_artists,
    scan_staging,
)
from tagging import retag_library, start_lyrics_sweep, sync_lyrics
from catalog import load_catalog, rebuild_catalog, recheck_catalog
from config import CATALOG_PATH
from templates import CATALOG_PAGE, PAGE
from ytmusic import (
    build_musicbrainz_seed_url,
    classify_release,
    match_yt_type,
    search_ytmusic_albums,
    yt_music_release_types,
)

app = Flask(__name__)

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
                # Solo cuenta como importable si la carpeta tiene ficheros:
                # al importar, Lidarr los MUEVE fuera del staging, asi que la
                # carpeta queda vacia aunque al album le sigan faltando pistas.
                # Sin esta condicion salia "Importar" sobre carpetas vacias.
                "importable": sum(
                    1
                    for it in groups[cls]
                    if it["r"]["lidarr_status"] in ("pending", "partial") and it["n_files"] > 0
                ),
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
            # trackCount es la edicion que Lidarr monitoriza; totalTrackCount
            # suma las pistas de TODAS las ediciones del album, asi que daba
            # por incompletos discos que estaban enteros (12/12 salia 12/15).
            have, total = st.get("trackFileCount", 0), st.get("trackCount", 0)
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
        # Igual que arriba: contamos contra la edicion monitorizada, no contra
        # la suma de todas las ediciones del album.
        artist_tracks_total = sum((a.get("statistics") or {}).get("trackCount", 0) for a in albums)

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

    # Artistas dados de alta en Lidarr que aun no tienen ninguna carpeta de
    # staging (recien anadidos, o su suscripcion todavia no ha descargado
    # nada). Sin esto, un artista nuevo en Lidarr no aparecia en el panel
    # hasta la primera descarga, y no habia forma de saber por que faltaba.
    staged_normalized = {_normalize(a) for a in staging}
    for name in sorted(lidarr_names - staged_normalized):
        artist_id = lidarr_artist_id(name)
        if artist_id is None:
            continue
        albums = lidarr_albums_for_artist(artist_id)
        gaps = []
        for al in albums:
            st = al.get("statistics") or {}
            have, total = st.get("trackFileCount", 0), st.get("trackCount", 0)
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
        artists.append(
            {
                "name": lidarr_get(f"/artist/{artist_id}").get("artistName", name),
                "groups": [],
                "importable_total": 0,
                "suggestions_total": 0,
                "lidarr_only": [],
                "gaps": gaps,
                "tracks_have": sum((a.get("statistics") or {}).get("trackFileCount", 0) for a in albums),
                "tracks_total": sum((a.get("statistics") or {}).get("trackCount", 0) for a in albums),
                "sin_descargas": True,
            }
        )
        lidarr_urls.setdefault(name, lidarr_artist_url(name))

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
        trabajos=jobs.listar(),
        hay_trabajos=jobs.hay_en_curso(),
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
    jobs.lanzar("etiquetas", f"Normalizar etiquetas{(': ' + artist) if artist else ''}", retag_library, artist)
    return redirect(url_for("index", message="Normalizando etiquetas. El resultado sale arriba, en Actividad.", ok=1))

@app.route("/fill_gaps", methods=["POST"])
def fill_gaps():
    artist = request.form.get("artist", "").strip()
    if not artist:
        return redirect(url_for("index", message="Falta artista.", ok=0))
    jobs.lanzar("huecos", f"Rellenar huecos: {artist}", fill_gaps_with_singles, artist)
    return redirect(url_for("index", message=f"Buscando huecos de {artist}. El resultado sale arriba, en Actividad.", ok=1))

@app.route("/auto_link", methods=["POST"])
def auto_link():
    artist = request.form.get("artist", "").strip()
    if not artist:
        return redirect(url_for("index", message="Falta artista.", ok=0))
    jobs.lanzar("vincular", f"Vincular todo: {artist}", auto_link_artist, artist)
    return redirect(url_for("index", message=f"Vinculando lo de {artist}. El resultado sale arriba, en Actividad.", ok=1))

@app.route("/direct_download", methods=["POST"])
def direct_download():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    url = request.form.get("url", "").strip()
    if not artist or not folder or not url:
        return redirect(url_for("index", message="Falta artista, carpeta o URL.", ok=0))
    jobs.lanzar("descarga", f"Descarga directa: {artist} / {folder}", direct_ytdlp_download, artist, folder, url)
    return redirect(url_for("index", message=f"Descargando '{folder}'. El progreso sale arriba, en Actividad.", ok=1))

@app.route("/verify_library", methods=["POST"])
def verify_library_route():
    artist = request.form.get("artist", "").strip() or None
    jobs.lanzar("verificar", f"Verificar libreria{(': ' + artist) if artist else ''}", verify_library, artist)
    return redirect(url_for("index", message="Verificando la libreria. El informe sale arriba, en Actividad.", ok=1))

@app.route("/sync_lyrics", methods=["POST"])
def sync_lyrics_route():
    artist = request.form.get("artist", "").strip() or None
    jobs.lanzar("letras", f"Sincronizar letras{(': ' + artist) if artist else ''}", sync_lyrics, artist)
    return redirect(url_for("index", message="Buscando letras. El resultado sale arriba, en Actividad.", ok=1))

@app.route("/tidy_dupes", methods=["POST"])
def tidy_dupes():
    apply = request.form.get("apply") == "1"
    if not apply:
        ok, msg = tidy_duplicate_tracks(apply=False)
        return redirect(url_for("index", message=msg, ok=1 if ok else 0))
    jobs.lanzar("limpieza", "Apartar canciones duplicadas", tidy_duplicate_tracks, True)
    return redirect(url_for("index", message="Apartando copias duplicadas. El resultado sale arriba, en Actividad.", ok=1))


@app.route("/tidy_orphans", methods=["POST"])
def tidy_orphans():
    apply = request.form.get("apply") == "1"
    if not apply:
        ok, msg = tidy_orphan_files(apply=False)
        return redirect(url_for("index", message=msg, ok=1 if ok else 0))
    jobs.lanzar("limpieza", "Apartar ficheros huerfanos", tidy_orphan_files, True)
    return redirect(url_for("index", message="Apartando huerfanos. El resultado sale arriba, en Actividad.", ok=1))


@app.route("/tidy_loose", methods=["POST"])
def tidy_loose():
    apply = request.form.get("apply") == "1"
    if not apply:
        ok, msg = tidy_loose_files(apply=False)
        return redirect(url_for("index", message=msg, ok=1 if ok else 0))
    jobs.lanzar("limpieza", "Apartar duplicados sueltos", tidy_loose_files, True)
    return redirect(url_for("index", message="Apartando duplicados. El resultado sale arriba, en Actividad.", ok=1))

@app.route("/choose_release", methods=["POST"])
def choose_release():
    artist = request.form.get("artist", "").strip()
    album = request.form.get("album", "").strip()
    if not artist or not album:
        return redirect(url_for("index", message="Falta artista o album.", ok=0))
    jobs.lanzar("edicion", f"Elegir edicion: {artist} / {album}", choose_best_release, artist, album)
    return redirect(url_for("index", message=f"Buscando la edicion que cuadra con '{album}'. El resultado sale arriba, en Actividad.", ok=1))

@app.route("/fix_slots", methods=["POST"])
def fix_slots():
    artist = request.form.get("artist", "").strip()
    album = request.form.get("album", "").strip()
    if not artist or not album:
        return redirect(url_for("index", message="Falta artista o album.", ok=0))
    jobs.lanzar("recolocar", f"Recolocar pistas: {artist} / {album}", fix_album_slots, artist, album)
    return redirect(url_for("index", message=f"Recolocando '{album}'. El resultado sale arriba, en Actividad.", ok=1))

@app.route("/repair_link", methods=["POST"])
def repair_link():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    if not artist or not folder:
        return redirect(url_for("index", message="Falta artista o carpeta.", ok=0))
    jobs.lanzar("reparar", f"Reparar vinculo: {artist} / {folder}", repair_lidarr_link, artist, folder)
    return redirect(url_for("index", message=f"Reparando el vinculo de '{folder}'. El resultado sale arriba, en Actividad.", ok=1))

@app.route("/import", methods=["POST"])
def import_now():
    artist = request.form.get("artist", "").strip()
    folder = request.form.get("folder", "").strip()
    if not artist or not folder:
        return redirect(url_for("index", message="Falta artista o carpeta.", ok=0))
    jobs.lanzar("importar", f"Importar: {artist} / {folder}", import_album, artist, folder)
    return redirect(url_for("index", message=f"Importando '{folder}'. El resultado sale arriba, en Actividad.", ok=1))

@app.route("/import_bulk", methods=["POST"])
def import_now_bulk():
    artist = request.form.get("artist", "").strip()
    type_class = request.form.get("type_class", "").strip() or None
    if not artist:
        return redirect(url_for("index", message="Falta artista.", ok=0))
    jobs.lanzar("importar", f"Importar todo: {artist}", import_bulk, artist, type_class)
    return redirect(url_for("index", message=f"Importando lo pendiente de {artist}. El resultado sale arriba, en Actividad.", ok=1))



@app.route("/cover/<int:album_id>")
def cover(album_id: int):
    """Portada del album, servida por el panel.

    Va por aqui y no directa a Lidarr para no meter la API key en el HTML."""
    try:
        resp = requests.get(
            f"{LIDARR_WEB_URL}/api/v1/mediacover/album/{album_id}/cover.jpg",
            params={"apikey": LIDARR_API_KEY},
            timeout=10,
        )
        if resp.status_code == 200 and resp.content:
            return Response(resp.content, mimetype=resp.headers.get("Content-Type", "image/jpeg"),
                            headers={"Cache-Control": "public, max-age=86400"})
    except requests.RequestException:
        pass
    return Response(status=404)


@app.route("/catalogo")
def catalog_view():
    data = load_catalog()
    filas = []
    message = request.args.get("message", "")
    ok = request.args.get("ok", "1") == "1"
    if request.args.get("recheck") == "1":
        ok, filas, message = recheck_catalog()
    catalogo = []
    for entry in sorted(data.get("artists", {}).values(), key=lambda e: e["lidarr"]["name"]):
        catalogo.append(
            {
                "lidarr": entry["lidarr"],
                "ytmusic": entry.get("ytmusic") or {},
                "misma_persona": entry.get("misma_persona"),
                "albums": sorted(entry.get("albums", {}).values(), key=lambda a: (a.get("year") or "", a["title"])),
            }
        )
    return render_template_string(CATALOG_PAGE, filas=filas, catalogo=catalogo, message=message, ok=ok)


@app.route("/catalogo/rebuild", methods=["POST"])
def catalog_rebuild():
    artist = request.form.get("artist", "").strip() or None
    jobs.lanzar("catalogo", "Reconstruir catalogo", rebuild_catalog, artist)
    return redirect(url_for("catalog_view", message="Reconstruyendo el catalogo contra YouTube Music. Tarda un rato; el progreso sale en el panel, en Actividad.", ok=1))


@app.route("/catalogo/recheck", methods=["POST"])
def catalog_recheck():
    return redirect(url_for("catalog_view", recheck=1))


@app.route("/catalogo/descargar")
def catalog_download():
    if not CATALOG_PATH.is_file():
        return redirect(url_for("catalog_view", message="Todavia no hay catalogo: reconstruyelo primero.", ok=0))
    return send_file(CATALOG_PATH, as_attachment=True, download_name="catalog.json")


if __name__ == "__main__":
    print(f"[letras] {start_lyrics_sweep()}", flush=True)
    app.run(host="0.0.0.0", port=5000)
