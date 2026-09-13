"""Trabajos en segundo plano, visibles desde el panel.

Antes, las operaciones largas (una descarga directa, una importacion, un
repaso de la libreria) se lanzaban y el panel decia 'revisa la carpeta
despues'. Eso obligaba a mirar por SSH, que es justo lo que no queremos.

Aqui cada operacion larga queda registrada con su estado, su progreso y las
ultimas lineas de salida, y el panel las muestra mientras corren.
"""

import threading
import time
import traceback
import uuid
from collections import deque

MAX_HISTORIA = 40
MAX_LINEAS = 12

_lock = threading.Lock()
_jobs: "deque[dict]" = deque(maxlen=MAX_HISTORIA)


def _now() -> float:
    return time.time()


def crear(kind: str, label: str) -> dict:
    job = {
        "id": uuid.uuid4().hex[:8],
        "kind": kind,
        "label": label,
        "estado": "en curso",
        "inicio": _now(),
        "fin": None,
        "mensaje": "",
        "progreso": "",
        "lineas": [],
    }
    with _lock:
        _jobs.appendleft(job)
    return job


def log(job: dict, linea: str) -> None:
    """Ultimas lineas de salida, para poder ver que esta haciendo."""
    linea = (linea or "").strip()
    if not linea:
        return
    with _lock:
        job["lineas"] = (job["lineas"] + [linea])[-MAX_LINEAS:]
        job["progreso"] = linea


def terminar(job: dict, ok: bool, mensaje: str) -> None:
    with _lock:
        job["estado"] = "hecho" if ok else "error"
        job["fin"] = _now()
        job["mensaje"] = mensaje


def lanzar(kind: str, label: str, fn, *args, **kwargs) -> dict:
    """Ejecuta fn en segundo plano y devuelve el trabajo ya registrado.

    fn puede aceptar `job=` si quiere ir escribiendo progreso; si no lo
    acepta, se la llama sin el."""
    job = crear(kind, label)

    def correr() -> None:
        try:
            try:
                res = fn(*args, job=job, **kwargs)
            except TypeError as exc:
                if "unexpected keyword argument 'job'" not in str(exc):
                    raise
                res = fn(*args, **kwargs)
            if isinstance(res, tuple) and len(res) == 2:
                ok, msg = res
            else:
                ok, msg = True, str(res)
            terminar(job, bool(ok), str(msg))
        except Exception as exc:  # noqa: BLE001
            log(job, traceback.format_exc().strip().split("\n")[-1])
            terminar(job, False, f"{type(exc).__name__}: {exc}")

    threading.Thread(target=correr, daemon=True).start()
    return job


def listar() -> list[dict]:
    with _lock:
        return [dict(j) for j in _jobs]


def hay_en_curso() -> bool:
    with _lock:
        return any(j["estado"] == "en curso" for j in _jobs)
