#!/usr/bin/env python3
"""Inspetor de Metadados: app GTK4/libadwaita para o GNOME.

    inspetor-metadados                       abre a janela
    inspetor-metadados FOTO.jpg              analisa um arquivo
    inspetor-metadados https://site.com.br   analisa uma página e as imagens dela
    inspetor-metadados --json RESULTADO.json mostra uma análise já feita (usado pela extensão)

Arraste arquivos, pastas ou links para a janela, ou cole com Ctrl+V.
"""
import json
import os
import shutil
import sys
import threading
import urllib.parse

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import metadados  # noqa: E402

APP_ID = 'io.github.brenowiler.InspetorMetadados'
CONFIG = os.path.join(GLib.get_user_config_dir(), 'inspetor-metadados', 'config.json')
PADRAO = {'imagens': 24, 'whois': True, 'originais': True}
ICONE_ALERTA = {'vermelho': ('dialog-error-symbolic', 'error'),
                'amarelo': ('dialog-warning-symbolic', 'warning'),
                'info': ('dialog-information-symbolic', 'accent')}
CSS = b"""
.miniatura { border-radius: 10px; }
.cartao-imagem { padding: 6px; border-radius: 12px; }
.cartao-imagem:hover { background-color: alpha(currentColor, 0.07); }
.legenda { font-size: 0.85em; }
.selo-gps { color: @error_color; }
.selo-exif { color: @warning_color; }
.selo-original { color: @accent_color; }
.selo-midia { background: alpha(black, 0.65); color: white; border-radius: 6px; padding: 1px 6px;
              font-size: 0.8em; font-weight: bold; }
"""


def ler_config():
    try:
        with open(CONFIG) as f:
            return {**PADRAO, **json.load(f)}
    except (OSError, ValueError):
        return dict(PADRAO)


def gravar_config(cfg):
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    with open(CONFIG, 'w') as f:
        json.dump(cfg, f, indent=2)


def textura(caminho, largura, altura):
    """Carrega uma miniatura reduzida (não segura a imagem inteira na memória)."""
    if not caminho or not os.path.exists(caminho):
        return None
    try:
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(caminho, largura, altura, True)
        pb = pb.apply_embedded_orientation() or pb
        return Gdk.Texture.new_for_pixbuf(pb)
    except GLib.Error:
        pass
    try:  # GIF animado que o carregador comum recusa: usa o primeiro quadro
        pb = GdkPixbuf.PixbufAnimation.new_from_file(caminho).get_static_image()
        escala = min(largura / pb.get_width(), altura / pb.get_height(), 1)
        pb = pb.scale_simple(max(1, int(pb.get_width() * escala)), max(1, int(pb.get_height() * escala)),
                             GdkPixbuf.InterpType.BILINEAR)
        return Gdk.Texture.new_for_pixbuf(pb)
    except (GLib.Error, TypeError, ZeroDivisionError, AttributeError):
        return None


def linha(rotulo, valor, link=None, ao_copiar=None, ao_abrir=None):
    row = Adw.ActionRow(title=rotulo, subtitle=valor or '—', use_markup=False)
    row.add_css_class('property')
    row.set_subtitle_selectable(True)
    if link and ao_abrir:
        b = Gtk.Button(icon_name='web-browser-symbolic', valign=Gtk.Align.CENTER, tooltip_text='Abrir')
        b.add_css_class('flat')
        b.connect('clicked', lambda *_: ao_abrir(link))
        row.add_suffix(b)
    if ao_copiar:
        b = Gtk.Button(icon_name='edit-copy-symbolic', valign=Gtk.Align.CENTER, tooltip_text='Copiar')
        b.add_css_class('flat')
        b.connect('clicked', lambda *_: ao_copiar(valor))
        row.add_suffix(b)
    return row


def limpar(caixa):
    filho = caixa.get_first_child()
    while filho:
        prox = filho.get_next_sibling()
        caixa.remove(filho)
        filho = prox


class Janela(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title='Inspetor de Metadados', default_width=1000, default_height=760)
        self.resultado = None
        self.historico = []
        self._vez = 0

        # ---------- cabeçalho
        cab = Adw.HeaderBar()
        self.voltar = Gtk.Button(icon_name='go-previous-symbolic', tooltip_text='Voltar', visible=False)
        self.voltar.connect('clicked', lambda *_: self._voltar())
        cab.pack_start(self.voltar)
        abrir = Adw.SplitButton(icon_name='document-open-symbolic', tooltip_text='Abrir arquivo (Ctrl+O)')
        abrir.connect('clicked', lambda *_: self.escolher_arquivo())
        menu_abrir = Gio.Menu()
        menu_abrir.append('Abrir arquivo…', 'win.abrir')
        menu_abrir.append('Abrir pasta…', 'win.abrir-pasta')
        abrir.set_menu_model(menu_abrir)
        cab.pack_start(abrir)

        self.entrada = Gtk.Entry(hexpand=True, placeholder_text='Arquivo, pasta ou URL. Enter para analisar',
                                 primary_icon_name='system-search-symbolic', secondary_icon_name='edit-paste-symbolic',
                                 secondary_icon_tooltip_text='Colar e analisar', width_chars=60)
        self.entrada.connect('activate', lambda e: self.analisar(e.get_text()))
        self.entrada.connect('icon-press', lambda e, pos: self.colar() if pos == Gtk.EntryIconPosition.SECONDARY
                             else self.analisar(e.get_text()))
        cab.set_title_widget(Adw.Clamp(maximum_size=720, child=self.entrada, hexpand=True))

        menu = Gio.Menu()
        sec = Gio.Menu()
        sec.append('Baixar…', 'win.baixar')
        sec.append('Copiar resumo', 'win.copiar-resumo')
        sec.append('Exportar JSON…', 'win.exportar')
        sec.append('Salvar cópia sem metadados…', 'win.limpar')
        sec.append('Abrir com o app padrão', 'win.abrir-externo')
        menu.append_section(None, sec)
        sec = Gio.Menu()
        sec.append('Preferências', 'win.preferencias')
        sec.append('Limpar cache de downloads', 'win.limpar-cache')
        sec.append('Sobre o Inspetor de Metadados', 'win.sobre')
        menu.append_section(None, sec)
        cab.pack_end(Gtk.MenuButton(icon_name='open-menu-symbolic', menu_model=menu, tooltip_text='Menu'))
        self.recarregar = Gtk.Button(icon_name='view-refresh-symbolic', tooltip_text='Analisar de novo', visible=False)
        self.recarregar.connect('clicked', lambda *_: self.analisar(self.resultado['alvo'], empilhar=False))
        cab.pack_end(self.recarregar)

        for nome, func in (('abrir', lambda *_: self.escolher_arquivo()),
                           ('abrir-pasta', lambda *_: self.escolher_arquivo(pasta=True)),
                           ('copiar-resumo', lambda *_: self.copiar_resumo()),
                           ('exportar', lambda *_: self.exportar()),
                           ('baixar', lambda *_: self.baixar()),
                           ('limpar', lambda *_: self.salvar_limpo()),
                           ('abrir-externo', lambda *_: self.abrir_externo()),
                           ('preferencias', lambda *_: self.preferencias()),
                           ('limpar-cache', lambda *_: self.limpar_cache()),
                           ('sobre', lambda *_: self.sobre()),
                           ('colar', lambda *_: self.colar()),
                           ('focar', lambda *_: self.entrada.grab_focus())):
            a = Gio.SimpleAction.new(nome, None)
            a.connect('activate', func)
            self.add_action(a)
        for nome in ('copiar-resumo', 'exportar', 'limpar', 'abrir-externo', 'baixar'):
            self.lookup_action(nome).set_enabled(False)

        # ---------- páginas
        self.pilha = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        inicio = Adw.StatusPage(icon_name='image-x-generic-symbolic', title='Inspetor de Metadados',
                                description='Arraste uma imagem, vídeo, pasta ou link para cá, cole com Ctrl+V '
                                            'ou digite um endereço acima.')
        botoes = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        for rot, pasta in (('Abrir arquivo', False), ('Abrir pasta', True)):
            b = Gtk.Button(label=rot)
            b.add_css_class('pill')
            if not pasta:
                b.add_css_class('suggested-action')
            b.connect('clicked', lambda _b, p=pasta: self.escolher_arquivo(pasta=p))
            botoes.append(b)
        inicio.set_child(botoes)
        self.pilha.add_named(inicio, 'inicio')

        carregando = Adw.StatusPage(title='Analisando…')
        self.carregando = carregando
        sp = Gtk.Spinner(spinning=True, width_request=48, height_request=48, halign=Gtk.Align.CENTER)
        carregando.set_child(sp)
        self.pilha.add_named(carregando, 'carregando')

        self.pag_erro = Adw.StatusPage(icon_name='dialog-error-symbolic', title='Não deu para analisar')
        self.pilha.add_named(self.pag_erro, 'erro')

        self.vistas = Adw.ViewStack(vexpand=True)
        self.pilha.add_named(self.vistas, 'resultado')
        self.troca = Adw.ViewSwitcher(stack=self.vistas, policy=Adw.ViewSwitcherPolicy.WIDE)
        self.barra_troca = Gtk.CenterBox(center_widget=self.troca, visible=False, margin_top=6, margin_bottom=6)

        self.caixa_resumo = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=24,
                                    margin_bottom=24, margin_start=18, margin_end=18)
        self.vistas.add_titled_with_icon(self._rolar(self.caixa_resumo), 'resumo', 'Resumo', 'view-reveal-symbolic')

        det = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.busca = Gtk.SearchEntry(placeholder_text='Filtrar metadados (nome ou valor)', margin_top=12,
                                     margin_start=18, margin_end=18, margin_bottom=6)
        self.busca.connect('search-changed', lambda *_: self._filtrar_detalhes())
        det.append(Adw.Clamp(maximum_size=900, child=self.busca))
        self.caixa_detalhes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=12,
                                      margin_bottom=24, margin_start=18, margin_end=18)
        det.append(self._rolar(self.caixa_detalhes))
        self.pag_detalhes = self.vistas.add_titled_with_icon(det, 'detalhes', 'Todos os metadados',
                                                             'view-list-symbolic')

        img = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        filtros = Gtk.Box(spacing=8, margin_top=12, margin_start=18, margin_end=18, margin_bottom=6)
        self.busca_img = Gtk.SearchEntry(placeholder_text='Filtrar mídias', hexpand=True)
        self.tipo_img = Gtk.DropDown.new_from_strings(['Todas', 'Imagens', 'Vídeos', 'Áudios'])
        self.tipo_img.set_tooltip_text('Tipo de mídia')
        self.tipo_img.connect('notify::selected', lambda *_: self.grade.invalidate_filter())
        self.busca_img.connect('search-changed', lambda *_: self.grade.invalidate_filter())
        self.so_exif = Gtk.ToggleButton(label='Só com câmera ou GPS')
        self.so_exif.connect('toggled', lambda *_: self.grade.invalidate_filter())
        filtros.append(self.busca_img)
        filtros.append(self.tipo_img)
        filtros.append(self.so_exif)
        baixar_vis = Gtk.Button(icon_name='folder-download-symbolic', tooltip_text='Baixar as mídias mostradas')
        baixar_vis.connect('clicked', lambda *_: self.baixar(so_visiveis=True))
        filtros.append(baixar_vis)
        img.append(filtros)
        self.grade = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, max_children_per_line=8,
                                 min_children_per_line=2, row_spacing=6, column_spacing=6, valign=Gtk.Align.START,
                                 margin_start=12, margin_end=12, margin_bottom=12, activate_on_single_click=True)
        self.grade.set_filter_func(self._filtro_imagem)
        self.grade.connect('child-activated', lambda _g, filho: self._abrir_imagem(filho.dados))
        rol = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        rol.set_child(self.grade)
        img.append(rol)
        self.pag_imagens = self.vistas.add_titled_with_icon(img, 'imagens', 'Mídias', 'image-x-generic-symbolic')

        vista = Adw.ToolbarView()
        vista.add_top_bar(cab)
        vista.add_top_bar(self.barra_troca)
        self.toasts = Adw.ToastOverlay(child=self.pilha)
        vista.set_content(self.toasts)
        self.set_content(vista)

        # ---------- arrastar, colar e atalhos
        alvo = Gtk.DropTarget.new(GObject.TYPE_NONE, Gdk.DragAction.COPY)
        alvo.set_gtypes([Gdk.FileList, GObject.TYPE_STRING])
        alvo.connect('drop', self._soltar)
        self.add_controller(alvo)
        teclas = Gtk.EventControllerKey()
        teclas.connect('key-pressed', self._tecla)
        self.add_controller(teclas)

    # ------------------------------------------------------------ util
    def _rolar(self, filho):
        r = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        r.set_child(Adw.Clamp(maximum_size=900, child=filho))
        return r

    def toast(self, texto):
        self.toasts.add_toast(Adw.Toast(title=texto, timeout=3))

    def copiar(self, texto):
        self.get_clipboard().set(texto)
        self.toast('Copiado')

    def abrir_uri(self, uri):
        if uri.startswith('/'):
            Gtk.FileLauncher.new(Gio.File.new_for_path(uri)).launch(self, None, None)
        else:
            Gtk.UriLauncher.new(uri).launch(self, None, None)

    def _tecla(self, _c, tecla, _cod, estado):
        ctrl = estado & Gdk.ModifierType.CONTROL_MASK
        if ctrl and tecla in (Gdk.KEY_v, Gdk.KEY_V):
            self.colar()
            return True
        if ctrl and tecla in (Gdk.KEY_l, Gdk.KEY_L):
            self.entrada.grab_focus()
            return True
        if ctrl and tecla in (Gdk.KEY_o, Gdk.KEY_O):
            self.escolher_arquivo()
            return True
        if tecla == Gdk.KEY_BackSpace and self.historico and not self.entrada.has_focus() \
                and not self.busca.has_focus() and not self.busca_img.has_focus() or \
                (estado & Gdk.ModifierType.ALT_MASK and tecla == Gdk.KEY_Left and self.historico):
            self._voltar()
            return True
        return False

    # ------------------------------------------------------- entradas
    def _soltar(self, _alvo, valor, _x, _y):
        if isinstance(valor, Gdk.FileList):
            arquivos = valor.get_files()
            if arquivos:
                f = arquivos[0]
                self.analisar(f.get_path() or f.get_uri())
                return True
        elif isinstance(valor, str) and valor.strip():
            self.analisar(valor.strip().splitlines()[0])
            return True
        return False

    def colar(self):
        cb = self.get_clipboard()

        def texto_pronto(cb, res):
            try:
                t = cb.read_text_finish(res)
            except GLib.Error:
                t = None
            if t and t.strip():
                self.analisar(t.strip().splitlines()[0])
            else:
                self.toast('A área de transferência não tem arquivo nem endereço')

        def arquivos_prontos(cb, res):
            try:
                lista = cb.read_value_finish(res)
                arquivos = lista.get_files() if lista else []
            except GLib.Error:
                arquivos = []
            if arquivos:
                self.analisar(arquivos[0].get_path() or arquivos[0].get_uri())
            else:
                cb.read_text_async(None, texto_pronto)

        if cb.get_formats().contain_gtype(Gdk.FileList):
            cb.read_value_async(Gdk.FileList, GLib.PRIORITY_DEFAULT, None, arquivos_prontos)
        else:
            cb.read_text_async(None, texto_pronto)

    def escolher_arquivo(self, pasta=False):
        dlg = Gtk.FileDialog(title='Escolha uma pasta' if pasta else 'Escolha uma imagem, vídeo ou áudio')
        if not pasta:
            filtros = Gio.ListStore.new(Gtk.FileFilter)
            midia = Gtk.FileFilter(name='Imagens, vídeos e áudios')
            for m in ('image/*', 'video/*', 'audio/*', 'application/pdf'):
                midia.add_mime_type(m)
            todos = Gtk.FileFilter(name='Todos os arquivos')
            todos.add_pattern('*')
            filtros.append(midia)
            filtros.append(todos)
            dlg.set_filters(filtros)

        def pronto(d, res):
            try:
                f = d.select_folder_finish(res) if pasta else d.open_finish(res)
            except GLib.Error:
                return
            if f:
                self.analisar(f.get_path() or f.get_uri())
        (dlg.select_folder if pasta else dlg.open)(self, None, pronto)

    # -------------------------------------------------------- análise
    def analisar(self, alvo, empilhar=True, arquivo_de=None):
        alvo = (alvo or '').strip()
        if not alvo:
            return
        if empilhar and self.resultado:
            self.historico.append(self.resultado)
        self._vez += 1
        vez = self._vez
        self.entrada.set_text(arquivo_de or alvo)
        tipo, _ = metadados.classificar(alvo)
        self.carregando.set_description('Baixando a página, as imagens e consultando o domínio…'
                                        if tipo == 'url' else alvo)
        self.pilha.set_visible_child_name('carregando')
        self.barra_troca.set_visible(False)
        cfg = ler_config()

        def trabalho():
            try:
                if arquivo_de:
                    r = metadados.analisar_arquivo(alvo, origem_url=arquivo_de, originais=bool(cfg['originais']))
                else:
                    r = metadados.analisar(alvo, int(cfg['imagens']), int(cfg['imagens']) > 0, bool(cfg['whois']),
                                           bool(cfg['originais']))
            except Exception as e:  # o leitor já trata os erros comuns; isto é rede de segurança
                r = {'ok': False, 'erro': f'{type(e).__name__}: {e}', 'alvo': alvo}
            GLib.idle_add(self._chegou, vez, r)

        threading.Thread(target=trabalho, daemon=True).start()

    def _chegou(self, vez, r):
        if vez == self._vez:
            self.mostrar(r)
        return GLib.SOURCE_REMOVE

    def _voltar(self):
        if self.historico:
            self._vez += 1
            self.mostrar(self.historico.pop(), voltando=True)

    def _abrir_imagem(self, img):
        if metadados.tipo_de(img) != 'imagem' and img['url'].startswith('http'):
            # vídeo/áudio da página: só uma amostra foi baixada, então analisa o endereço
            self.analisar(img['url'])
        elif img.get('arquivoLocal') and os.path.exists(img['arquivoLocal']):
            if img['url'].startswith('http'):
                self.analisar(img['arquivoLocal'], arquivo_de=img['url'])
            else:
                self.analisar(img['arquivoLocal'])
        else:
            self.analisar(img['url'])

    # -------------------------------------------------------- desenho
    def mostrar(self, r, voltando=False):
        self.voltar.set_visible(bool(self.historico))
        if not r.get('ok'):
            self.resultado = None
            self.pag_erro.set_description(GLib.markup_escape_text(r.get('erro') or 'Erro desconhecido'))
            self.pilha.set_visible_child_name('erro')
            self.recarregar.set_visible(False)
            for nome in ('copiar-resumo', 'exportar', 'limpar', 'abrir-externo', 'baixar'):
                self.lookup_action(nome).set_enabled(False)
            return
        self.resultado = r
        self.entrada.set_text(r.get('alvo', ''))
        self.set_title(f"{r.get('titulo') or 'Resultado'} · Inspetor de Metadados")
        self.recarregar.set_visible(True)
        local = r.get('arquivoLocal') or ''
        self.lookup_action('copiar-resumo').set_enabled(True)
        self.lookup_action('exportar').set_enabled(True)
        self.lookup_action('abrir-externo').set_enabled(True)
        self.lookup_action('baixar').set_enabled(self._pode_baixar(r))
        self.lookup_action('limpar').set_enabled(bool(local) and str(r.get('mime', '')).startswith(('image/', 'video/', 'audio/')))
        self._desenhar_resumo(r)
        self._desenhar_detalhes(r)
        self._desenhar_imagens(r)
        self.pag_detalhes.set_visible(bool(r.get('secoes')))
        self.pag_detalhes.set_title('Detalhes da página' if r.get('tipo') == 'url' and r.get('imagens') else 'Todos os metadados')
        n = len(r.get('imagens') or [])
        self.pag_imagens.set_visible(n > 0)
        if r.get('tipo') == 'url':
            tipos = {metadados.tipo_de(i) for i in r.get('imagens') or []}
            self.pag_imagens.set_title(f'Imagens ({n})' if tipos <= {'imagem'} else f'Mídias ({n})')
        else:
            self.pag_imagens.set_title(f'Arquivos ({n})')
        self.barra_troca.set_visible(True)
        self.vistas.set_visible_child_name('imagens' if r.get('tipo') == 'pasta' else 'resumo')
        self.pilha.set_visible_child_name('resultado')

    def _desenhar_resumo(self, r):
        c = self.caixa_resumo
        limpar(c)
        topo = Gtk.Box(spacing=18)
        tex = textura(r.get('miniatura'), 520, 360)
        if tex:
            pic = Gtk.Picture(paintable=tex, can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN,
                              width_request=min(260, tex.get_width()), height_request=min(200, tex.get_height()),
                              valign=Gtk.Align.START, overflow=Gtk.Overflow.HIDDEN)
            pic.add_css_class('miniatura')
            pic.add_css_class('card')
            topo.append(pic)
        else:
            icone = {'url': 'web-browser-symbolic', 'pasta': 'folder-pictures-symbolic'}.get(
                r.get('tipo'), 'video-x-generic-symbolic' if str(r.get('mime', '')).startswith('video') else
                'audio-x-generic-symbolic' if str(r.get('mime', '')).startswith('audio') else 'image-x-generic-symbolic')
            topo.append(Gtk.Image(icon_name=icone, pixel_size=96, valign=Gtk.Align.START, css_classes=['dim-label']))
        textos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True, valign=Gtk.Align.CENTER)
        t = Gtk.Label(label=r.get('titulo') or '', xalign=0, wrap=True,
                      wrap_mode=Pango.WrapMode.WORD_CHAR)
        t.add_css_class('title-2')
        textos.append(t)
        if r.get('subtitulo'):
            s = Gtk.Label(label=r['subtitulo'], xalign=0, wrap=True, css_classes=['dim-label'])
            textos.append(s)
        a = Gtk.Label(label=r.get('alvo', ''), xalign=0, selectable=True, ellipsize=Pango.EllipsizeMode.MIDDLE,
                      css_classes=['caption', 'dim-label'])
        textos.append(a)
        botoes = Gtk.Box(spacing=8, margin_top=6)
        alvo = r.get('alvo', '')
        if r.get('tipo') == 'url' or alvo.startswith('http'):
            botoes.append(self._botao('Abrir no navegador', 'web-browser-symbolic', lambda: self.abrir_uri(alvo)))
        if r.get('arquivoLocal') and not alvo.startswith('http'):
            botoes.append(self._botao('Abrir', 'document-open-symbolic', lambda: self.abrir_uri(r['arquivoLocal'])))
            botoes.append(self._botao('Mostrar na pasta', 'folder-open-symbolic', lambda: self._mostrar_na_pasta(r['arquivoLocal'])))
        if self._pode_baixar(r):
            so_img = all(metadados.tipo_de(i) == 'imagem' for i in r.get('imagens') or [])
            rot = ('Baixar imagens' if so_img else 'Baixar todas as mídias') if r.get('imagens') else \
                'Baixar original' if r.get('original') else 'Baixar'
            botoes.append(self._botao(rot, 'folder-download-symbolic', self.baixar))
        if r.get('original'):
            o = r['original']
            botoes.append(self._botao('Ver original', 'zoom-in-symbolic',
                                      lambda: self.analisar(o['arquivoLocal'], arquivo_de=o['url']), 'suggested-action'))
        if r.get('gps'):
            g = r['gps']
            botoes.append(self._botao('Ver no mapa', 'mark-location-symbolic',
                                      lambda: self.abrir_uri(metadados.mapa(g['lat'], g['lon'])), 'suggested-action'))
        textos.append(botoes)
        topo.append(textos)
        c.append(topo)

        if r.get('alertas'):
            g = Adw.PreferencesGroup(title='Alertas')
            for al in r['alertas']:
                icone, classe = ICONE_ALERTA.get(al['nivel'], ICONE_ALERTA['info'])
                row = Adw.ActionRow(title=al['texto'], use_markup=False, title_lines=0)
                img = Gtk.Image(icon_name=icone)
                img.add_css_class(classe)
                row.add_prefix(img)
                g.add(row)
            c.append(g)

        g = Adw.PreferencesGroup(title='Resumo')
        for it in r.get('resumo', []):
            g.add(linha(it['rotulo'], it['valor'], it.get('link'), self.copiar, self.abrir_uri))
        c.append(g)
        if not r.get('ferramentas', {}).get('exiftool', True):
            c.append(Gtk.Label(label='Instale o exiftool para ver todos os metadados: '
                                     'sudo apt install libimage-exiftool-perl', wrap=True, css_classes=['dim-label']))

    def _botao(self, rotulo, icone, acao, classe=None):
        b = Gtk.Button(child=Adw.ButtonContent(label=rotulo, icon_name=icone))
        if classe:
            b.add_css_class(classe)
        b.connect('clicked', lambda *_: acao())
        return b

    def _mostrar_na_pasta(self, caminho):
        Gtk.FileLauncher.new(Gio.File.new_for_path(caminho)).open_containing_folder(self, None, None)

    def _desenhar_detalhes(self, r):
        c = self.caixa_detalhes
        limpar(c)
        self._grupos = []
        for sec in r.get('secoes', []):
            g = Adw.PreferencesGroup(title=GLib.markup_escape_text(f"{sec['titulo']} ({len(sec['itens'])})"))
            linhas = []
            for it in sec['itens']:
                row = linha(it['rotulo'], it['valor'], it.get('link'), self.copiar, self.abrir_uri)
                if len(it['valor']) > 600:
                    row.set_subtitle_lines(8)
                row.chave = f"{it['rotulo']} {it['valor']}".lower()
                g.add(row)
                linhas.append(row)
            c.append(g)
            self._grupos.append((g, linhas))
        if not r.get('secoes'):
            c.append(Adw.StatusPage(icon_name='view-list-symbolic', title='Sem metadados detalhados'))
        self.busca.set_text('')

    def _filtrar_detalhes(self):
        termo = self.busca.get_text().strip().lower()
        for g, linhas in getattr(self, '_grupos', []):
            visiveis = 0
            for row in linhas:
                v = not termo or termo in row.chave
                row.set_visible(v)
                visiveis += v
            g.set_visible(visiveis > 0)

    def _desenhar_imagens(self, r):
        self.grade.remove_all()
        self.busca_img.set_text('')
        self.so_exif.set_active(False)
        self.tipo_img.set_selected(0)
        tipos = {metadados.tipo_de(i) for i in r.get('imagens') or []}
        self.tipo_img.set_visible(len(tipos) > 1)
        pendentes = list(r.get('imagens') or [])
        for img in pendentes:
            self.grade.append(self._cartao(img))
        # miniaturas aos poucos, para a janela não travar
        filhos = []
        f = self.grade.get_first_child()
        while f:
            filhos.append(f)
            f = f.get_next_sibling()
        vez = self._vez

        def carregar():
            if vez != self._vez or not filhos:
                return GLib.SOURCE_REMOVE
            filho = filhos.pop(0)
            tex = textura(filho.dados.get('miniatura'), 360, 270)
            if tex:
                filho.figura.set_paintable(tex)
                filho.pilha_fig.set_visible_child_name('img')
            return GLib.SOURCE_CONTINUE
        GLib.idle_add(carregar)

    def _cartao(self, img):
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, halign=Gtk.Align.CENTER)
        caixa.add_css_class('cartao-imagem')
        pilha = Gtk.Stack(width_request=180, height_request=135)
        pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True, overflow=Gtk.Overflow.HIDDEN)
        pic.add_css_class('miniatura')
        tipo = metadados.tipo_de(img)
        icone = 'image-missing-symbolic' if img.get('erro') and tipo == 'imagem' else \
            {'video': 'video-x-generic-symbolic', 'audio': 'audio-x-generic-symbolic'}.get(tipo, 'image-x-generic-symbolic')
        pilha.add_named(Gtk.Image(icon_name=icone, pixel_size=48, css_classes=['dim-label']), 'icone')
        pilha.add_named(pic, 'img')
        # as clamps seguram o tamanho natural da foto: todos os cartões ficam com 180×135
        fixo = Adw.Clamp(maximum_size=180, tightening_threshold=180, child=Adw.Clamp(
            maximum_size=135, tightening_threshold=135, orientation=Gtk.Orientation.VERTICAL, child=pilha))
        sobre = Gtk.Overlay(child=fixo)
        selos = Gtk.Box(spacing=2, halign=Gtk.Align.END, valign=Gtk.Align.START, margin_top=4, margin_end=4)
        if img.get('gps'):
            selos.append(Gtk.Image(icon_name='mark-location-symbolic', css_classes=['selo-gps'],
                                   tooltip_text='Tem localização GPS'))
        if img.get('original'):
            selos.append(Gtk.Image(icon_name='zoom-in-symbolic', css_classes=['selo-original'],
                                   tooltip_text='Original encontrado no servidor'))
        if img.get('temCamera'):
            selos.append(Gtk.Image(icon_name='camera-photo-symbolic', css_classes=['selo-exif'],
                                   tooltip_text='Tem dados da câmera'))
        sobre.add_overlay(selos)
        if tipo != 'imagem':
            marca = Gtk.Box(spacing=4, halign=Gtk.Align.START, valign=Gtk.Align.END, margin_start=4, margin_bottom=4,
                            css_classes=['selo-midia'])
            marca.append(Gtk.Image(icon_name='media-playback-start-symbolic' if tipo == 'video' else 'audio-x-generic-symbolic'))
            dur = next((x['valor'] for x in img.get('resumo', []) if x.get('chave') == 'duracao'), '')
            if not dur and img.get('duracao'):
                s_ = int(img['duracao'])
                dur = f'{s_ // 3600}:{s_ % 3600 // 60:02d}:{s_ % 60:02d}' if s_ >= 3600 else f'{s_ // 60}:{s_ % 60:02d}'
            if dur:
                marca.append(Gtk.Label(label=dur.split(' (')[0]))
            if img.get('plataforma'):
                marca.append(Gtk.Label(label=img['plataforma']))
            sobre.add_overlay(marca)
        caixa.append(sobre)
        nome = Gtk.Label(label=img.get('titulo') or img['url'], ellipsize=Pango.EllipsizeMode.MIDDLE,
                         max_width_chars=20, width_chars=20, css_classes=['legenda'])
        caixa.append(nome)
        partes = []
        dim = next((x['valor'] for x in img.get('resumo', []) if x.get('chave') == 'dimensoes'), '')
        if dim:
            partes.append(dim.split(' (')[0])
        elif img.get('largura') and img.get('altura'):
            partes.append(f"{img['largura']} × {img['altura']}")
        partes.append(img.get('erro') or img.get('origem', ''))
        caixa.append(Gtk.Label(label=' · '.join(p for p in partes if p), ellipsize=Pango.EllipsizeMode.END,
                               max_width_chars=22, width_chars=20, css_classes=['legenda', 'dim-label']))
        dica = [img['url']] + ([img['alt']] if img.get('alt') else []) + \
            [f"{x['rotulo']}: {x['valor']}" for x in img.get('resumo', [])] + [a['texto'] for a in img.get('alertas', [])]
        caixa.set_tooltip_text('\n'.join(dica))
        filho = Gtk.FlowBoxChild(child=caixa)
        filho.dados = img
        filho.figura = pic
        filho.pilha_fig = pilha
        filho.chave = ' '.join([img['url'], img.get('alt', ''), img.get('origem', '')] +
                               [x['valor'] for x in img.get('resumo', [])]).lower()
        return filho

    def _filtro_imagem(self, filho):
        termo = self.busca_img.get_text().strip().lower()
        if termo and termo not in filho.chave:
            return False
        if self.so_exif.get_active() and not (filho.dados.get('gps') or filho.dados.get('temCamera')):
            return False
        escolha = (None, 'imagem', 'video', 'audio')[self.tipo_img.get_selected()]
        if escolha and metadados.tipo_de(filho.dados) != escolha:
            return False
        return True

    # --------------------------------------------------------- ações
    def copiar_resumo(self):
        r = self.resultado
        if not r:
            return
        linhas = [r.get('titulo', ''), r.get('alvo', ''), '']
        linhas += [f"{i['rotulo']}: {i['valor']}" for i in r.get('resumo', [])]
        if r.get('alertas'):
            linhas += ['', 'Alertas:'] + [f"- {a['texto']}" for a in r['alertas']]
        self.copiar('\n'.join(linhas))

    def exportar(self):
        r = self.resultado
        if not r:
            return
        base = os.path.splitext(os.path.basename(urllib.parse.urlsplit(r.get('alvo', '')).path.rstrip('/')))[0]
        dlg = Gtk.FileDialog(title='Exportar JSON', initial_name=f"{base or r.get('titulo') or 'metadados'}-metadados.json")

        def pronto(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                return
            with open(f.get_path(), 'w', encoding='utf-8') as arq:
                json.dump(r, arq, ensure_ascii=False, indent=2)
            self.toast('JSON exportado')
        dlg.save(self, None, pronto)

    def salvar_limpo(self):
        r = self.resultado
        if not r or not r.get('arquivoLocal'):
            return
        nome = os.path.basename(urllib.parse.unquote(urllib.parse.urlsplit(r['alvo']).path)) \
            if r['alvo'].startswith('http') else os.path.basename(r['arquivoLocal'])
        raiz, ext = os.path.splitext(nome)
        dlg = Gtk.FileDialog(title='Salvar cópia sem metadados', initial_name=f'{raiz}-sem-metadados{ext}')
        if not r['alvo'].startswith('http'):
            dlg.set_initial_folder(Gio.File.new_for_path(os.path.dirname(r['arquivoLocal'])))

        def pronto(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                return
            destino = f.get_path()

            def trabalho():
                try:
                    metadados.remover_metadados(r['arquivoLocal'], destino)
                    msg = 'Cópia sem metadados salva'
                    GLib.idle_add(lambda: (self.toast(msg), self.analisar(destino)) and False)
                except Exception as e:
                    GLib.idle_add(lambda: self.toast(f'Falhou: {e}') and False)
            threading.Thread(target=trabalho, daemon=True).start()
        dlg.save(self, None, pronto)

    def _pode_baixar(self, r):
        if not r or not str(r.get('alvo', '')).startswith('http'):
            return False
        return bool(r.get('imagens')) or str(r.get('mime', '')).startswith(('image/', 'video/', 'audio/'))

    def _visiveis(self):
        urls, f = set(), self.grade.get_first_child()
        while f:
            if self._filtro_imagem(f):
                urls.add(f.dados['url'])
            f = f.get_next_sibling()
        return urls

    def baixar(self, so_visiveis=False):
        """Página: escolhe a pasta e salva as imagens (originais quando houver). Imagem: salva o arquivo."""
        r = self.resultado
        if not self._pode_baixar(r):
            return
        downloads = metadados.pasta_downloads()
        os.makedirs(downloads, exist_ok=True)
        filtrado = so_visiveis or bool(self.busca_img.get_text().strip()) or self.so_exif.get_active() \
            or self.tipo_img.get_selected() > 0
        urls = self._visiveis() if r.get('imagens') and filtrado else None

        def concluir(res):
            n, orig = len(res['salvos']), res['originais']
            if n == 1 and not r.get('imagens'):
                msg = 'Original salvo' if orig else 'Arquivo salvo'
            else:
                pt = res.get('porTipo') or {}
                tipos = [f'{pt[k]} {nome}' for k, nome in (('imagem', 'imagem(ns)'), ('video', 'vídeo(s)'),
                                                            ('audio', 'áudio(s)')) if pt.get(k)]
                msg = (', '.join(tipos) if len(tipos) > 1 else f'{n} arquivo(s)') + ' salvos' + \
                    (f', {orig} original(is)' if orig else '')
            if res['erros']:
                msg += f" · {len(res['erros'])} falharam"
            t = Adw.Toast(title=msg, timeout=6, button_label='Abrir pasta')
            t.connect('button-clicked', lambda *_: self.abrir_uri(res['pasta']))
            self.toasts.add_toast(t)
            return False

        def rodar(pasta):
            self.toast('Baixando…')

            def trabalho():
                try:
                    res = metadados.baixar_imagens(r, pasta, True, urls)
                except Exception as e:
                    res = {'salvos': [], 'erros': [{'erro': str(e)}], 'originais': 0, 'pasta': pasta}
                GLib.idle_add(concluir, res)
            threading.Thread(target=trabalho, daemon=True).start()

        if r.get('imagens'):
            dlg = Gtk.FileDialog(title='Onde salvar as mídias', initial_folder=Gio.File.new_for_path(downloads))

            def pasta_escolhida(d, res):
                try:
                    f = d.select_folder_finish(res)
                except GLib.Error:
                    return
                rodar(os.path.join(f.get_path(), os.path.basename(metadados.pasta_para(r))))
            dlg.select_folder(self, None, pasta_escolhida)
        else:
            fonte = r.get('original') or r
            nome = metadados.nome_seguro(fonte.get('url') or r['alvo'], fonte.get('mime') or r.get('mime', ''))
            dlg = Gtk.FileDialog(title='Salvar', initial_name=nome, initial_folder=Gio.File.new_for_path(downloads))

            def arquivo_escolhido(d, res):
                try:
                    f = d.save_finish(res)
                except GLib.Error:
                    return
                destino = f.get_path()

                def trabalho():
                    try:
                        tmp = os.path.join(metadados.pasta_cache('baixados'), 'salvar-' + str(os.getpid()))
                        shutil.rmtree(tmp, ignore_errors=True)
                        res = metadados.baixar_imagens(r, tmp, True)
                        if res['salvos']:
                            shutil.move(os.path.join(tmp, res['salvos'][0]['arquivo']), destino)
                        shutil.rmtree(tmp, ignore_errors=True)
                        res['pasta'] = os.path.dirname(destino)
                    except Exception as e:
                        res = {'salvos': [], 'erros': [{'erro': str(e)}], 'originais': 0, 'pasta': os.path.dirname(destino)}
                    GLib.idle_add(concluir, res)
                threading.Thread(target=trabalho, daemon=True).start()
            dlg.save(self, None, arquivo_escolhido)

    def abrir_externo(self):
        r = self.resultado
        if r:
            self.abrir_uri(r['alvo'] if r['alvo'].startswith('http') or not r.get('arquivoLocal') else r['arquivoLocal'])

    def limpar_cache(self):
        shutil.rmtree(metadados.CACHE, ignore_errors=True)
        self.toast('Cache apagado')

    def preferencias(self):
        cfg = ler_config()
        jan = Adw.PreferencesWindow(transient_for=self, modal=True, title='Preferências', search_enabled=False,
                                    default_height=360)
        pag = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title='Páginas da web')
        spin = Adw.SpinRow(title='Imagens baixadas para ler os metadados',
                           subtitle='0 só lista as imagens, sem baixar',
                           adjustment=Gtk.Adjustment(lower=0, upper=200, step_increment=1, page_increment=10,
                                                     value=cfg['imagens']))
        sw = Adw.SwitchRow(title='Consultar o registro do domínio (RDAP/WHOIS)', active=cfg['whois'])
        g.add(spin)
        g.add(sw)
        orig = Adw.SwitchRow(title='Procurar a versão original das imagens no servidor',
                             subtitle='Sites reduzem as fotos e apagam o EXIF, mas o original costuma continuar lá',
                             active=cfg['originais'])
        g.add(orig)
        pag.add(g)
        jan.add(pag)

        def salvar(*_):
            gravar_config({'imagens': int(spin.get_value()), 'whois': sw.get_active(), 'originais': orig.get_active()})
        spin.connect('notify::value', salvar)
        sw.connect('notify::active', salvar)
        orig.connect('notify::active', salvar)
        jan.present()

    def sobre(self):
        kw = dict(application_name='Inspetor de Metadados', application_icon='image-x-generic',
                  version=metadados.VERSAO, developer_name='brenowiler',
                  website='https://github.com/brenowiler/inspetor-metadados',
                  comments='Lê os metadados (EXIF, XMP, IPTC, GPS, QuickTime…) de imagens, vídeos, pastas e '
                           'páginas da web. Usa o exiftool e o ffprobe.')
        if hasattr(Adw, 'AboutDialog'):
            Adw.AboutDialog(**kw).present(self)
        else:
            Adw.AboutWindow(transient_for=self, **kw).present()


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option('json', 0, GLib.OptionFlags.NONE, GLib.OptionArg.FILENAME,
                             'Mostra um resultado JSON já gerado pelo leitor', 'ARQUIVO')
        self.add_main_option('abrir', 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             'Abre o seletor de arquivos', None)
        self.add_main_option('colar', 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             'Analisa o que estiver na área de transferência', None)
        self.set_accels_for_action('win.abrir', ['<Ctrl>o'])
        self.set_accels_for_action('win.focar', ['<Ctrl>l'])
        self.set_accels_for_action('win.copiar-resumo', ['<Ctrl><Shift>c'])
        self.set_accels_for_action('win.exportar', ['<Ctrl>s'])
        self.set_accels_for_action('win.baixar', ['<Ctrl>d'])
        self.set_accels_for_action('window.close', ['<Ctrl>w'])

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_data(CSS, -1) if Gtk.get_minor_version() < 12 else css.load_from_bytes(GLib.Bytes.new(CSS))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def janela(self):
        w = self.get_active_window()
        if not w:
            w = Janela(self)
        w.present()
        return w

    def do_command_line(self, linha_cmd):
        opcoes = linha_cmd.get_options_dict().end().unpack()
        args = linha_cmd.get_arguments()[1:]
        w = self.janela()
        if opcoes.get('json'):
            caminho = opcoes['json']
            if isinstance(caminho, (list, bytes)):  # opção FILENAME chega como bytestring ('ay')
                caminho = bytes(caminho).rstrip(b'\0').decode('utf-8', 'surrogateescape')
            try:
                with open(os.path.join(linha_cmd.get_cwd() or '', caminho)) as f:
                    w.mostrar(json.load(f))
            except (OSError, ValueError) as e:
                w.mostrar({'ok': False, 'erro': f'Não abriu o resultado: {e}'})
        elif opcoes.get('abrir'):
            w.escolher_arquivo()
        elif opcoes.get('colar'):
            w.colar()
        elif args:
            alvo = args[0]
            tipo, valor = metadados.classificar(alvo)
            if tipo == 'caminho' and not os.path.isabs(valor) and linha_cmd.get_cwd():
                alvo = os.path.join(linha_cmd.get_cwd(), valor)
            w.analisar(alvo)
        return 0


def main():
    return App().run(sys.argv)


if __name__ == '__main__':
    sys.exit(main())
