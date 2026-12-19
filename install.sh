#!/usr/bin/env bash
# Inspetor de Metadados: app (GTK4/libadwaita) e extensão do GNOME Shell (46 a 49).
#
#   ./install.sh                 instala ou atualiza o app e a extensão
#   ./install.sh --sem-extensao  só o app (menu de aplicativos, "Abrir com", Nautilus)
#   ./install.sh --remove        remove tudo
#
# Rode como seu usuário, dentro da sessão do GNOME. Nada vai para fora do seu $HOME.
set -euo pipefail

UUID=inspetor-metadados@b1n
APP_ID=io.github.brenowiler.InspetorMetadados
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DADOS="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DADOS/inspetor-metadados"
EXT_DIR="$DADOS/gnome-shell/extensions/$UUID"
BIN="$HOME/.local/bin/inspetor-metadados"
DESKTOP="$DADOS/applications/$APP_ID.desktop"
SCRIPT_NAUTILUS="$DADOS/nautilus/scripts/Inspecionar metadados"

[[ $EUID -ne 0 ]] || { echo "Rode como seu usuário, não como root." >&2; exit 1; }

if [[ "${1:-}" == --remove ]]; then
    gnome-extensions disable "$UUID" 2>/dev/null || true
    [[ -f "$EXT_DIR/metadata.json" ]] && rm -r -- "${EXT_DIR:?}"
    [[ -f "$APP_DIR/inspetor.py" ]] && rm -r -- "${APP_DIR:?}"
    rm -f -- "$BIN" "$DESKTOP" "$SCRIPT_NAUTILUS"
    update-desktop-database "$DADOS/applications" 2>/dev/null || true
    echo "Inspetor de Metadados removido. O cache fica em ~/.cache/inspetor-metadados (pode apagar)."
    exit 0
fi

faltando=()
command -v python3 >/dev/null || faltando+=(python3)
python3 -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')" 2>/dev/null \
    || faltando+=(python3-gi gir1.2-adw-1)
command -v exiftool >/dev/null || faltando+=(libimage-exiftool-perl)
command -v glib-compile-schemas >/dev/null || faltando+=(libglib2.0-bin)
if ((${#faltando[@]})); then
    echo "Faltam pacotes. Instale com:" >&2
    echo "  sudo apt install ${faltando[*]} ffmpeg" >&2
    exit 1
fi
command -v ffprobe >/dev/null || echo "Aviso: sem o ffmpeg os vídeos não mostram codecs nem miniatura (sudo apt install ffmpeg)."
command -v yt-dlp >/dev/null || echo "Aviso: sem o yt-dlp os vídeos embutidos (YouTube, Vimeo…) não são lidos nem baixados (pipx install yt-dlp)."

# ---- app
mkdir -p "$APP_DIR" "$(dirname "$BIN")" "$(dirname "$DESKTOP")"
cp "$RAIZ/metadados.py" "$RAIZ/inspetor.py" "$APP_DIR/"
cat > "$BIN" <<SH
#!/bin/sh
exec python3 "$APP_DIR/inspetor.py" "\$@"
SH
chmod +x "$BIN"

MIMES="image/jpeg;image/png;image/gif;image/webp;image/tiff;image/heic;image/heif;image/avif;image/jxl;image/bmp;"
MIMES+="image/svg+xml;image/x-adobe-dng;image/x-canon-cr2;image/x-canon-cr3;image/x-nikon-nef;image/x-sony-arw;"
MIMES+="image/x-olympus-orf;image/x-panasonic-rw2;image/x-fuji-raf;image/vnd.adobe.photoshop;"
MIMES+="video/mp4;video/quicktime;video/x-matroska;video/webm;video/x-msvideo;video/3gpp;video/mp2t;video/x-m4v;"
MIMES+="audio/mpeg;audio/mp4;audio/flac;audio/ogg;audio/x-wav;application/pdf;inode/directory;"
cat > "$DESKTOP" <<DESK
[Desktop Entry]
Type=Application
Name=Inspetor de Metadados
GenericName=Visualizador de metadados
Comment=EXIF, GPS e outros metadados de imagens, vídeos, pastas e páginas da web
Exec=python3 "$APP_DIR/inspetor.py" %U
Icon=image-x-generic
Terminal=false
Categories=Graphics;Photography;Utility;GTK;
Keywords=exif;metadados;gps;xmp;iptc;foto;vídeo;url;privacidade;
MimeType=$MIMES
StartupNotify=true
DBusActivatable=false
X-GNOME-UsesNotifications=true
DESK
update-desktop-database "$DADOS/applications" 2>/dev/null || true

# Clique direito › Scripts › Inspecionar metadados, no Arquivos (Nautilus).
mkdir -p "$(dirname "$SCRIPT_NAUTILUS")"
cat > "$SCRIPT_NAUTILUS" <<SH
#!/bin/sh
alvo=\$(printf '%s' "\$NAUTILUS_SCRIPT_SELECTED_FILE_PATHS" | head -n 1)
[ -n "\$alvo" ] || alvo=\$(printf '%s' "\$NAUTILUS_SCRIPT_CURRENT_URI")
exec python3 "$APP_DIR/inspetor.py" "\$alvo"
SH
chmod +x "$SCRIPT_NAUTILUS"
echo "App instalado: procure \"Inspetor de Metadados\" nos aplicativos, use \"Abrir com\" ou rode inspetor-metadados."

[[ "${1:-}" == --sem-extensao ]] && exit 0

# ---- extensão
if ! command -v gnome-extensions >/dev/null; then
    echo "gnome-extensions não encontrado: a extensão da barra não foi instalada (o app funciona sem ela)."
    exit 0
fi
novo=1
[[ -f "$EXT_DIR/metadata.json" ]] && novo=0
mkdir -p "$EXT_DIR/schemas"
cp "$RAIZ/gnome/$UUID/"{metadata.json,extension.js,prefs.js,stylesheet.css} "$EXT_DIR/"
cp "$RAIZ/gnome/$UUID/schemas/"*.gschema.xml "$EXT_DIR/schemas/"
glib-compile-schemas "$EXT_DIR/schemas"
cp "$RAIZ/metadados.py" "$EXT_DIR/"
echo "Extensão copiada para ${EXT_DIR/#$HOME/\~}"

if gnome-extensions enable "$UUID" 2>/dev/null; then
    if [[ $novo -eq 1 && "${XDG_SESSION_TYPE:-}" == wayland ]]; then
        echo "Ligada. No Wayland o GNOME só carrega extensões novas no login: saia e entre de novo."
    else
        echo "Ligada. O ícone aparece no lado direito da barra superior."
    fi
else
    atual="$(gsettings get org.gnome.shell enabled-extensions 2>/dev/null || echo '@as []')"
    if [[ "$atual" != *"'$UUID'"* ]]; then
        novo_valor="$(python3 -I -c 'import ast,sys
s=sys.argv[1].strip()
s=s[3:].strip() if s.startswith("@as") else s
l=list(ast.literal_eval(s)) if s else []
l.append(sys.argv[2]); print(repr(l))' "$atual" "$UUID")"
        gsettings set org.gnome.shell enabled-extensions "$novo_valor"
    fi
    echo "Instalada. Saia e entre de novo na sessão para o GNOME carregar a extensão."
fi
echo "Preferências da extensão: gnome-extensions prefs $UUID"
