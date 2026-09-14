# ytdl-lidarr-panel

Panel web que hace de puente entre **YouTube Music** (descargado con `ytdl-sub`)
y **Lidarr**. Resuelve el problema de que Lidarr no sabe emparejar por sí solo
lo que baja ytdl-sub, porque los nombres de carpeta no coinciden con los de
MusicBrainz.

Corre en `http://192.168.1.136:5050` dentro del stack `arr-stack`.

---

## El flujo, en corto

```
YouTube Music --(ytdl-sub)--> /media/youtube-music  --(este panel)-->  Lidarr --> /media/music --> Navidrome/Jellyfin
                               (staging)                (emparejar +        (librería final)
                                                         importar)
```

El panel **no descarga ni reproduce nada**: decide qué carpeta de staging
corresponde a qué álbum de Lidarr, y lanza la importación con el número de
pista correcto.

---

## Resumen de arriba

Cuatro contadores que dicen de un vistazo cómo va todo:

| Contador | Qué significa |
|---|---|
| **pistas en Lidarr** | Cuántas de las pistas que Lidarr espera tienen ya fichero. Se cuenta contra la **edición monitorizada** (`trackCount`), no contra `totalTrackCount`, que suma las pistas de todas las ediciones del álbum y daba por incompletos discos enteros. |
| **listas para importar** | Carpetas con ficheros dentro, emparejadas y pendientes. Una carpeta vacía **no** cuenta: al importar, Lidarr *mueve* los ficheros fuera del staging, así que la carpeta queda vacía aunque al álbum le falten pistas. |
| **con vínculo sugerido** | Carpetas cuyo nombre no cuadra exacto pero se parece mucho a un álbum de Lidarr. Un clic las vincula. |
| **álbumes incompletos** | Álbumes de Lidarr (de 4+ pistas) a los que les faltan ficheros. Es la lista de "qué me queda por conseguir". |

---

## Botones por artista

- **Añadir a Lidarr** — da de alta el artista en Lidarr si aún no está.
- **Importar todo (N)** — importa de golpe todas las carpetas de ese artista
  que ya están emparejadas y pendientes.
- **Vincular todo (N)** — aplica de golpe todas las sugerencias fiables de
  emparejamiento. Descarta sola cualquier sugerencia cuyo número de pistas no
  cuadre con el álbum, para no repetir errores tipo "La Maqueta" (8 pistas)
  emparejado con el single "Niebla (Maqueta)" (1 pista).
- **Abrir en Lidarr** — va a la ficha del artista.

### Álbumes incompletos en Lidarr

Desplegable con los álbumes a los que les faltan pistas, ordenados por cuánto
falta. Por cada uno:

- **▶ YT Music** — abre la búsqueda de ese álbum en YouTube Music.
- **Buscar y añadir** — lo busca dentro del propio panel, para añadirlo a
  `subscriptions.yaml` con un clic.
- **Lidarr** — abre el álbum en Lidarr.

---

## Botones por carpeta descargada

Cada fila es una carpeta de `/media/youtube-music/<artista>/`. Los botones van
en una sola linea, en el orden del flujo real y separados por grupos:

**descargar** &#124; **vincular** &#124; **importar** &#8214; *resto de acciones*

| Grupo | Boton | Que hace | Cuando usarlo |
|---|---|---|---|
| 1. Descargar | **&#8681; Descargar** | Descarga con `yt-dlp` directo, saltandose ytdl-sub | Cuando ytdl-sub se atasca y solo trae una pista por ciclo. Pega la URL de la playlist en el campo de al lado |
| 2. Vincular | **&#8594; Nombre (85%)** | Vincula la carpeta a ese album de Lidarr | Cuando el panel ha detectado a que album corresponde pero el nombre no es identico |
| 2. Vincular | **&#128279; Vincular** | Vinculacion manual pegando un MBID o una URL de Lidarr/MusicBrainz | Cuando no hay sugerencia y sabes tu a que album va. El campo `disco` es para discos dobles (CD1 = 1, CD2 = 2) |
| 3. Importar | **&#10003; Importar** | Manda los ficheros a Lidarr emparejando pista por pista | Cuando la fila dice Pendiente o Parcial |
| Resto | **Reparar vinculo** | Rehace la asociacion de ficheros que ya estan en la libreria | Cuando Lidarr dice "importado" pero las pistas siguen sin fichero |
| Resto | **Elegir edicion** | Cambia la edicion de MusicBrainz que monitoriza Lidarr a la que cuadra con lo descargado | Cuando un album sale siempre incompleto porque Lidarr monitoriza una edicion con bonus que YouTube Music no tiene (ver abajo) |
| Resto | **Recolocar pistas** | Re-empareja **por duracion** los ficheros ya importados, los renombra y reetiqueta | Cuando el audio es bueno pero esta guardado bajo el titulo de otra cancion (ver abajo) |
| Resto | **Forzar re-descarga** | Borra los ficheros locales **y** limpia el cache de ytdl-sub, y relanza | Cuando ytdl-sub cree que ya se descargo algo que en realidad falta |
| Resto | **MusicBrainz** | Abre MusicBrainz con el formulario de alta ya relleno | Cuando el disco no existe en MusicBrainz y hay que darlo de alta para que Lidarr pueda verlo |
| Resto | **Descartar / Restaurar** | Oculta la fila de la vista | Para quitar ruido (singles sueltos que nunca van a estar en Lidarr). No borra nada |
| Resto | **Borrar** | Borra la carpeta de staging y sus ficheros | Solo para basura (p. ej. carpetas de videos del canal). Pide confirmacion y **no se puede deshacer** |
| (titulo) | **&#9654; YT Music** | Busca ese album en YouTube Music | Para comprobar que es realmente lo que has bajado |

---

## El fallo de las pistas corridas (y como se arregla)

Si la version de YouTube Music de un disco tiene **menos pistas** que la edicion
que Lidarr conoce de MusicBrainz, el emparejamiento por posicion mete cada
audio en la ranura siguiente: la cancion 9 acaba guardada como la 8, y asi
hasta el final. El reproductor muestra un titulo y suena otra cosa.

- **Verificar libreria** (arriba del todo) compara la duracion real de cada
  fichero con la que Lidarr espera y lista los albumes afectados, diciendo si
  son *recolocables* (el audio esta, solo mal colocado) o de *edicion distinta*
  (el audio simplemente no es el de esa edicion; ahi no hay nada que recolocar).
- **Recolocar pistas** arregla los recolocables: empareja por duracion, renombra
  dentro de la misma carpeta, reescribe las etiquetas con los datos de Lidarr y
  pide un reescaneo. **No borra ni descarga nada.**

## Botones generales

- **Sincronizar letras** — mete la letra dentro de cada fichero (Navidrome y
  Amperfy la leen de ahi) y baja de LRCLIB las que falten. Un `.lrc` suelto se
  pierde en cuanto se renombra el audio; embebida, no. **No hace falta
  pulsarlo para lo nuevo**: ver abajo.
- **Revisar sueltos** — lista los ficheros de audio tirados en la raiz de cada
  artista, fuera de cualquier album.
- **Apartar duplicados sueltos** — mueve (no borra) a `<staging>/_sueltos/` los
  que son duplicado exacto de una pista ya colocada. Los que no existen en
  ningun album se dejan y se listan, porque esos hay que importarlos.
- **Revisar duplicadas** / **Apartar duplicadas** — la misma cancion dos veces
  DENTRO de la carpeta de un album (p. ej. el mismo disco en FLAC y en opus).
  Se queda con la de mejor formato.
- **Apartar huerfanos de ediciones** — ficheros que Lidarr ya no conoce porque
  `Elegir edicion` cambio el numero de discos del album (un CD2 que sobra tras
  pasar a una edicion de un solo disco). Sin esto, Navidrome los agrupaba como
  un mini-album sin nombre.
- **Verificar libreria** — comprueba que ningun fichero esta guardado bajo el
  titulo de otra cancion, comparando duraciones contra Lidarr.
- **Forzar descarga de ytdl-sub ahora** — lanza el ciclo de descargas sin
  esperar al cron diario. Mientras corre, sale un aviso verde arriba diciendo
  qué está bajando.
- **Buscar en YouTube Music** — busca un álbum y lo añade a
  `subscriptions.yaml` con un clic.
- **Añadir canal nuevo** — da de alta un artista entero (URL de canal) o una
  playlist suelta.
- **Colapsar / Expandir todo** — las secciones de Álbumes / EPs / Singles
  vienen cerradas por defecto y recuerdan cómo las dejaste.

---

## Cómo empareja (y por qué es conservador)

1. **Vínculo manual guardado** (`overrides.json`), si existe: manda siempre.
2. **Título exacto** tras limpiar el ruido que mete ytdl-sub: el prefijo de
   año `[2015]`, prefijos `Album - ` / `EP - `, sufijos `- EP`, y paréntesis
   de edición (`(Remasterizado)`, `(Deluxe)`...).
3. **Parecido alto** (≥ 93 %): se aplica solo.
4. **Parecido medio** (≥ 72 %) o un título que es prefijo del otro
   (`Malicia` → `Malicia: La noche de las brujas`): se ofrece como sugerencia,
   nunca se aplica solo.

Nunca empareja por subcadena suelta. Esa regla existe porque una vez emparejó
`Nuclear` con `Madrid Nuclear - En Directo` y metió 12 pistas de un directo
dentro del disco de estudio, renombradas como si fueran las originales.

Cuando dos carpetas apuntan al mismo álbum, se queda con el vínculo la que
tiene más ficheros y la otra se reclasifica.

---

## Detalles que evitan fallos silenciosos

- Cada fichero se **re-etiqueta** antes de importar (artista, álbum, título y
  número de pista canónicos de Lidarr). Sin esto, Jellyfin agrupaba por las
  etiquetas crudas de YouTube y salían artistas duplicados (`Mago de Oz` vs
  `Mägo de Oz`).
- El envío a Lidarr incluye el `id` del candidato y fuerza el álbum a
  monitorizado. Sin ambas cosas, Lidarr responde "completado" sin enlazar nada.
- Tras importar se **verifica** que de verdad hay pistas enlazadas, y si no,
  te lo dice y te sugiere "Reparar vínculo".
- En discos dobles, si un fichero no encaja por número dentro de su disco, se
  empareja por posición absoluta. Sin esto solo entraba la primera mitad.

---

## Los albumes fantasma y las canciones duplicadas

Si Navidrome o Jellyfin muestran un artista con albumes repetidos, o el mismo
disco partido en dos, casi siempre es una de estas tres:

1. **Ficheros sueltos en la raiz del artista.** Los reproductores los agrupan
   como un album sin nombre. Salian porque el formato multi-disco de Lidarr
   estaba puesto como `{track:00} - {Track Title}`, **sin carpeta de album**,
   asi que cada disco doble se volcaba en la raiz. Debe ser:
   `{Album Title} ({Release Year})/CD{medium:0}/{track:00} - {Track Title}`.
   Con eso arreglado, un *Rename Files* en Lidarr los recoloca solos.
2. **Copias duplicadas.** El mismo audio dentro de su carpeta y suelto en la
   raiz: cada cancion sale dos veces. Eso lo limpia **Apartar duplicados
   sueltos**.
3. **Filas viejas en la base de datos de Navidrome.** Ficheros que ya no
   existen pero siguen listados. Se arregla con `ND_SCANNER_PURGEMISSING=full`
   y un escaneo completo (`navidrome scan --full`).

La cuarentena vive **fuera** de la libreria (`<staging>/_sueltos/`) a
proposito: si se deja dentro, Lidarr la indexa y vuelve a enlazar justo lo que
acabas de apartar.

---

## Cuando el album sale siempre incompleto

MusicBrainz suele tener varias ediciones del mismo disco. Si Lidarr monitoriza
la digital de 26 pistas y YouTube Music sirve las 16 del disco original, el
album se queda incompleto para siempre **y** las pistas entran corridas.
**Elegir edicion** mira las duraciones de lo que hay en disco y se queda con la
edicion que cuadra.

---

## Las letras se piden solas

No hay que acordarse de pulsar nada:

- **Al importar un album**, el panel pide las letras de ese album y solo de
  ese. Son cuatro llamadas a LRCLIB y no retrasa la importacion de forma
  apreciable.
- **Cada 12 h** repasa la libreria entera buscando las que sigan sin letra.
  Reintentar tiene sentido porque LRCLIB va anadiendo letras con el tiempo, y
  como solo mira las que faltan no repite trabajo.

El intervalo se cambia con `LYRICS_SWEEP_HOURS` en el `compose.yaml`; con `0`
se desactiva el repaso y las letras solo se piden al importar. El boton
**Sincronizar letras** sigue estando para forzarlo a mano.

Las letras van **dentro del fichero**, no en un `.lrc` al lado: un `.lrc` se
queda huerfano en cuanto Lidarr o la recolocacion renombran el audio.

---

## Artistas recien anadidos en Lidarr

Un artista dado de alta en Lidarr pero sin nada descargado todavia aparece en
el panel marcado **"En Lidarr, sin descargas"**, con un aviso de que hace
falta anadir un canal o playlist suya. Antes, el panel solo listaba artistas
con una carpeta de staging ya creada, asi que uno recien anadido en Lidarr
sencillamente no aparecia en ningun sitio.

---

## Un artista, una sola carpeta

Añadir la misma persona con distinta mayúscula o tilde ('Mago de Oz', 'Mägo
de Oz') creaba tres carpetas de staging y tres entradas en `subscriptions.yaml`
que ni Lidarr ni el panel volvían a juntar solas. `add_artist` y la descarga
directa ahora comparan sin distinguir mayúsculas ni tildes antes de crear nada
nuevo, así que basta con escribir el nombre razonablemente parecido.

---

## Por que un album sigue incompleto

Si a un album le faltan pistas y su carpeta de descargas esta vacia, **no hay
nada que importar**: lo que falta hay que descargarlo. La tarjeta lo dice
("falta descargar" / "Sin ficheros") y el boton Importar no aparece.

De los incompletos, hay dos casos bien distintos:

- **Se puede intentar**: existe la playlist en YouTube Music con mas pistas de
  las que tienes. Pega su URL en *Descargar* dentro de "Mas acciones".
- **Limitado por la fuente**: YouTube Music no tiene ese disco, o su version
  tiene menos pistas que la edicion de MusicBrainz. Ahi no hay nada que hacer
  desde aqui; como mucho, **Elegir edicion** si Lidarr esta monitorizando una
  edicion mas grande de la que existe en YouTube Music.

El **Re-check de sincronia** del catalogo separa los dos casos.

---

## Actividad: ver que esta pasando sin salir del panel

Todo lo que tarda (descargar, importar, verificar, recolocar, letras,
reconstruir el catalogo) corre en segundo plano y aparece en **Actividad**,
arriba del todo: que se esta haciendo, por donde va y como acabo. Mientras haya
algo corriendo la pagina se refresca cada 5 s en vez de cada 20.

Antes una descarga directa decia "revisa la carpeta despues", lo que obligaba a
entrar por SSH. Ahora dice, por ejemplo, *"1 pista(s) nuevas, 16 en total en la
carpeta. Ya se puede importar."*

---

## Catalogo Lidarr &lt;-&gt; YouTube Music

En `/catalogo` (enlace en la barra de arriba) queda escrito **que artista y que
album de Lidarr corresponde a que playlist de YouTube Music**, con el
`playlistId` real, no el nombre. Se guarda en `catalog.json`, que se puede subir
al repo: asi el emparejamiento sobrevive a reinstalar el contenedor.

- **Reconstruir catalogo** — consulta Lidarr y YouTube Music artista por artista
  y escribe los enlaces. Lo que no llega al 82 % de parecido se marca como
  *dudoso* en vez de enlazarse a ciegas.
- **Re-check de sincronia** — no toca nada, solo dice donde se han separado los
  dos lados:
  - *revisar* — YouTube Music devuelve un nombre distinto: puede ser un homonimo.
  - *dudoso* / *sin enlace* — no hay un equivalente claro en YouTube Music.
  - *incompleto* — al album le faltan pistas.
  - *edicion cambiada* — la edicion que monitoriza Lidarr ya no es la del catalogo.
  - *falta en Lidarr* — esta en YouTube Music y Lidarr no lo tiene dado de alta.
- **Descargar catalog.json** — para subirlo al repo.

---

## Estructura del codigo

```
app.py            solo la app Flask y las rutas
jobs.py           trabajos en segundo plano, lo que sale en Actividad
catalog.py        enlaces Lidarr <-> YouTube Music y re-check de sincronia
config.py         rutas, credenciales y umbrales
state.py          overrides y descartados (lo que se guarda entre recargas)
lidarr_api.py     llamadas a Lidarr
matching.py       emparejar carpetas y ficheros con lo que Lidarr espera
tagging.py        etiquetas y letras dentro de los ficheros
staging.py        carpeta de descargas y control de ytdl-sub
ytmusic.py        consultas a YouTube Music y semillas de MusicBrainz
library.py        verificar, recolocar y limpiar la libreria ya importada
templates.py      la plantilla HTML
```

---

## Avisos por Telegram

El panel avisa al importar un álbum, al reparar un vínculo y al lanzar una
descarga directa. Lidarr **no** notifica importaciones manuales (solo las que
vienen de un cliente de descarga), por eso lo hace el panel.

Se configura con `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` en el
`compose.yaml`. Si no están, no se envía nada y todo lo demás sigue igual.

---

## Ficheros de estado

En `/mnt/pool/configs/ytdl-sub/`:

- `subscriptions.yaml` — qué artistas y playlists sigue ytdl-sub.
- `overrides.json` — vínculos manuales carpeta → álbum (MBID + nº de disco).
- `dismissed.json` — carpetas ocultas de la vista.
- `.ytdl-sub-<artista>-download-archive.json` (en la carpeta de staging) —
  lo que ytdl-sub cree que ya bajó. "Forzar re-descarga" limpia justo esto.
