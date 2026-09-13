"""Rutas, credenciales y umbrales. Todo lo que cambia entre entornos."""

import os
from pathlib import Path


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


AUDIO_EXTENSIONS = {".opus", ".m4a", ".mp3", ".flac", ".ogg", ".wav", ".aac", ".webm"}


# Cuanto puede desviarse la duracion de un fichero respecto a la que Lidarr
# espera para seguir considerandolo la misma grabacion.
DURATION_TOLERANCE_S = 5


# La cuarentena NO puede vivir dentro de la libreria: Lidarr indexa esa
# carpeta y volveria a enlazar los ficheros apartados, y Navidrome/Jellyfin
# los mostrarian como un album fantasma. Va al lado del staging.
QUARANTINE_PATH = STAGING_PATH / "_sueltos"


LRCLIB_URL = "https://lrclib.net/api/get"

# Cada cuantas horas repasa el panel la libreria buscando letras que falten.
# LRCLIB va anadiendo letras con el tiempo, asi que reintentar tiene sentido.
# Con 0 se desactiva el repaso y las letras solo se piden al importar.
# Catalogo de enlaces Lidarr <-> YouTube Music. Va en el volumen de configuracion
# para que sobreviva al contenedor, y se puede copiar al repo.
CATALOG_PATH = Path(os.environ.get("CATALOG_PATH", "/ytdl-config/catalog.json"))

LYRICS_SWEEP_HOURS = float(os.environ.get("LYRICS_SWEEP_HOURS", "12"))


# Por encima de este parecido damos el emparejamiento por bueno sin preguntar.
AUTO_MATCH_THRESHOLD = 0.93


# Entre este y el anterior lo ofrecemos como sugerencia de un clic.
SUGGEST_MATCH_THRESHOLD = 0.72


TYPE_LABELS = {"Album": "Album", "EP": "EP", "Single": "Single", "Broadcast": "Directo", "Other": "Otro"}


GROUP_ORDER = ["album", "ep", "single", "broadcast", "other"]


GROUP_TITLES = {"album": "Albumes", "ep": "EPs", "single": "Singles", "broadcast": "Directos", "other": "Otros"}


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
