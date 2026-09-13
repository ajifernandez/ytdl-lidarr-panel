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
| **pistas en Lidarr** | Cuántas de las pistas que Lidarr espera tienen ya fichero. Es la métrica real de "cuánta música tengo". |
| **listas para importar** | Carpetas ya descargadas y emparejadas, a las que solo les falta pulsar Importar. |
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

Cada fila es una carpeta de `/media/youtube-music/<artista>/`.

| Botón | Qué hace | Cuándo usarlo |
|---|---|---|
| **▶ YT Music** | Busca ese álbum en YouTube Music | Para comprobar qué es realmente lo que has bajado |
| **Importar** | Manda los ficheros a Lidarr emparejando pista por pista | Cuando la fila dice Pendiente o Parcial |
| **→ Nombre (85%)** | Vincula la carpeta a ese álbum de Lidarr | Cuando el panel ha detectado a qué álbum corresponde pero el nombre no es idéntico |
| **Vincular** | Vinculación manual pegando un MBID o una URL de Lidarr/MusicBrainz | Cuando no hay sugerencia y sabes tú a qué álbum va. El campo `disco` es para discos dobles (CD1 = 1, CD2 = 2) |
| **Preparar en MusicBrainz** | Abre MusicBrainz con el formulario de alta ya relleno | Cuando el disco no existe en MusicBrainz y hay que darlo de alta para que Lidarr pueda verlo |
| **Descartar / Restaurar** | Oculta la fila de la vista | Para quitar ruido (singles sueltos que nunca van a estar en Lidarr). No borra nada ni afecta al estado real |
| **Forzar re-descarga** | Borra los ficheros locales **y** limpia el caché de ytdl-sub, y relanza | Cuando ytdl-sub cree que ya se descargó algo que en realidad falta |
| **Descarga directa** | Descarga con `yt-dlp` directo, saltándose ytdl-sub | Cuando ytdl-sub se atasca y solo trae una pista por ciclo. Pega la URL de la playlist en el campo de al lado |
| **Reparar vínculo con Lidarr** | Rehace la asociación de ficheros que ya están en la librería | Cuando Lidarr dice "importado" pero las pistas siguen sin fichero |
| **Borrar** | Borra la carpeta de staging y sus ficheros | Solo para basura (p. ej. carpetas de vídeos del canal). Pide confirmación y **no se puede deshacer** |

---

## Botones generales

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
