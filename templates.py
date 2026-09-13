"""La plantilla HTML del panel."""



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
