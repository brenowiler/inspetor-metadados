// Inspetor de Metadados para o GNOME Shell.
//
// Ícone na barra superior. Ao clicar abre um painel com um campo para colar
// um caminho, pasta ou URL; o leitor metadados.py roda em segundo plano e o
// painel mostra o resumo, os alertas de privacidade, as imagens achadas na
// página e o histórico. "Ver tudo" abre o app completo com o mesmo resultado.
//
// Mouse: esquerdo abre o painel, do meio analisa a área de transferência,
// direito abre o app. Atalho (padrão Super+Shift+I): analisa a área de
// transferência.
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const LIMITE_SEGUNDOS = 150;
const LARGURA_UTIL = 436;  // largura interna de .inspetor-conteudo
const MAX_RESUMO = 9;
const MAX_IMAGENS = 8;
const ICONES = {
    vermelho: 'dialog-error-symbolic',
    amarelo: 'dialog-warning-symbolic',
    info: 'dialog-information-symbolic',
};
const ICONE_BARRA = 'image-x-generic-symbolic';

function caixa(vertical, params = {}) {
    const b = new St.BoxLayout(params);
    if ('orientation' in b)
        b.orientation = vertical ? Clutter.Orientation.VERTICAL : Clutter.Orientation.HORIZONTAL;
    else
        b.vertical = vertical;
    return b;
}

function rotulo(text, style_class, params = {}) {
    const l = new St.Label({text: text ?? '', style_class, y_align: Clutter.ActorAlign.CENTER, ...params});
    l.clutter_text.ellipsize = 3;  // Pango.EllipsizeMode.END
    return l;
}

function quebrando(l) {
    l.clutter_text.line_wrap = true;
    l.clutter_text.ellipsize = 0;
    return l;
}

function fotinho(caminho, largura, altura, classe = 'inspetor-foto') {
    const w = new St.Widget({style_class: classe, y_align: Clutter.ActorAlign.CENTER,
        style: `width: ${largura}px; height: ${altura}px;`});
    if (caminho && GLib.file_test(caminho, GLib.FileTest.EXISTS)) {
        const url = GLib.filename_to_uri(caminho, null);
        w.style += ` background-image: url("${url}"); background-size: cover; background-position: center;`;
    } else {
        w.add_style_class_name('inspetor-foto-vazia');
    }
    return w;
}

// imagem, video ou audio (igual a tipo_de() do leitor)
function tipoMidia(i) {
    if (i.tipoMidia) return i.tipoMidia;
    const m = String(i.mime ?? '');
    return m.startsWith('video/') ? 'video' : m.startsWith('audio/') ? 'audio' : 'imagem';
}

// Converte o que veio da área de transferência (texto, URIs do Arquivos) num alvo.
function alvoDoTexto(texto) {
    let linhas = (texto ?? '').split(/\r?\n/).map(l => l.trim()).filter(l => l && !l.startsWith('#'));
    if (linhas[0] === 'x-special/nautilus-clipboard')
        linhas = linhas.slice(2);
    const primeira = linhas[0] ?? '';
    if (primeira.startsWith('file://')) {
        try {
            return GLib.filename_from_uri(primeira)[0];
        } catch (e) {
            return primeira;
        }
    }
    return primeira;
}

const Indicador = GObject.registerClass(
class Indicador extends PanelMenu.Button {
    _init(ext) {
        super._init(0.5, 'Inspetor de Metadados');
        this._ext = ext;
        this._settings = ext.getSettings();
        this._resultado = null;
        this._arquivoResultado = '';
        this._erro = '';
        this._alvo = '';
        this._consultando = false;

        this._icone = new St.Icon({icon_name: ICONE_BARRA, style_class: 'system-status-icon inspetor-icone'});
        this.add_child(this._icone);

        this.menu.box.add_style_class_name('inspetor-menu');
        // reactive (senão o tema apaga as cores), mas sem ativar nem fechar o menu ao clicar
        const item = new PopupMenu.PopupBaseMenuItem({reactive: true, activate: false, hover: false, can_focus: false,
            style_class: 'inspetor-item'});
        this._rolagem = new St.ScrollView({
            style_class: 'inspetor-rolagem',
            hscrollbar_policy: St.PolicyType.NEVER,
            vscrollbar_policy: St.PolicyType.AUTOMATIC,
            overlay_scrollbars: true,
            x_expand: true,
        });
        const tudo = caixa(true, {style_class: 'inspetor-conteudo', x_expand: true});

        // Campo de entrada fica fora do redesenho para não perder o foco.
        const linhaEntrada = caixa(false, {style_class: 'inspetor-entrada-linha', x_expand: true});
        this._entrada = new St.Entry({style_class: 'inspetor-entrada', hint_text: 'Caminho, pasta ou URL…',
            can_focus: true, x_expand: true});
        this._entrada.clutter_text.connect('activate', () => this.analisar(this._entrada.get_text()));
        linhaEntrada.add_child(this._entrada);
        linhaEntrada.add_child(this._botaoAcao('go-next-symbolic', 'Analisar',
            () => this.analisar(this._entrada.get_text())));
        linhaEntrada.add_child(this._botaoAcao('edit-paste-symbolic', 'Analisar a área de transferência',
            () => this.analisarAreaDeTransferencia()));
        linhaEntrada.add_child(this._botaoAcao('document-open-symbolic', 'Escolher um arquivo no app', () => {
            this._abrirApp(['--abrir']);
            this.menu.close();
        }));
        tudo.add_child(linhaEntrada);

        this._conteudo = caixa(true, {style_class: 'inspetor-corpo', x_expand: true});
        tudo.add_child(this._conteudo);
        this._rolagem.child = tudo;
        item.add_child(this._rolagem);
        this.menu.addMenuItem(item);

        this.menu.connect('open-state-changed', (_m, aberto) => {
            if (aberto) {
                this._ajustarAltura();
                this._desenhar();
                this._icone.remove_style_class_name('inspetor-alerta-vermelho');
                this._icone.remove_style_class_name('inspetor-alerta-amarelo');
                GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                    if (this.menu.isOpen) this._entrada.grab_key_focus();
                    return GLib.SOURCE_REMOVE;
                });
            }
        });

        this._settings.connectObject('changed', () => this._desenhar(), this);
        this._desenhar();
    }

    // ---------------------------------------------------------- mouse
    vfunc_event(event) {
        if (event.type() === Clutter.EventType.BUTTON_PRESS) {
            const b = event.get_button();
            if (b === Clutter.BUTTON_MIDDLE) {
                this.analisarAreaDeTransferencia();
                return Clutter.EVENT_STOP;
            }
            if (b === Clutter.BUTTON_SECONDARY) {
                this.abrirResultadoNoApp();
                return Clutter.EVENT_STOP;
            }
        }
        return super.vfunc_event(event);
    }

    // -------------------------------------------------------- entrada
    analisarAreaDeTransferencia() {
        St.Clipboard.get_default().get_text(St.ClipboardType.CLIPBOARD, (_c, texto) => {
            const alvo = alvoDoTexto(texto);
            if (alvo) {
                this.analisar(alvo);
            } else {
                this._erro = 'A área de transferência não tem arquivo nem endereço.';
                this._desenhar();
                if (!this.menu.isOpen) this.menu.open();
            }
        });
    }

    _configApp() {
        // Mesmas preferências do app (Menu › Preferências).
        const caminho = GLib.build_filenamev([GLib.get_user_config_dir(), 'inspetor-metadados', 'config.json']);
        try {
            const [, bytes] = GLib.file_get_contents(caminho);
            return {imagens: 24, whois: true, originais: true, ...JSON.parse(new TextDecoder().decode(bytes))};
        } catch (e) {
            return {imagens: 24, whois: true, originais: true};
        }
    }

    analisar(alvo, origem = '') {
        alvo = (alvo ?? '').trim().replace(/^['"]|['"]$/g, '');
        if (!alvo) return;
        if (alvo.startsWith('~')) alvo = GLib.get_home_dir() + alvo.slice(1);
        if (this._consultando) this._parar();
        this._alvo = origem || alvo;
        this._entrada.set_text(this._alvo);
        this._erro = '';
        const pasta = GLib.build_filenamev([GLib.get_user_cache_dir(), 'inspetor-metadados', 'resultados']);
        GLib.mkdir_with_parents(pasta, 0o700);
        const saida = GLib.build_filenamev([pasta,
            `${GLib.compute_checksum_for_string(GLib.ChecksumType.SHA1, this._alvo, -1).slice(0, 16)}.json`]);
        const cfg = this._configApp();
        const argv = ['python3', '-I', `${this._ext.path}/metadados.py`, alvo, '--saida', saida,
            '--imagens', String(Math.max(0, Math.min(200, Number(cfg.imagens) || 0)))];
        if (!cfg.imagens) argv.push('--sem-exif-imagens');
        if (!cfg.whois) argv.push('--sem-whois');
        if (cfg.originais === false) argv.push('--sem-originais');
        if (origem) argv.push('--origem', origem);
        let proc;
        try {
            proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
        } catch (e) {
            this._erro = 'Não foi possível executar o python3.';
            this._desenhar();
            return;
        }
        this._proc = proc;
        this._consultando = true;
        this._cancelar = new Gio.Cancellable();
        this._vigia = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, LIMITE_SEGUNDOS, () => {
            this._vigia = 0;
            this._erro = `A análise passou de ${LIMITE_SEGUNDOS} s e foi interrompida.`;
            proc.force_exit();
            return GLib.SOURCE_REMOVE;
        });
        this._desenhar();
        proc.communicate_utf8_async(null, this._cancelar, (p, res) => {
            let out = '', err = '';
            try {
                [, out, err] = p.communicate_utf8_finish(res);
            } catch (e) {
                if (e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED)) return;
                if (!this._erro) this._erro = e.message;
            }
            if (p !== this._proc) return;  // análise substituída por outra
            this._terminar(out ?? '', err ?? '', saida);
        });
    }

    _parar() {
        this._cancelar?.cancel();
        this._proc?.force_exit();
        if (this._vigia) GLib.source_remove(this._vigia);
        this._vigia = 0;
        this._proc = null;
        this._consultando = false;
    }

    _terminar(out, err, saida) {
        this._consultando = false;
        this._proc = null;
        if (this._vigia) GLib.source_remove(this._vigia);
        this._vigia = 0;
        let r = null;
        try {
            r = JSON.parse(out.trim());
        } catch (e) {
            if (!this._erro) {
                const ultima = err.trim().split('\n').pop();
                this._erro = 'O leitor terminou sem resposta' + (ultima ? `: ${ultima}` : '.');
            }
        }
        if (r && !r.ok) this._erro = r.erro || 'Não foi possível analisar.';
        if (r?.ok) {
            this._resultado = r;
            this._arquivoResultado = saida;
            this._guardarHistorico(r);
            const pior = (r.alertas ?? []).find(a => a.nivel === 'vermelho') ? 'vermelho'
                : (r.alertas ?? []).find(a => a.nivel === 'amarelo') ? 'amarelo' : '';
            if (!this.menu.isOpen) {
                if (pior) this._icone.add_style_class_name(`inspetor-alerta-${pior}`);
                if (this._settings.get_boolean('notificar')) this._notificar(r);
            }
        } else if (!this.menu.isOpen && this._settings.get_boolean('notificar')) {
            this._enviar('Não deu para analisar', this._erro, false);
        }
        this._desenhar();
    }

    _guardarHistorico(r) {
        const max = this._settings.get_int('tamanho-historico');
        const entrada = JSON.stringify({alvo: this._alvo, titulo: r.titulo ?? '', tipo: r.tipo ?? '',
            alerta: (r.alertas ?? []).some(a => a.nivel === 'vermelho')});
        const lista = this._settings.get_strv('historico').filter(h => {
            try {
                return JSON.parse(h).alvo !== this._alvo;
            } catch (e) {
                return false;
            }
        });
        lista.unshift(entrada);
        this._settings.set_strv('historico', lista.slice(0, Math.max(0, max)));
    }

    _historico() {
        const lista = [];
        for (const h of this._settings.get_strv('historico')) {
            try {
                lista.push(JSON.parse(h));
            } catch (e) {}
        }
        return lista;
    }

    // ----------------------------------------------------- notificações
    _fonteNotificacoes() {
        if (!this._fonte) {
            this._fonte = new MessageTray.Source({title: 'Inspetor de Metadados', iconName: ICONE_BARRA});
            this._fonte.connect('destroy', () => (this._fonte = null));
            Main.messageTray.add(this._fonte);
        }
        return this._fonte;
    }

    // Salva as imagens do último resultado em Downloads/Inspetor de Metadados/<site data>/,
    // trocando cada miniatura pelo original quando ele foi encontrado.
    _baixar() {
        if (this._baixando || !this._arquivoResultado) return;
        const argv = ['python3', '-I', `${this._ext.path}/metadados.py`, this._arquivoResultado, '--baixar'];
        let proc;
        try {
            proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
        } catch (e) {
            this._enviar('Não deu para baixar', 'Não foi possível executar o python3.', false);
            return;
        }
        this._baixando = proc;
        this._desenhar();
        proc.communicate_utf8_async(null, null, (p, res) => {
            let out = '';
            try {
                [, out] = p.communicate_utf8_finish(res);
            } catch (e) {}
            this._baixando = null;
            let r = null;
            try {
                r = JSON.parse(out.trim());
            } catch (e) {}
            if (!r?.salvos?.length) {
                this._enviar('Não deu para baixar', r?.erros?.[0]?.erro ?? r?.erro ?? 'O leitor não respondeu.', false);
            } else {
                const n = r.salvos.length;
                const pt = r.porTipo ?? {};
                const partes = [['imagem', 'imagem(ns)'], ['video', 'vídeo(s)'], ['audio', 'áudio(s)']]
                    .filter(([k]) => pt[k]).map(([k, nome]) => `${pt[k]} ${nome}`);
                let corpo = partes.length > 1 ? `${partes.join(', ')}.` : '';
                if (r.originais) corpo += ` ${r.originais} imagem(ns) trocada(s) pelo original do servidor.`;
                if (r.erros?.length) corpo += ` ${r.erros.length} falharam.`;
                const fonte = this._fonteNotificacoes();
                const notif = new MessageTray.Notification({source: fonte,
                    title: n === 1 ? `Salvo: ${r.salvos[0].arquivo}` : `${n} arquivos salvos`, body: corpo.trim()});
                notif.addAction('Abrir pasta', () => this._abrirUrl(r.pasta));
                notif.connect('activated', () => this._abrirUrl(r.pasta));
                fonte.addNotification(notif);
            }
            this._desenhar();
        });
    }

    _enviar(titulo, corpo, critica, comAcao = false, gicon = null) {
        const fonte = this._fonteNotificacoes();
        const params = {source: fonte, title: titulo, body: corpo ?? ''};
        if (gicon) params.gicon = gicon;
        const n = new MessageTray.Notification(params);
        n.urgency = critica ? MessageTray.Urgency.HIGH : MessageTray.Urgency.NORMAL;
        if (comAcao) {
            n.addAction('Ver tudo no app', () => this.abrirResultadoNoApp());
            n.connect('activated', () => this.menu.open());
        }
        fonte.addNotification(n);
    }

    _notificar(r) {
        const graves = (r.alertas ?? []).filter(a => a.nivel !== 'info').map(a => a.texto);
        const corpo = graves.length ? graves.join('\n')
            : (r.resumo ?? []).slice(0, 4).map(i => `${i.rotulo}: ${i.valor}`).join('\n');
        let gicon = null;
        if (r.miniatura && GLib.file_test(r.miniatura, GLib.FileTest.EXISTS))
            gicon = Gio.FileIcon.new(Gio.File.new_for_path(r.miniatura));
        this._enviar(r.titulo || 'Análise concluída', corpo, graves.length > 0 &&
            r.alertas.some(a => a.nivel === 'vermelho'), true, gicon);
    }

    // ------------------------------------------------------------- app
    _caminhoApp() {
        return GLib.build_filenamev([GLib.get_user_data_dir(), 'inspetor-metadados', 'inspetor.py']);
    }

    _abrirApp(args = []) {
        const app = this._caminhoApp();
        if (!GLib.file_test(app, GLib.FileTest.EXISTS)) {
            this._enviar('App não instalado', 'Rode o install.sh do Inspetor de Metadados de novo.', false);
            return;
        }
        const cmd = ['python3', app, ...args].map(a => GLib.shell_quote(a)).join(' ');
        try {
            const info = Gio.AppInfo.create_from_commandline(cmd, 'Inspetor de Metadados',
                Gio.AppInfoCreateFlags.SUPPORTS_STARTUP_NOTIFICATION);
            info.launch([], global.create_app_launch_context(0, -1));
        } catch (e) {
            logError(e, 'Inspetor de Metadados: não abriu o app');
        }
    }

    abrirResultadoNoApp() {
        this.menu.close();
        if (this._resultado && this._arquivoResultado && GLib.file_test(this._arquivoResultado, GLib.FileTest.EXISTS))
            this._abrirApp(['--json', this._arquivoResultado]);
        else
            this._abrirApp([]);
    }

    _abrirUrl(url) {
        try {
            const uri = url.startsWith('/') ? GLib.filename_to_uri(url, null) : url;
            Gio.AppInfo.launch_default_for_uri(uri, global.create_app_launch_context(0, -1));
        } catch (e) {
            logError(e, 'Inspetor de Metadados: não abriu o endereço');
        }
        this.menu.close();
    }

    _copiar(texto) {
        St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, texto);
        try {
            Main.osdWindowManager.show(-1, Gio.ThemedIcon.new('edit-copy-symbolic'), 'Copiado');
        } catch (e) {}
    }

    // ----------------------------------------------------------- painel
    _ajustarAltura() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (monitor)
            this._rolagem.style = `max-height: ${Math.round(monitor.height * 0.85 - Main.panel.height - 40)}px;`;
    }

    _botaoAcao(icone, dica, acao, sensivel = true) {
        const b = new St.Button({
            style_class: 'inspetor-acao',
            child: new St.Icon({icon_name: icone, style_class: 'inspetor-acao-icone'}),
            accessible_name: dica,
            can_focus: true,
            reactive: sensivel,
        });
        b.connect('clicked', acao);
        return b;
    }

    _botaoTexto(texto, icone, acao, destaque = false) {
        const conteudo = caixa(false, {style: 'spacing: 6px;'});
        conteudo.add_child(new St.Icon({icon_name: icone, style_class: 'inspetor-acao-icone'}));
        conteudo.add_child(rotulo(texto, ''));
        const b = new St.Button({style_class: destaque ? 'inspetor-botao destaque' : 'inspetor-botao',
            child: conteudo, can_focus: true});
        b.connect('clicked', acao);
        return b;
    }

    _cabecalhoSecao(texto) {
        const secao = caixa(true, {style_class: 'inspetor-secao-caixa', x_expand: true});
        secao.add_child(new St.Widget({style_class: 'inspetor-separador', x_expand: true}));
        secao.add_child(rotulo(texto, 'inspetor-secao'));
        this._conteudo.add_child(secao);
        const lista = caixa(true, {style_class: 'inspetor-lista', x_expand: true});
        this._conteudo.add_child(lista);
        return lista;
    }

    _desenhar() {
        if (!this._conteudo || !this.menu.isOpen && this._conteudo.get_n_children() > 0)
            return;
        this._conteudo.destroy_all_children();
        const c = this._conteudo;
        const r = this._resultado;

        if (this._consultando) {
            const l = caixa(false, {style_class: 'inspetor-estado'});
            l.add_child(new St.Icon({icon_name: 'content-loading-symbolic', style_class: 'inspetor-glifo'}));
            l.add_child(quebrando(rotulo(`Analisando ${this._alvo}…`, 'inspetor-legenda', {x_expand: true})));
            l.add_child(this._botaoAcao('process-stop-symbolic', 'Cancelar', () => {
                this._parar();
                this._desenhar();
            }));
            c.add_child(l);
        } else if (this._erro) {
            const l = caixa(false, {style_class: 'inspetor-estado'});
            l.add_child(new St.Icon({icon_name: ICONES.amarelo, style_class: 'inspetor-glifo inspetor-amarelo'}));
            l.add_child(quebrando(rotulo(this._erro, 'inspetor-legenda', {x_expand: true})));
            c.add_child(l);
        }

        if (r)
            this._desenharResultado(r);
        else if (!this._consultando && !this._erro)
            c.add_child(quebrando(rotulo('Cole um caminho ou endereço acima, copie um arquivo no Arquivos e use o ' +
                'botão de colar, ou clique com o botão do meio no ícone.', 'inspetor-legenda')));

        const hist = this._historico().filter(h => h.alvo !== this._alvo);
        if (hist.length) {
            const lista = this._cabecalhoSecao('RECENTES');
            for (const h of hist) {
                const l = caixa(false, {style_class: 'inspetor-linha', x_expand: true});
                const icone = h.tipo === 'url' ? 'web-browser-symbolic'
                    : h.tipo === 'pasta' ? 'folder-symbolic' : 'image-x-generic-symbolic';
                l.add_child(new St.Icon({icon_name: h.alerta ? ICONES.vermelho : icone,
                    style_class: h.alerta ? 'inspetor-glifo inspetor-vermelho' : 'inspetor-glifo'}));
                const textos = caixa(true, {x_expand: true});
                textos.add_child(rotulo(h.titulo || h.alvo, 'inspetor-linha-titulo'));
                textos.add_child(rotulo(h.alvo, 'inspetor-linha-sub'));
                l.add_child(textos);
                const b = new St.Button({style_class: 'inspetor-clicavel', child: l, x_expand: true, can_focus: true});
                b.connect('clicked', () => this.analisar(h.alvo));
                lista.add_child(b);
            }
            const limpar = new St.Button({style_class: 'inspetor-link', label: 'Limpar histórico',
                x_align: Clutter.ActorAlign.END, can_focus: true});
            limpar.connect('clicked', () => this._settings.set_strv('historico', []));
            lista.add_child(limpar);
        }
        c.add_child(rotulo('Meio: analisa a área de transferência · Direito: abre o app', 'inspetor-rodape',
            {x_align: Clutter.ActorAlign.CENTER}));
    }

    _desenharResultado(r) {
        const c = this._conteudo;
        // Cabeçalho: miniatura, título e ações.
        const cab = caixa(false, {style_class: 'inspetor-cabecalho', x_expand: true});
        if (r.miniatura)
            cab.add_child(fotinho(r.miniatura, 96, 72));
        else
            cab.add_child(new St.Icon({icon_name: r.tipo === 'url' ? 'web-browser-symbolic'
                : r.tipo === 'pasta' ? 'folder-pictures-symbolic' : ICONE_BARRA, style_class: 'inspetor-icone-grande'}));
        const textos = caixa(true, {y_align: Clutter.ActorAlign.CENTER, x_expand: true,
            style: `spacing: 2px; width: ${LARGURA_UTIL - 96 - 12}px;`});
        textos.add_child(quebrando(rotulo(r.titulo || r.alvo, 'inspetor-titulo')));
        if (r.subtitulo) textos.add_child(rotulo(r.subtitulo, 'inspetor-legenda'));
        const acoes = caixa(false, {style_class: 'inspetor-acoes'});
        acoes.add_child(this._botaoTexto('Ver tudo', 'view-reveal-symbolic', () => this.abrirResultadoNoApp(), true));
        if (r.gps) {
            const g = r.gps;
            acoes.add_child(this._botaoTexto('Mapa', 'mark-location-symbolic', () => this._abrirUrl(
                `https://www.openstreetmap.org/?mlat=${g.lat}&mlon=${g.lon}#map=17/${g.lat}/${g.lon}`)));
        }
        const alvo = r.alvo ?? '';
        acoes.add_child(this._botaoAcao(alvo.startsWith('http') ? 'web-browser-symbolic' : 'document-open-symbolic',
            'Abrir', () => this._abrirUrl(alvo.startsWith('http') || !r.arquivoLocal ? alvo : r.arquivoLocal)));
        const baixavel = alvo.startsWith('http') && ((r.imagens ?? []).length > 0 ||
            /^(image|video|audio)\//.test(r.mime ?? ''));
        if (baixavel) {
            acoes.add_child(this._botaoAcao('folder-download-symbolic',
                !r.imagens?.length ? 'Baixar'
                    : r.imagens.every(i => tipoMidia(i) === 'imagem') ? 'Baixar as imagens (originais quando houver)'
                        : 'Baixar todas as mídias (imagens, vídeos e áudios)',
                () => this._baixar(), !this._baixando));
        }
        acoes.add_child(this._botaoAcao('edit-copy-symbolic', 'Copiar resumo', () => {
            const linhas = [r.titulo, r.alvo, ''].concat((r.resumo ?? []).map(i => `${i.rotulo}: ${i.valor}`));
            if (r.alertas?.length) linhas.push('', 'Alertas:', ...r.alertas.map(a => `- ${a.texto}`));
            this._copiar(linhas.join('\n'));
        }));
        acoes.add_child(this._botaoAcao('view-refresh-symbolic', 'Analisar de novo', () => this.analisar(alvo),
            !this._consultando));
        textos.add_child(acoes);
        cab.add_child(textos);
        c.add_child(cab);

        // Alertas.
        if (r.alertas?.length) {
            const lista = this._cabecalhoSecao('ALERTAS');
            for (const a of r.alertas) {
                const l = caixa(false, {style_class: 'inspetor-linha', x_expand: true});
                l.add_child(new St.Icon({icon_name: ICONES[a.nivel] ?? ICONES.info,
                    style_class: `inspetor-glifo inspetor-${a.nivel}`, y_align: Clutter.ActorAlign.START}));
                l.add_child(quebrando(rotulo(a.texto, 'inspetor-alerta-texto',
                    {x_expand: true, style: `width: ${LARGURA_UTIL - 40}px;`})));
                lista.add_child(l);
            }
        }

        // Resumo: clique copia o valor.
        if (r.resumo?.length) {
            const lista = this._cabecalhoSecao('RESUMO');
            for (const i of r.resumo.slice(0, MAX_RESUMO)) {
                const l = caixa(false, {style_class: 'inspetor-linha', x_expand: true});
                l.add_child(rotulo(i.rotulo, 'inspetor-chave'));
                l.add_child(rotulo(i.valor, 'inspetor-valor', {x_expand: true}));
                const b = new St.Button({style_class: 'inspetor-clicavel', child: l, x_expand: true, can_focus: true,
                    accessible_name: `Copiar ${i.rotulo}`});
                b.connect('clicked', () => (i.link ? this._abrirUrl(i.link) : this._copiar(i.valor)));
                lista.add_child(b);
            }
            if (r.resumo.length > MAX_RESUMO)
                lista.add_child(rotulo(`+ ${r.resumo.length - MAX_RESUMO} itens no app`, 'inspetor-linha-sub'));
        }

        // Imagens da página ou da pasta.
        const imagens = (r.imagens ?? []).filter(i => i.miniatura || tipoMidia(i) !== 'imagem');
        const soImagens = (r.imagens ?? []).every(i => tipoMidia(i) === 'imagem');
        if (imagens.length) {
            const comGps = imagens.filter(i => i.gps).length;
            const titulo = r.tipo === 'pasta' ? 'ARQUIVOS' : soImagens ? 'IMAGENS' : 'MÍDIAS';
            const lista = this._cabecalhoSecao(`${titulo} · ${r.imagens.length}` +
                (comGps ? ` · ${comGps} COM GPS` : ''));
            // as com GPS ou câmera primeiro
            const peso = i => (i.gps ? 4 : 0) + (i.temCamera ? 2 : 0) + (i.original ? 1 : 0);
            const ordem = imagens.slice().sort((a, b) => peso(b) - peso(a));
            const grade = caixa(true, {style_class: 'inspetor-grade'});
            let fila = null;
            ordem.slice(0, MAX_IMAGENS).forEach((img, n) => {
                if (n % 4 === 0) {
                    fila = caixa(false, {style_class: 'inspetor-grade-fila'});
                    grade.add_child(fila);
                }
                const sobre = new St.Widget({layout_manager: new Clutter.BinLayout()});
                const tipo = tipoMidia(img);
                const foto = fotinho(img.miniatura, 102, 76);
                if (tipo !== 'imagem' && !img.miniatura) {
                    foto.layout_manager = new Clutter.BinLayout();
                    foto.add_child(new St.Icon({icon_name: tipo === 'video' ? 'video-x-generic-symbolic' : 'audio-x-generic-symbolic',
                        style_class: 'inspetor-midia-icone', x_expand: true, y_expand: true,
                        x_align: Clutter.ActorAlign.CENTER, y_align: Clutter.ActorAlign.CENTER}));
                }
                sobre.add_child(foto);
                if (tipo !== 'imagem') {
                    sobre.add_child(new St.Icon({icon_name: tipo === 'video' ? 'media-playback-start-symbolic' : 'audio-x-generic-symbolic',
                        style_class: 'inspetor-selo inspetor-selo-midia', x_expand: true, y_expand: true,
                        x_align: Clutter.ActorAlign.START, y_align: Clutter.ActorAlign.END}));
                }
                const selos = caixa(false, {x_expand: true, y_expand: true,
                    x_align: Clutter.ActorAlign.END, y_align: Clutter.ActorAlign.START});
                if (img.original)
                    selos.add_child(new St.Icon({icon_name: 'zoom-in-symbolic', style_class: 'inspetor-selo inspetor-info'}));
                if (img.gps || img.temCamera) {
                    selos.add_child(new St.Icon({icon_name: img.gps ? 'mark-location-symbolic' : 'camera-photo-symbolic',
                        style_class: img.gps ? 'inspetor-selo inspetor-vermelho' : 'inspetor-selo inspetor-amarelo'}));
                }
                sobre.add_child(selos);
                const b = new St.Button({style_class: 'inspetor-miniatura', child: sobre, can_focus: true,
                    accessible_name: img.titulo || img.url});
                b.connect('clicked', () => {
                    // de vídeo e áudio só há uma amostra: analisa o endereço
                    if (tipo !== 'imagem' && img.url.startsWith('http'))
                        this.analisar(img.url);
                    else if (img.arquivoLocal && img.url.startsWith('http'))
                        this.analisar(img.arquivoLocal, img.url);
                    else
                        this.analisar(img.arquivoLocal || img.url);
                });
                fila.add_child(b);
            });
            lista.add_child(grade);
            if (r.imagens.length > MAX_IMAGENS)
                lista.add_child(rotulo(`Todas as ${soImagens ? 'imagens' : 'mídias'} no app (Ver tudo)`, 'inspetor-linha-sub'));
        }
    }

    destroy() {
        this._parar();
        this._baixando?.force_exit();
        this._settings.disconnectObject(this);
        this._fonte?.destroy();
        super.destroy();
    }
});

export default class InspetorMetadados extends Extension {
    enable() {
        this._indicador = new Indicador(this);
        Main.panel.addToStatusArea(this.uuid, this._indicador, 1, 'right');
        Main.wm.addKeybinding('atalho', this.getSettings(), Meta.KeyBindingFlags.NONE,
            Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW, () => {
                this._indicador?.analisarAreaDeTransferencia();
                this._indicador?.menu.open();
            });
    }

    disable() {
        Main.wm.removeKeybinding('atalho');
        this._indicador?.destroy();
        this._indicador = null;
    }
}
