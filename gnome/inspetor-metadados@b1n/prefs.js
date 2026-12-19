// Preferências do Inspetor de Metadados (app Extensões › Inspetor de Metadados › engrenagem).
import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

export default class InspetorMetadadosPrefs extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const s = this.getSettings();
        const page = new Adw.PreferencesPage({title: 'Inspetor de Metadados', icon_name: 'image-x-generic-symbolic'});

        const painel = new Adw.PreferencesGroup({title: 'Painel'});
        const notificar = new Adw.SwitchRow({title: 'Notificar quando a análise terminar',
            subtitle: 'Só quando o painel está fechado (ex.: botão do meio ou atalho)'});
        s.bind('notificar', notificar, 'active', Gio.SettingsBindFlags.DEFAULT);
        painel.add(notificar);
        const hist = new Adw.SpinRow({title: 'Análises recentes guardadas',
            adjustment: new Gtk.Adjustment({lower: 0, upper: 30, step_increment: 1, page_increment: 5})});
        s.bind('tamanho-historico', hist, 'value', Gio.SettingsBindFlags.DEFAULT);
        painel.add(hist);
        const limpar = new Adw.ActionRow({title: 'Apagar o histórico'});
        const botao = new Gtk.Button({label: 'Apagar', valign: Gtk.Align.CENTER});
        botao.add_css_class('destructive-action');
        botao.connect('clicked', () => s.set_strv('historico', []));
        limpar.add_suffix(botao);
        painel.add(limpar);
        page.add(painel);

        const atalho = new Adw.PreferencesGroup({title: 'Atalho de teclado',
            description: 'Copie um arquivo no Arquivos ou um link e aperte o atalho para analisar.'});
        const entrada = new Adw.EntryRow({title: 'Atalho (ex.: <Super><Shift>i; vazio desliga)', show_apply_button: true});
        entrada.text = s.get_strv('atalho')[0] ?? '';
        entrada.connect('apply', () => {
            const t = entrada.text.trim();
            if (t && !Gtk.accelerator_parse(t)[0]) {
                entrada.add_css_class('error');
                return;
            }
            entrada.remove_css_class('error');
            s.set_strv('atalho', t ? [t] : []);
        });
        atalho.add(entrada);
        page.add(atalho);

        const app = new Adw.PreferencesGroup({title: 'Análise',
            description: 'Quantas imagens de uma página baixar e se consulta o registro do domínio: ' +
                'fica nas Preferências do app (as mesmas para o painel e o app).'});
        const abrir = new Adw.ActionRow({title: 'Abrir o app Inspetor de Metadados', activatable: true});
        abrir.add_suffix(new Gtk.Image({icon_name: 'go-next-symbolic'}));
        abrir.connect('activated', () => {
            const caminho = GLib.build_filenamev([GLib.get_user_data_dir(), 'inspetor-metadados', 'inspetor.py']);
            try {
                GLib.spawn_async(null, ['python3', caminho], null, GLib.SpawnFlags.SEARCH_PATH, null);
            } catch (e) {
                logError(e);
            }
        });
        app.add(abrir);
        page.add(app);

        window.add(page);
    }
}
