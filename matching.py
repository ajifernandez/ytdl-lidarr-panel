"""Emparejar lo descargado con lo que Lidarr espera.

Es la parte delicada del panel: la edicion de YouTube Music y la de
MusicBrainz no siempre llevan las mismas pistas, asi que aqui mandan el
titulo y la duracion, y la posicion solo se usa cuando no las contradicen."""

import difflib
from difflib import SequenceMatcher
import re
import unicodedata
from pathlib import Path

from config import AUTO_MATCH_THRESHOLD, DURATION_TOLERANCE_S, SUGGEST_MATCH_THRESHOLD, local_path
from state import get_override


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    return text


_MBID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def extract_mbid(text: str) -> str | None:
    """Acepta un MBID suelto o una URL de Lidarr/MusicBrainz que lo contenga."""
    m = _MBID_RE.search(text or "")
    return m.group(0).lower() if m else None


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



_FOLDER_TYPE_HINT = re.compile(
    r"^\s*(album|ep|single|lp)\s*[-:]\s*|\s*[-:]?\s*(ep|single|lp)\s*$",
    re.IGNORECASE,
)


def _folder_type_hint(folder_name: str) -> str | None:
    """Que tipo de lanzamiento sugiere el propio nombre de la carpeta
    ('EP - Titulo', 'Titulo - EP'...), antes de que clean_title lo borre.

    Sirve para no emparejar una carpeta claramente marcada como EP con el
    album de mismo nombre (y viceversa) cuando el titulo por si solo no
    basta para distinguirlos."""
    name = re.sub(r"^\[\d{4}\]\s*", "", folder_name)
    m = _FOLDER_TYPE_HINT.search(name)
    if not m:
        return None
    word = (m.group(1) or m.group(2) or "").lower()
    return {"lp": "Album", "album": "Album", "ep": "EP", "single": "Single"}[word]


def _type_bonus(hint: str | None, album: dict) -> float:
    if not hint:
        return 0.0
    album_type = (album.get("albumType") or "").strip()
    if not album_type:
        return 0.0
    if hint == album_type:
        return 0.05
    # Solo penaliza la confusion Album<->EP/Single, que es la que de verdad
    # lleva a vincular el disco equivocado; "Broadcast"/"Other" son menos
    # fiables en MusicBrainz como para descartar por ellos.
    if {hint, album_type} <= {"Album", "EP", "Single"}:
        return -0.05
    return 0.0


def match_album(folder_name: str, albums: list[dict]) -> dict | None:
    """Empareja carpeta -> album de Lidarr.

    Primero exacto (tras limpiar ruido y normalizar), y si no, por parecido
    muy alto. Nunca por subcadena: eso causaba falsos positivos graves, ej.
    'Nuclear' emparejando con 'Madrid Nuclear En Directo'.
    """
    target = _normalize(clean_title(folder_name))
    if not target:
        return None
    hint = _folder_type_hint(folder_name)
    exactos = [a for a in albums if _normalize(clean_title(a["title"])) == target]
    if exactos:
        # Titulo exacto tras limpiar: con mas de un candidato (dos ediciones
        # de MusicBrainz mal separadas con el mismo nombre, ej. dos entradas
        # de 'Cientocero'), manda primero que este monitorizado -- el otro es
        # el que se desmonitorizo a proposito por ser el equivocado -- y
        # despues el tipo (album/EP) si el nombre de la carpeta lo sugiere.
        if len(exactos) > 1:
            exactos.sort(key=lambda a: (a.get("monitored", True), _type_bonus(hint, a)), reverse=True)
        return exactos[0]
    best, best_score = None, 0.0
    for album in albums:
        score = _similarity(target, _normalize(clean_title(album["title"]))) + _type_bonus(hint, album)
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
    hint = _folder_type_hint(folder_name)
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
        score += _type_bonus(hint, album)
        if not album.get("monitored", True):
            score -= 0.05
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
    if best is not None and best_score >= 0.85:
        # Un titulo CASI exacto (>=95%) pesa mas que una duracion que no
        # cuadra del todo: distintos rips del mismo directo recortan el
        # silencio de entrada/salida de forma distinta y pueden diferir mas
        # de la tolerancia normal sin ser una cancion distinta.
        if dur_matches(best) is not False or best_score >= 0.95:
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

    # 3) Ultimo recurso: una unica pista libre con la duracion exacta.
    #    Sirve cuando YouTube Music titula la cancion de otra forma ('La Dama
    #    del Amanecer (Kelpie)' por 'Kelpie') y ademas la coloca en otra
    #    posicion. Solo vale si NINGUNA otra pista libre comparte esa
    #    duracion, para no volver a colocar nada a ciegas.
    if duration is not None:
        exactos = [
            t
            for t in all_tracks
            if t["id"] not in taken and dur_matches(t) is True
        ]
        if len(exactos) == 1:
            return exactos[0], "duracion exacta"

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


_TRACK_NOISE_SUFFIXES = re.compile(
    r"\s*\((?:Audio|Audio Oficial|Lyric Video|Official Video|Official Music Video|"
    r"Video Oficial|Video Lyric|Visualizer|Official Audio|"
    r"Directo[^)]*|Live[^)]*|En Directo[^)]*)\)\s*$",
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
