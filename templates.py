"""La plantilla HTML del panel."""



PAGE = """
<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="{{ 5 if hay_trabajos else 20 }}">
<title>YouTube -&gt; Lidarr</title>
<style>
  :root {
    --bg: #0f1114; --panel: #171a1f; --panel-2: #1e222a; --line: #272c35;
    --txt: #e8eaed; --dim: #9aa2ad; --accent: #4f8cff; --accent-dim: #2b3d5c;
    --ok: #3fa25a; --warn: #c9a227; --bad: #d0554a; --info: #5a6fd0;
    --r: 10px;
  }
  * { box-sizing: border-box; }
  body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; margin: 0;
         background: var(--bg); color: var(--txt); font-size: 15px; }
  .wrap { max-width: 1360px; margin: 0 auto; padding: 0 1.2rem 4rem; }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }
  small { color: var(--dim); }

  /* ---- barra superior fija: titulo, buscador y acciones globales ---- */
  header.top { position: sticky; top: 0; z-index: 20; background: rgba(15,17,20,.94);
               backdrop-filter: blur(8px); border-bottom: 1px solid var(--line); }
  .top-inner { max-width: 1360px; margin: 0 auto; padding: .7rem 1.2rem;
               display: flex; gap: 1rem; align-items: center; flex-wrap: wrap; }
  .brand { font-weight: 650; font-size: 1.05rem; letter-spacing: .2px; white-space: nowrap; }
  .brand span { color: var(--dim); font-weight: 400; }
  .filter-box { flex: 1 1 260px; min-width: 200px; position: relative; }
  .filter-box input { width: 100%; padding: .5rem .9rem; border-radius: 999px;
                      border: 1px solid var(--line); background: var(--panel); color: var(--txt); font-size: .92rem; }
  .filter-box input:focus { outline: none; border-color: var(--accent); }

  .top-actions { display: flex; gap: .4rem; flex-wrap: wrap; align-items: center; }

  /* ---- botones ---- */
  button, .btn { font-family: inherit; font-size: .85rem; border: 1px solid transparent;
                 border-radius: 7px; padding: .38rem .7rem; cursor: pointer;
                 background: var(--accent); color: #fff; white-space: nowrap; }
  button:hover, .btn:hover { filter: brightness(1.12); }
  button.ghost, a.ghost-link, .btn.ghost { background: var(--panel-2); color: var(--txt);
                                           border-color: var(--line); }
  a.ghost-link { display: inline-block; padding: .32rem .65rem; border-radius: 7px;
                 font-size: .82rem; }
  a.ghost-link:hover { text-decoration: none; background: #262b34; }
  button.small { font-size: .8rem; padding: .3rem .6rem; }
  button.danger { color: var(--bad); }

  /* ---- avisos ---- */
  .msg { padding: .7rem 1rem; border-radius: var(--r); margin: 1rem 0;
         border: 1px solid var(--line); background: var(--panel); }
  .msg.ok { border-left: 3px solid var(--ok); }
  .msg.err { border-left: 3px solid var(--bad); }

  /* ---- tarjetas de resumen ---- */
  .stats { display: grid; gap: .8rem; margin: 1.2rem 0;
           grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }
  .stat { background: var(--panel); border: 1px solid var(--line); border-radius: var(--r); padding: .8rem 1rem; }
  .stat .n { font-size: 1.7rem; font-weight: 650; line-height: 1.1; }
  .stat .n small { font-size: .95rem; font-weight: 400; }
  .stat .k { color: var(--dim); font-size: .82rem; margin-top: .15rem; }
  .stat.c-ok .n { color: var(--ok); } .stat.c-info .n { color: var(--accent); }
  .stat.c-warn .n { color: var(--warn); } .stat.c-bad .n { color: var(--bad); }

  h2 { font-size: 1.05rem; margin: 2rem 0 .6rem; padding-bottom: .4rem;
       border-bottom: 1px solid var(--line); font-weight: 600; }
  h4 { font-weight: 600; }

  /* ---- ficha de artista ---- */
  .artist { background: var(--panel); border: 1px solid var(--line); border-radius: var(--r);
            margin-bottom: 1rem; overflow: hidden; }
  .artist > summary { list-style: none; cursor: pointer; padding: .9rem 1.1rem;
                      display: flex; gap: .6rem; align-items: center; flex-wrap: wrap; }
  .artist > summary::-webkit-details-marker { display: none; }
  .artist > summary:hover { background: var(--panel-2); }
  .artist-name { font-size: 1.1rem; font-weight: 650; }
  .artist-body { padding: 0 1.1rem 1rem; }
  .meter { flex: 0 0 120px; height: 5px; border-radius: 3px; background: var(--panel-2); overflow: hidden; }
  .meter i { display: block; height: 100%; background: var(--ok); }

  /* ---- rejilla de lanzamientos, estilo Navidrome ---- */
  .grid { display: grid; gap: .9rem; margin-top: .6rem;
          grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); }
  .card { background: var(--panel-2); border: 1px solid var(--line); border-radius: var(--r);
          overflow: hidden; display: flex; flex-direction: column; }
  .card.is-dismissed { opacity: .45; }
  .cover { position: relative; aspect-ratio: 1; background: #11141a; display: flex;
           align-items: center; justify-content: center; overflow: hidden; }
  .cover img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .cover .ph { font-size: 2.2rem; opacity: .18; }
  .cover .corner { position: absolute; top: .4rem; right: .4rem; }
  .card-body { padding: .55rem .7rem .7rem; display: flex; flex-direction: column; gap: .35rem; flex: 1; }
  .card-title { font-weight: 600; font-size: .92rem; line-height: 1.25; word-break: break-word; }
  .card-sub { font-size: .78rem; color: var(--dim); display: flex; gap: .4rem; flex-wrap: wrap; align-items: center; }
  .card-actions { margin-top: auto; display: flex; gap: .3rem; flex-wrap: wrap; align-items: center; }
  .card-actions form { display: flex; gap: .25rem; margin: 0; align-items: center; }
  .card-actions input[type=text] { width: 100%; min-width: 0; padding: .25rem .45rem; border-radius: 6px;
                                   border: 1px solid var(--line); background: var(--bg); color: var(--txt); font-size: .78rem; }
  .card-actions input[type=number] { width: 3.2rem; padding: .25rem; border-radius: 6px;
                                     border: 1px solid var(--line); background: var(--bg); color: var(--txt); font-size: .78rem; }
  .more { border-top: 1px dashed var(--line); padding-top: .4rem; margin-top: .2rem; width: 100%; }
  .more > summary { cursor: pointer; font-size: .78rem; color: var(--dim); list-style: none; }
  .more > summary::-webkit-details-marker { display: none; }
  .more > summary:hover { color: var(--txt); }
  .more .card-actions { margin-top: .4rem; }

  /* ---- distintivos ---- */
  .badge { display: inline-block; padding: .12rem .5rem; border-radius: 999px;
           font-size: .74rem; white-space: nowrap; border: 1px solid transparent; }
  .status-imported { background: rgba(63,162,90,.18); color: #6ed08a; border-color: rgba(63,162,90,.35); }
  .status-pending  { background: rgba(201,162,39,.16); color: #e0c04e; border-color: rgba(201,162,39,.33); }
  .status-none     { background: rgba(154,162,173,.14); color: var(--dim); border-color: var(--line); }
  .type-album { background: rgba(79,140,255,.15); color: #8fb5ff; }
  .type-ep, .type-single { background: rgba(90,111,208,.15); color: #9aa8e8; }
  .type-broadcast, .type-other { background: rgba(154,162,173,.14); color: var(--dim); }
  .estimated { opacity: .7; font-style: italic; }

  /* ---- tablas auxiliares (huecos, subscripciones, busqueda) ---- */
  table { border-collapse: collapse; width: 100%; font-size: .87rem; }
  th, td { text-align: left; padding: .38rem .6rem; border-bottom: 1px solid var(--line); }
  th { color: var(--dim); font-weight: 600; }
  details.sub { margin: .6rem 0; }
  details.sub > summary { cursor: pointer; color: var(--dim); font-size: .87rem; padding: .3rem 0; }
  .path-row { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap;
              color: var(--dim); font-size: .82rem; margin: .2rem 0 .6rem; }
  code { background: var(--panel-2); padding: .12rem .4rem; border-radius: 5px; font-size: .82rem; }
  .forms-row { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center; margin: .6rem 0; }
  .forms-row input[type=text] { padding: .45rem .7rem; border-radius: 7px; border: 1px solid var(--line);
                                background: var(--panel); color: var(--txt); font-size: .88rem; }
  /* ---- actividad ---- */
  .jobs { background: var(--panel); border: 1px solid var(--line); border-radius: var(--r); margin: 1rem 0; }
  .jobs > summary { cursor: pointer; padding: .7rem 1rem; display: flex; gap: .6rem; align-items: center; list-style: none; }
  .jobs > summary::-webkit-details-marker { display: none; }
  .job { display: flex; gap: .7rem; align-items: flex-start; padding: .55rem 1rem;
         border-top: 1px solid var(--line); font-size: .87rem; }
  .job .dot { flex: 0 0 auto; width: 9px; height: 9px; border-radius: 50%; margin-top: .35rem; }
  .job.en-curso .dot { background: var(--accent); animation: latido 1.1s ease-in-out infinite; }
  .job.hecho .dot { background: var(--ok); }
  .job.error .dot { background: var(--bad); }
  .job .cuerpo { flex: 1; min-width: 0; }
  .job .det { color: var(--dim); font-size: .8rem; word-break: break-word; }
  .job.error .det { color: #e8918a; }
  @keyframes latido { 0%,100% { opacity: 1; } 50% { opacity: .25; } }
  .hidden-by-filter { display: none !important; }
  .no-hits { color: var(--dim); padding: 1rem 0; }
</style>
</head>
<body>
<header class="top">
  <div class="top-inner">
    <div class="brand">YouTube Music <span>&rarr;</span> Lidarr</div>
    <div class="filter-box">
      <input id="filtro" type="search" placeholder="Filtrar artista o lanzamiento..." autocomplete="off">
    </div>
    <div class="top-actions">
      <form method="post" action="{{ url_for('force_run') }}">
        <button type="submit" title="Lanza el ciclo de descargas sin esperar al cron diario">&#8681; Descargar ahora</button>
      </form>
      <a class="ghost-link" href="{{ url_for('catalog_view') }}" title="Que artista y que album de Lidarr corresponde a cada playlist de YouTube Music, y si siguen sincronizados">Catalogo</a>
      <details class="sub" style="margin:0;position:relative;">
        <summary class="ghost-link" style="color:var(--txt);">Mantenimiento</summary>
        <div style="position:absolute;right:0;top:2.2rem;background:var(--panel);border:1px solid var(--line);
                    border-radius:var(--r);padding:.6rem;display:flex;flex-direction:column;gap:.4rem;z-index:30;min-width:250px;">
          <form method="post" action="{{ url_for('verify_library_route') }}">
            <button class="ghost" style="width:100%" type="submit" title="Compara la duracion real de cada fichero con la que Lidarr espera, para detectar audio guardado bajo el titulo de otra cancion">Verificar libreria</button>
          </form>
          <form method="post" action="{{ url_for('sync_lyrics_route') }}" onsubmit="return confirm('Embebe las letras dentro de los ficheros y descarga de LRCLIB las que falten. Puede tardar varios minutos. Continuar?');">
            <button class="ghost" style="width:100%" type="submit" title="Las letras se piden solas al importar y cada pocas horas; esto lo fuerza ahora">Sincronizar letras</button>
          </form>
          <form method="post" action="{{ url_for('tidy_loose') }}">
            <button class="ghost" style="width:100%" type="submit" title="Lista los ficheros de audio tirados sueltos en la raiz de cada artista">Revisar sueltos</button>
          </form>
          <form method="post" action="{{ url_for('tidy_dupes') }}">
            <button class="ghost" style="width:100%" type="submit" title="Busca la misma cancion guardada dos veces en un album (p. ej. el mismo disco en FLAC y en opus), que hace que salga duplicada en Navidrome">Revisar duplicadas</button>
          </form>
          <form method="post" action="{{ url_for('tidy_dupes') }}" onsubmit="return confirm('Aparta las copias sobrantes de cada cancion, quedandose con la de mejor formato. No borra nada. Continuar?');">
            <input type="hidden" name="apply" value="1">
            <button class="ghost" style="width:100%" type="submit" title="Mueve (no borra) las copias de sobra fuera de la libreria">Apartar duplicadas</button>
          </form>
          <form method="post" action="{{ url_for('tidy_orphans') }}" onsubmit="return confirm('Aparta los ficheros de discos/ediciones antiguas que Lidarr ya no conoce (p. ej. un CD2 que quedo huerfano al cambiar de edicion). No borra nada. Continuar?');">
            <input type="hidden" name="apply" value="1">
            <button class="ghost" style="width:100%" type="submit" title="Para cuando Elegir edicion deja carpetas de disco huerfanas que salen como album fantasma en Navidrome">Apartar huerfanos de ediciones</button>
          </form>
          <form method="post" action="{{ url_for('tidy_loose') }}" onsubmit="return confirm('Aparta a la carpeta _sueltos los ficheros sueltos que son duplicado exacto de una pista ya colocada. No borra nada. Continuar?');">
            <input type="hidden" name="apply" value="1">
            <button class="ghost" style="width:100%" type="submit" title="Mueve (no borra) los duplicados sueltos fuera de la libreria">Apartar duplicados sueltos</button>
          </form>
          <form method="post" action="{{ url_for('retag_library_route') }}" onsubmit="return confirm('Reescribe las etiquetas de toda la libreria con los datos de Lidarr. Continuar?');">
            <button class="ghost" style="width:100%" type="submit" title="Normaliza ARTIST/ALBUM/TITLE usando los valores canonicos de Lidarr">Normalizar etiquetas</button>
          </form>
        </div>
      </details>
    </div>
  </div>
</header>

<div class="wrap">

{% if message %}
<div class="msg {{ 'ok' if ok else 'err' }}">{{ message }}</div>
{% endif %}

{% if ytdl_running %}
<div class="msg ok">
  &#9203; ytdl-sub esta descargando ahora mismo...
  {% if ytdl_last_line %}<br><small>{{ ytdl_last_line }}</small>{% endif %}
</div>
{% endif %}

{% if trabajos %}
<details class="jobs" {{ 'open' if hay_trabajos else '' }}>
  <summary>
    <strong>Actividad</strong>
    {% if hay_trabajos %}
      <span class="badge status-pending">{{ trabajos|selectattr('estado','equalto','en curso')|list|length }} en curso</span>
      <small>la pagina se refresca sola cada 5s mientras haya algo corriendo</small>
    {% else %}
      <small>ultimas operaciones</small>
    {% endif %}
  </summary>
  {% for j in trabajos[:12] %}
  <div class="job {{ j.estado|replace(' ','-') }}">
    <span class="dot"></span>
    <div class="cuerpo">
      <div>{{ j.label }}</div>
      <div class="det">
        {% if j.estado == 'en curso' %}{{ j.progreso or 'empezando...' }}
        {% else %}{{ j.mensaje }}{% endif %}
      </div>
    </div>
    <small>{{ j.inicio|timeago }}</small>
  </div>
  {% endfor %}
</details>
{% endif %}

<div class="stats">
  <div class="stat c-ok">
    <div class="n">{{ totals.tracks_have }}<small>/{{ totals.tracks_total }}</small></div>
    <div class="k">pistas en Lidarr{% if totals.tracks_total %} ({{ (100 * totals.tracks_have / totals.tracks_total)|round|int }}%){% endif %}</div>
  </div>
  <div class="stat c-info"><div class="n">{{ totals.importable }}</div><div class="k">listas para importar</div></div>
  <div class="stat c-warn"><div class="n">{{ totals.suggestions }}</div><div class="k">con vinculo sugerido</div></div>
  <div class="stat c-bad"><div class="n">{{ totals.gaps }}</div><div class="k">albumes incompletos</div></div>
</div>

<h2>Buscar en YouTube Music</h2>
<form class="forms-row" method="get" action="{{ url_for('index') }}">
  <input type="text" name="q" value="{{ search_query or '' }}" placeholder="Artista o album, ej. Leiva Nuclear" style="flex:1 1 320px;">
  <button type="submit">Buscar</button>
</form>
{% if search_results %}
<table>
  <tr><th></th><th>Titulo</th><th>Artista</th><th>Ano</th><th>Tipo</th><th></th></tr>
  {% for res in search_results %}
  <tr>
    <td>{% if res.thumb %}<img src="{{ res.thumb }}" alt="" style="width:40px;height:40px;border-radius:5px;object-fit:cover;">{% endif %}</td>
    <td>{{ res.title }}</td><td>{{ res.artist }}</td><td>{{ res.year }}</td><td>{{ res.type }}</td>
    <td>
      <form method="post" action="{{ url_for('add') }}">
        <input type="hidden" name="name" value="{{ res.artist }}">
        <input type="hidden" name="url" value="{{ res.playlist_url }}">
        <input type="hidden" name="category" value="{{ default_category }}">
        <button class="small" type="submit">Anadir</button>
      </form>
    </td>
  </tr>
  {% endfor %}
</table>
{% elif search_query %}
<p class="no-hits">Sin resultados para &laquo;{{ search_query }}&raquo;.</p>
{% endif %}

<details class="sub">
  <summary>Anadir un canal o playlist a mano</summary>
  <form class="forms-row" method="post" action="{{ url_for('add') }}">
    <input type="text" name="name" placeholder="Nombre del artista" required>
    <input type="text" name="url" placeholder="https://music.youtube.com/@canal/releases" required style="flex:1 1 340px;">
    <input type="text" name="category" value="{{ default_category }}">
    <button type="submit">Anadir a subscriptions.yaml</button>
  </form>
</details>

<h2>Biblioteca</h2>
<div class="forms-row">
  <a class="ghost-link" href="{{ url_for('index', show_dismissed=0 if show_dismissed else 1) }}">
    {{ 'Ocultar descartados' if show_dismissed else 'Ver descartados (%d)'|format(dismissed_count) }}</a>
  <button class="ghost" type="button" onclick="document.querySelectorAll('details.artist,details.group-toggle').forEach(d=>d.open=false)">Colapsar todo</button>
  <button class="ghost" type="button" onclick="document.querySelectorAll('details.artist,details.group-toggle').forEach(d=>d.open=true)">Expandir todo</button>
</div>

{% for artist in artists %}
<details class="artist" data-artist="{{ artist.name }}" open>
  <summary>
    <span class="artist-name">{{ artist.name }}</span>
    {% if artist.get('sin_descargas') %}
      <span class="badge status-pending" title="Esta en Lidarr pero aun no tiene ninguna carpeta descargada">En Lidarr, sin descargas</span>
    {% elif artist.name|norm in lidarr_names %}
      <span class="badge status-imported">En Lidarr</span>
    {% else %}
      <form method="post" action="{{ url_for('add_to_lidarr') }}" onclick="event.stopPropagation()">
        <input type="hidden" name="artist" value="{{ artist.name }}">
        <button class="small" type="submit">Anadir a Lidarr</button>
      </form>
    {% endif %}
    {% if artist.tracks_total %}
    <span class="meter" title="{{ artist.tracks_have }}/{{ artist.tracks_total }} pistas">
      <i style="width: {{ (100 * artist.tracks_have / artist.tracks_total)|round|int }}%"></i></span>
    <small>{{ artist.tracks_have }}/{{ artist.tracks_total }} pistas</small>
    {% endif %}
    {% if artist.importable_total %}
    <form method="post" action="{{ url_for('import_now_bulk') }}" onclick="event.stopPropagation()">
      <input type="hidden" name="artist" value="{{ artist.name }}">
      <button class="small" type="submit">Importar todo ({{ artist.importable_total }})</button>
    </form>
    {% endif %}
    {% if artist.suggestions_total %}
    <form method="post" action="{{ url_for('auto_link') }}" onclick="event.stopPropagation()">
      <input type="hidden" name="artist" value="{{ artist.name }}">
      <button class="small ghost" type="submit">Vincular todo ({{ artist.suggestions_total }})</button>
    </form>
    {% endif %}
    <form method="post" action="{{ url_for('fill_gaps') }}" onclick="event.stopPropagation()">
      <input type="hidden" name="artist" value="{{ artist.name }}">
      <button class="small ghost" type="submit" title="Busca las pistas que faltan entre los singles sueltos ya descargados, comprobando la duracion">Rellenar huecos</button>
    </form>
    {% if lidarr_urls.get(artist.name|norm) %}
    <a class="ghost-link" href="{{ lidarr_urls[artist.name|norm] }}" target="_blank" onclick="event.stopPropagation()">Abrir en Lidarr &rarr;</a>
    {% endif %}
  </summary>

  <div class="artist-body">
    <div class="path-row">Ruta para importacion manual en Lidarr:
      <code>{{ lidarr_staging_path }}/{{ artist.name }}</code></div>

    {% if artist.gaps %}
    <details class="sub">
      <summary>Albumes incompletos en Lidarr ({{ artist.gaps|length }})</summary>
      <table>
        <tr><th>Album</th><th>Ano</th><th>Pistas</th><th>Buscar</th></tr>
        {% for g in artist.gaps %}
        <tr>
          <td>{{ g.title }}</td><td>{{ g.year }}</td>
          <td><span class="badge {{ 'status-pending' if g.have else 'status-none' }}">{{ g.have }}/{{ g.total }}</span></td>
          <td>
            <a class="ghost-link" href="{{ (artist.name, g.title)|yt_search_url }}" target="_blank">&#9654; YT Music</a>
            <a class="ghost-link" href="{{ url_for('index', q=artist.name ~ ' ' ~ g.title) }}">Buscar y anadir</a>
            <a class="ghost-link" href="{{ lidarr_web_url }}/album/{{ g.mbid }}" target="_blank">Lidarr</a>
          </td>
        </tr>
        {% endfor %}
      </table>
    </details>
    {% endif %}

    {% for group in artist.groups %}
    <details class="group-toggle" data-key="{{ artist.name }}::{{ group.key }}">
      <summary>
        <h4 style="display:inline-block;margin:.4rem 0;">{{ group.title }} <small>({{ group.releases|length }})</small></h4>
        {% if group.importable > 0 %}
        <form style="display:inline" method="post" action="{{ url_for('import_now_bulk') }}" onclick="event.stopPropagation()">
          <input type="hidden" name="artist" value="{{ artist.name }}">
          <input type="hidden" name="type_class" value="{{ group.key }}">
          <button class="small" type="submit">Importar todo ({{ group.importable }})</button>
        </form>
        {% endif %}
      </summary>

      <div class="grid">
        {% for item in group.releases %}
        {% set r = item.r %}
        <article class="card{% if r.dismissed %} is-dismissed{% endif %}" data-release="{{ item.album }} {{ r.lidarr_title or '' }}">
          <div class="cover">
            {% if r.lidarr_album_id %}
              <img src="{{ url_for('cover', album_id=r.lidarr_album_id) }}" alt="" loading="lazy"
                   onerror="this.remove()">
            {% else %}<span class="ph">&#9835;</span>{% endif %}
            <span class="corner">
              {% if r.lidarr_status == 'imported' %}<span class="badge status-imported">Completo</span>
              {% elif r.lidarr_status == 'partial' %}
                <span class="badge status-pending" title="A este album le faltan pistas en Lidarr{% if item.n_files == 0 %}; la carpeta de descargas esta vacia, asi que no hay nada que importar: lo que falta hay que descargarlo{% endif %}">{{ r.lidarr_percent|round|int }}%{% if item.n_files == 0 %} &mdash; falta descargar{% endif %}</span>
              {% elif r.lidarr_status == 'pending' %}
                {% if item.n_files > 0 %}<span class="badge status-pending">Listo para importar</span>
                {% else %}<span class="badge status-none" title="La carpeta esta vacia: ya se importo (Lidarr mueve los ficheros) o aun no se ha descargado nada">Sin ficheros</span>{% endif %}
              {% else %}<span class="badge status-none">Sin vincular</span>{% endif %}
            </span>
          </div>
          <div class="card-body">
            <div class="card-title">{{ item.album }}</div>
            <div class="card-sub">
              {% if r.estimated %}<span class="badge type-{{ r.type_class }} estimated">{{ r.type_label }}</span>{% endif %}
              <span>{{ item.n_files }} fich.</span>
              <span>{{ '%.0f'|format(item.size / 1048576) }} MB</span>
              <span>{{ item.mtime|timeago }}</span>
              <a href="{{ (artist.name, item.album)|yt_search_url }}" target="_blank" title="Buscar en YouTube Music">&#9654;</a>
            </div>
            {% if r.lidarr_title %}<div class="card-sub"><small>Lidarr: {{ r.lidarr_title }}</small></div>{% endif %}

            <div class="card-actions">
              {% if artist.name|norm in lidarr_names and r.lidarr_status in ('pending', 'partial') and item.n_files > 0 %}
              <form method="post" action="{{ url_for('import_now') }}">
                <input type="hidden" name="artist" value="{{ artist.name }}">
                <input type="hidden" name="folder" value="{{ item.album }}">
                <button class="small" type="submit" title="Emparejar pista a pista y mandar a Lidarr">&#10003; Importar</button>
              </form>
              {% endif %}
              {% if r.suggestion %}
              <form method="post" action="{{ url_for('link_album') }}">
                <input type="hidden" name="artist" value="{{ artist.name }}">
                <input type="hidden" name="folder" value="{{ item.album }}">
                <input type="hidden" name="mbid_or_url" value="{{ r.suggestion.mbid }}">
                <button class="small" type="submit" style="background:var(--warn);color:#111;"
                        title="Vincular a este album de Lidarr">&#8594; {{ r.suggestion.title }} ({{ r.suggestion.score }}%)</button>
              </form>
              {% endif %}
              {% if artist.name|norm in lidarr_names and r.lidarr_status == 'none' %}
              <form method="post" action="{{ url_for('link_album') }}" style="flex:1 1 100%;">
                <input type="hidden" name="artist" value="{{ artist.name }}">
                <input type="hidden" name="folder" value="{{ item.album }}">
                <input type="text" name="mbid_or_url" placeholder="MBID o URL de Lidarr/MusicBrainz">
                <input type="number" name="medium" min="1" value="1" title="Numero de disco/CD">
                <button class="small ghost" type="submit">&#128279;</button>
              </form>
              {% endif %}

              <details class="more">
                <summary>Mas acciones</summary>
                <div class="card-actions">
                  <form method="post" action="{{ url_for('direct_download') }}" onsubmit="return !!this.url.value;" style="flex:1 1 100%;">
                    <input type="hidden" name="artist" value="{{ artist.name }}">
                    <input type="hidden" name="folder" value="{{ item.album }}">
                    <input type="text" name="url" placeholder="URL playlist (yt-dlp directo)">
                    <button class="small ghost" type="submit" title="Descarga directa, sin pasar por el archive de ytdl-sub">&#8681;</button>
                  </form>
                  {% if artist.name|norm in lidarr_names and r.lidarr_status in ('pending', 'partial') %}
                  <form method="post" action="{{ url_for('repair_link') }}">
                    <input type="hidden" name="artist" value="{{ artist.name }}">
                    <input type="hidden" name="folder" value="{{ item.album }}">
                    <button class="small ghost" type="submit" title="Para cuando Lidarr dice que ya importo pero las pistas siguen sin archivo">Reparar vinculo</button>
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
                    <button class="small ghost" type="submit" title="Cambia la edicion de MusicBrainz que monitoriza Lidarr a la que cuadra con lo descargado">Elegir edicion</button>
                  </form>
                  {% endif %}
                  <form method="post" action="{{ url_for('force_redownload') }}" onsubmit="return confirm('Esto borra los archivos locales de esta carpeta y limpia el cache de ytdl-sub. Continuar?');">
                    <input type="hidden" name="artist" value="{{ artist.name }}">
                    <input type="hidden" name="folder" value="{{ item.album }}">
                    <button class="small ghost" type="submit" title="Borra lo local y el cache de ytdl-sub, y relanza">Forzar re-descarga</button>
                  </form>
                  {% if r.mb_url %}
                  <a class="ghost-link" href="{{ r.mb_url }}" target="_blank" title="Dar de alta el disco en MusicBrainz">MusicBrainz</a>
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
                  <form method="post" action="{{ url_for('delete_folder') }}" onsubmit="return confirm('BORRAR definitivamente la carpeta {{ item.album }} y sus {{ item.n_files }} archivo(s)? No se puede deshacer.');">
                    <input type="hidden" name="artist" value="{{ artist.name }}">
                    <input type="hidden" name="folder" value="{{ item.album }}">
                    <button class="small ghost danger" type="submit" title="Borra la carpeta de descargas">Borrar</button>
                  </form>
                </div>
              </details>
            </div>
          </div>
        </article>
        {% endfor %}
      </div>
    </details>
    {% endfor %}

    {% if not artist.groups %}<p><small>Aun no hay nada descargado.</small></p>{% endif %}
  </div>
</details>
{% endfor %}

<details class="sub">
  <summary>Subscripciones de ytdl-sub ({{ subscriptions|length }})</summary>
  <table>
    <tr><th>Categoria</th><th>Artista</th><th>URL</th></tr>
    {% for category, name, url in subscriptions %}
    <tr><td>{{ category }}</td><td>{{ name }}</td><td><a href="{{ url }}" target="_blank">{{ url }}</a></td></tr>
    {% endfor %}
  </table>
</details>

</div><!-- .wrap -->

<script>
(function () {
  // ---- recordar que secciones quedan abiertas ----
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

  // ---- filtro en vivo: escribir esconde lo que no casa ----
  // Sin recargar, porque la pagina se refresca sola cada 20s y una busqueda
  // contra el servidor se perderia a la siguiente recarga.
  var input = document.getElementById('filtro');
  if (!input) return;
  var artistas = Array.prototype.slice.call(document.querySelectorAll('details.artist'));
  var norm = function (t) {
    return (t || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
  };

  function aplicar() {
    var q = norm(input.value.trim());
    localStorage.setItem('ytdl-lidarr-filtro', input.value);
    artistas.forEach(function (art) {
      var nombre = norm(art.getAttribute('data-artist'));
      var casaArtista = !q || nombre.indexOf(q) !== -1;
      var visibles = 0;
      art.querySelectorAll('.card[data-release]').forEach(function (card) {
        var casa = casaArtista || norm(card.getAttribute('data-release')).indexOf(q) !== -1;
        card.classList.toggle('hidden-by-filter', !!q && !casa);
        if (!q || casa) visibles++;
      });
      art.classList.toggle('hidden-by-filter', !!q && visibles === 0);
      // Con filtro activo se abre solo lo que tiene resultados, para no
      // obligar a ir desplegando a mano.
      if (q && visibles) {
        art.open = true;
        art.querySelectorAll('details.group-toggle').forEach(function (g) {
          g.open = g.querySelectorAll('.card:not(.hidden-by-filter)').length > 0;
        });
      }
    });
  }

  var guardado = localStorage.getItem('ytdl-lidarr-filtro');
  if (guardado) { input.value = guardado; aplicar(); }
  input.addEventListener('input', aplicar);
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { input.value = ''; aplicar(); }
  });
  // La recarga automatica cada 20s molesta mientras se filtra o se escribe.
  document.addEventListener('focusin', function (e) {
    if (e.target.matches('input, textarea')) {
      var meta = document.querySelector('meta[http-equiv="refresh"]');
      if (meta) meta.remove();
    }
  });
})();
</script>

</body>
</html>
"""


CATALOG_PAGE = """
<title>Catalogo Lidarr &lt;-&gt; YouTube Music</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 2rem; background: #111; color: #eee; }
  a { color: #7ba9ff; }
  h1 { margin-bottom: .2rem; }
  .msg { padding: .6rem 1rem; border-radius: 6px; margin: 1rem 0; background: #1e5c2a; }
  .msg.err { background: #6b1e1e; }
  button, .btn { background: #2d6cdf; color: #fff; border: 0; border-radius: 5px;
                 padding: .4rem .8rem; cursor: pointer; font-size: .9rem; text-decoration: none; }
  button.ghost, a.ghost { background: #333; }
  .bar { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center; margin: 1rem 0; }
  table { border-collapse: collapse; width: 100%; font-size: .88rem; }
  th, td { text-align: left; padding: .35rem .6rem; border-bottom: 1px solid #262626; vertical-align: top; }
  th { color: #aaa; font-weight: 600; }
  .badge { display: inline-block; padding: .1rem .5rem; border-radius: 10px; font-size: .78rem; white-space: nowrap; }
  .s-error, .s-revisar, .s-desaparecido { background: #6b1e1e; }
  .s-edicion.cambiada, .s-sin { background: #7a4a12; }
  .s-dudoso { background: #8a6d1f; }
  .s-incompleto { background: #3a3a6b; }
  .s-falta { background: #2f5d3a; }
  small { color: #999; }
</style>
<h1>Catalogo Lidarr &lt;-&gt; YouTube Music</h1>
<small>Que artista y que album de Lidarr corresponde a que playlist de YouTube Music.
Se guarda en disco, asi que el emparejamiento no se pierde al reinstalar.</small>

{% if message %}<div class="msg {{ '' if ok else 'err' }}">{{ message }}</div>{% endif %}

<div class="bar">
  <a class="btn ghost" href="{{ url_for('index') }}">&larr; Volver al panel</a>
  <form method="post" action="{{ url_for('catalog_rebuild') }}" onsubmit="return confirm('Consulta YouTube Music artista por artista. Tarda un rato. Continuar?');">
    <button type="submit">Reconstruir catalogo</button>
  </form>
  <form method="post" action="{{ url_for('catalog_recheck') }}">
    <button class="ghost" type="submit" title="Compara el catalogo guardado con como estan hoy Lidarr y YouTube Music">Re-check de sincronia</button>
  </form>
  <a class="btn ghost" href="{{ url_for('catalog_download') }}">Descargar catalog.json</a>
</div>

{% if filas %}
<table>
  <tr><th>Estado</th><th>Artista</th><th>Lanzamiento</th><th>Detalle</th><th></th></tr>
  {% for f in filas %}
  <tr>
    <td><span class="badge s-{{ f.estado.split(' ')[0] }}">{{ f.estado }}</span></td>
    <td>{{ f.artista }}</td>
    <td>{{ f.album }}</td>
    <td><small>{{ f.detalle }}</small></td>
    <td>{% if f.url %}<a href="{{ f.url }}" target="_blank">YT Music</a>{% endif %}</td>
  </tr>
  {% endfor %}
</table>
{% endif %}

{% if catalogo %}
<h2>Enlaces guardados</h2>
{% for a in catalogo %}
<h3>{{ a.lidarr.name }}
  {% if a.ytmusic.url %}<a class="ghost" href="{{ a.ytmusic.url }}" target="_blank">YT Music: {{ a.ytmusic.name }}</a>{% endif %}
  {% if a.misma_persona == False %}<span class="badge s-revisar">revisar identidad</span>{% endif %}
</h3>
<table>
  <tr><th>Album en Lidarr</th><th>Pistas</th><th>Playlist de YouTube Music</th><th>Confianza</th></tr>
  {% for al in a.albums %}
  <tr>
    <td>{{ al.title }} <small>{{ al.year }}</small></td>
    <td>{{ al.have }}/{{ al.tracks }}</td>
    <td>
      {% if al.ytmusic %}<a href="{{ al.ytmusic.url }}" target="_blank">{{ al.ytmusic.title }}</a>
      {% elif al.candidato %}<span class="badge s-dudoso">dudoso</span> <a href="{{ al.candidato.url }}" target="_blank">{{ al.candidato.title }}</a>
      {% else %}<small>sin equivalente</small>{% endif %}
    </td>
    <td><small>{{ '%.0f%%'|format((al.confianza or 0) * 100) }}</small></td>
  </tr>
  {% endfor %}
</table>
{% endfor %}
{% endif %}
"""
