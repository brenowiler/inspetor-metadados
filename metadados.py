#!/usr/bin/env python3
"""Leitor do Inspetor de Metadados.

Analisa um arquivo de imagem, vídeo ou áudio, uma pasta ou uma URL e
imprime um JSON com o resumo, os alertas de privacidade, todas as seções de
metadados e, para páginas e pastas, as imagens encontradas.

    python3 metadados.py FOTO.jpg
    python3 metadados.py https://exemplo.com.br/noticia
    python3 metadados.py ~/Imagens/viagem --imagens 50

Só usa a biblioteca padrão. Os metadados vêm do exiftool (pacote
libimage-exiftool-perl) e, para vídeo e áudio, também do ffprobe (ffmpeg).
Sem o exiftool o leitor ainda devolve o básico do arquivo e avisa.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import html.parser
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

VERSAO = '1.0.0'
AGENTE = f'Mozilla/5.0 (X11; Linux x86_64) InspetorMetadados/{VERSAO} (+https://github.com/brenowiler/inspetor-metadados)'
LIMITE_HTML = 5 * 1024 * 1024
LIMITE_IMAGEM = 25 * 1024 * 1024
LIMITE_ORIGINAL = 60 * 1024 * 1024
LIMITE_AMOSTRA = 8 * 1024 * 1024        # começo de vídeos e áudios, para ler os metadados
LIMITE_MIDIA = 4 * 1024 ** 3            # download de um vídeo ou áudio
EXT_VIDEO = r'(?:mp4|m4v|mov|webm|mkv|avi|ogv|3gp|ts|m2ts|flv|wmv)'
EXT_AUDIO = r'(?:mp3|m4a|aac|ogg|oga|opus|wav|flac|wma|weba)'
EMBEDS = [  # (padrão do iframe, nome, tipo, como montar a página do vídeo)
    (r'(?:youtube(?:-nocookie)?\.com/embed/|youtu\.be/)([\w-]{6,})', 'YouTube', 'video',
     'https://www.youtube.com/watch?v={}'),
    (r'player\.vimeo\.com/video/(\d+)', 'Vimeo', 'video', 'https://vimeo.com/{}'),
    (r'dailymotion\.com/embed/video/(\w+)', 'Dailymotion', 'video', 'https://www.dailymotion.com/video/{}'),
    (r'(?:player\.)?twitch\.tv/\?.*video=v?(\d+)', 'Twitch', 'video', 'https://www.twitch.tv/videos/{}'),
    (r'w\.soundcloud\.com/player/\?url=([^&]+)', 'SoundCloud', 'audio', '{}'),
    (r'open\.spotify\.com/embed/(episode|track)/(\w+)', 'Spotify', 'audio', None),
    (r'(?:www\.)?instagram\.com/(?:p|reel)/([\w-]+)/embed', 'Instagram', 'video', 'https://www.instagram.com/p/{}/'),
    (r'(?:www\.)?facebook\.com/plugins/video\.php\?.*href=([^&]+)', 'Facebook', 'video', '{}'),
    (r'(?:www\.)?tiktok\.com/embed(?:/v2)?/(\d+)', 'TikTok', 'video', 'https://www.tiktok.com/embed/v2/{}'),
]
TEMPO_REDE = 20
CACHE = os.path.join(os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'inspetor-metadados')

EXT_MIDIA = {
    '.jpg', '.jpeg', '.jpe', '.png', '.gif', '.webp', '.bmp', '.tif', '.tiff', '.heic', '.heif', '.avif',
    '.jxl', '.svg', '.ico', '.psd', '.dng', '.cr2', '.cr3', '.nef', '.arw', '.orf', '.rw2', '.raf', '.pef',
    '.srw', '.mp4', '.m4v', '.mov', '.mkv', '.webm', '.avi', '.3gp', '.mts', '.m2ts', '.wmv', '.flv',
    '.mp3', '.m4a', '.flac', '.ogg', '.opus', '.wav', '.aac', '.wma', '.pdf',
}
# Formatos que o GTK costuma mostrar direto; os outros ganham miniatura.
MOSTRAVEIS = {'image/jpeg', 'image/png', 'image/gif', 'image/webp', 'image/bmp', 'image/svg+xml',
              'image/x-icon', 'image/vnd.microsoft.icon', 'image/tiff'}
EDITORES = ['Photoshop', 'Lightroom', 'GIMP', 'Snapseed', 'Canva', 'Affinity', 'Pixelmator', 'PicsArt',
            'Paint.NET', 'Krita', 'darktable', 'RawTherapee', 'Luminar', 'Capture One', 'Inkscape',
            'VSCO', 'Facetune', 'Meitu', 'Premiere', 'Final Cut', 'DaVinci', 'CapCut', 'iMovie',
            'Kdenlive', 'Shotcut', 'HandBrake', 'Midjourney', 'DALL', 'Stable Diffusion', 'Firefly']
SECOES = {
    'File': 'Arquivo', 'EXIF': 'EXIF', 'MakerNotes': 'Dados do fabricante (MakerNotes)', 'XMP': 'XMP',
    'IPTC': 'IPTC', 'ICC_Profile': 'Perfil de cor (ICC)', 'Composite': 'Calculados pelo exiftool',
    'QuickTime': 'QuickTime / MP4', 'Matroska': 'Matroska / WebM', 'RIFF': 'RIFF (AVI/WAV/WebP)',
    'JFIF': 'JFIF', 'PNG': 'PNG', 'GIF': 'GIF', 'Photoshop': 'Photoshop', 'APP14': 'Adobe (APP14)',
    'MPF': 'Imagens múltiplas (MPF)', 'ID3': 'ID3 (áudio)', 'Vorbis': 'Vorbis (áudio)', 'FLAC': 'FLAC',
    'PDF': 'PDF', 'JUMBF': 'Credenciais de conteúdo (C2PA)', 'C2PA': 'Credenciais de conteúdo (C2PA)',
}


# ------------------------------------------------------------------ util
def tem(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def tamanho_legivel(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ''
    for un in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or un == 'TB':
            return f'{n:.0f} {un}' if un == 'B' else f'{n:.1f} {un}'.replace('.', ',')
        n /= 1024
    return ''


def texto(v) -> str:
    if isinstance(v, list):
        return ', '.join(texto(x) for x in v)
    if isinstance(v, dict):
        return ', '.join(f'{k}: {texto(x)}' for k, x in v.items())
    if isinstance(v, float):
        return f'{v:g}'
    return str(v)


def item(rotulo, valor, link=None, chave=None):
    d = {'rotulo': rotulo, 'valor': texto(valor)}
    if link:
        d['link'] = link
    if chave:
        d['chave'] = chave
    return d


def alerta(nivel, msg):
    return {'nivel': nivel, 'texto': msg}


def mapa(lat, lon) -> str:
    return f'https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map=17/{lat:.6f}/{lon:.6f}'


def pasta_cache(nome) -> str:
    p = os.path.join(CACHE, nome)
    os.makedirs(p, exist_ok=True)
    return p


def limpar_cache(dias=2):
    limite = time.time() - dias * 86400
    for sub in ('baixados', 'miniaturas', 'resultados'):
        p = os.path.join(CACHE, sub)
        if not os.path.isdir(p):
            continue
        for nome in os.listdir(p):
            f = os.path.join(p, nome)
            try:
                if os.path.getmtime(f) < limite:
                    os.remove(f)
            except OSError:
                pass


def sha256(caminho, limite=4 * 1024 ** 3):
    if os.path.getsize(caminho) > limite:
        return ''
    h = hashlib.sha256()
    with open(caminho, 'rb') as f:
        for bloco in iter(lambda: f.read(1 << 20), b''):
            h.update(bloco)
    return h.hexdigest()


# --------------------------------------------------------------- exiftool
def exiftool(caminhos: list[str]) -> list[dict]:
    """Roda o exiftool uma vez para vários arquivos (chaves Grupo0:Grupo1:Tag)."""
    if not caminhos or not tem('exiftool'):
        return [{} for _ in caminhos]
    cmd = ['exiftool', '-j', '-a', '-G0:1', '-c', '%+.6f', '-api', 'LargeFileSupport=1',
           '-charset', 'filename=utf8', '--']
    try:
        r = subprocess.run(cmd + caminhos, capture_output=True, timeout=120)
        dados = json.loads(r.stdout.decode('utf-8', 'replace') or '[]')
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return [{} for _ in caminhos]
    por_arquivo = {}
    for d in dados:
        por_arquivo[d.get('SourceFile')] = d
    return [por_arquivo.get(c, {}) for c in caminhos]


class Tags:
    """Busca tags no JSON do exiftool sem depender do grupo."""

    def __init__(self, dados: dict):
        self.d = dados
        self.por_nome: dict[str, list] = {}
        for k, v in dados.items():
            self.por_nome.setdefault(k.rsplit(':', 1)[-1], []).append((k, v))

    def get(self, *nomes, grupo=None):
        for n in nomes:
            for k, v in self.por_nome.get(n, []):
                if grupo and not k.startswith(grupo):
                    continue
                if v not in (None, '', '0000:00:00 00:00:00'):
                    return v
        return None

    def todas(self, nome):
        return [v for _, v in self.por_nome.get(nome, [])]

    def grupos0(self):
        return {k.split(':', 1)[0] for k in self.d if ':' in k}


def num(v):
    if v is None:
        return None
    try:
        return float(str(v).replace(',', '.').split()[0])
    except (ValueError, IndexError):
        return None


def gps_de(t: Tags, ff_tags: dict | None = None):
    lat, lon = num(t.get('GPSLatitude', grupo='Composite')), num(t.get('GPSLongitude', grupo='Composite'))
    if lat is None or lon is None:
        lat, lon = num(t.get('GPSLatitude')), num(t.get('GPSLongitude'))
    if lat is None or lon is None:
        for bruto in (t.get('GPSCoordinates', 'GPSPosition'), (ff_tags or {}).get('location'),
                      (ff_tags or {}).get('com.apple.quicktime.location.ISO6709')):
            if not bruto:
                continue
            m = re.match(r'\s*([+-]?\d+(?:\.\d+)?)[,\s]*([+-]\d+(?:\.\d+)?|[+-]?\d+(?:\.\d+)?)', str(bruto))
            if m:
                lat, lon = float(m.group(1)), float(m.group(2))
                break
    if lat is None or lon is None or (lat == 0 and lon == 0) or abs(lat) > 90 or abs(lon) > 180:
        return None
    alt = num(t.get('GPSAltitude'))
    return {'lat': lat, 'lon': lon, 'alt': alt}


# ---------------------------------------------------------------- ffprobe
def ffprobe(caminho):
    if not tem('ffprobe'):
        return None
    try:
        r = subprocess.run(['ffprobe', '-v', 'error', '-print_format', 'json', '-show_format',
                            '-show_streams', '--', caminho], capture_output=True, timeout=60)
        return json.loads(r.stdout.decode('utf-8', 'replace') or 'null')
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None


def descrever_fluxo(s):
    tipo = s.get('codec_type', '?')
    partes = [s.get('codec_long_name') or s.get('codec_name') or '?']
    if s.get('profile'):
        partes[0] += f" ({s['profile']})"
    if tipo == 'video':
        if s.get('width'):
            partes.append(f"{s['width']}×{s['height']}")
        fr = s.get('avg_frame_rate') or s.get('r_frame_rate') or ''
        if '/' in fr:
            a, b = fr.split('/')
            if float(b or 0):
                partes.append(f'{float(a) / float(b):.3g} fps')
        if s.get('pix_fmt'):
            partes.append(s['pix_fmt'])
    elif tipo == 'audio':
        if s.get('sample_rate'):
            partes.append(f"{int(s['sample_rate']) / 1000:g} kHz")
        canais = {1: 'mono', 2: 'estéreo'}.get(s.get('channels'), f"{s.get('channels')} canais")
        partes.append(s.get('channel_layout') or canais)
    if s.get('bit_rate'):
        partes.append(f"{int(s['bit_rate']) / 1000:.0f} kb/s")
    if (s.get('tags') or {}).get('language') not in (None, 'und'):
        partes.append(f"idioma {s['tags']['language']}")
    nome = {'video': 'Vídeo', 'audio': 'Áudio', 'subtitle': 'Legenda', 'data': 'Dados'}.get(tipo, tipo)
    return f"{nome} #{s.get('index', 0)}", ' · '.join(partes)


def miniatura_video(caminho, duracao):
    if not tem('ffmpeg'):
        return ''
    destino = os.path.join(pasta_cache('miniaturas'), hashlib.sha1(caminho.encode()).hexdigest()[:20] + '.jpg')
    if os.path.exists(destino) and os.path.getmtime(destino) >= os.path.getmtime(caminho):
        return destino
    pos = '0' if not duracao else f'{min(1.0, duracao / 2):.2f}'
    try:
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', pos, '-i', caminho, '-frames:v', '1',
                        '-vf', 'scale=640:-2', destino], capture_output=True, timeout=60)
    except (subprocess.TimeoutExpired, OSError):
        return ''
    return destino if os.path.exists(destino) else ''


def miniatura_embutida(caminho):
    """Extrai a prévia JPEG embutida (RAW, HEIC, PSD...) para o app mostrar."""
    if not tem('exiftool'):
        return ''
    destino = os.path.join(pasta_cache('miniaturas'), hashlib.sha1(caminho.encode()).hexdigest()[:20] + '-p.jpg')
    if os.path.exists(destino) and os.path.getmtime(destino) >= os.path.getmtime(caminho):
        return destino
    for tag in ('-JpgFromRaw', '-PreviewImage', '-ThumbnailImage'):
        try:
            r = subprocess.run(['exiftool', '-b', tag, '--', caminho], capture_output=True, timeout=60)
        except (subprocess.TimeoutExpired, OSError):
            return ''
        if len(r.stdout) > 512 and r.stdout[:2] == b'\xff\xd8':
            with open(destino, 'wb') as f:
                f.write(r.stdout)
            return destino
    return ''


# ------------------------------------------------------- análise de mídia
def resumo_midia(t: Tags, caminho: str, ff=None, completo=True):
    """Devolve (resumo, alertas, gps) a partir das tags do exiftool."""
    resumo, alertas = [], []
    mime = t.get('MIMEType') or mimetypes.guess_type(caminho)[0] or 'application/octet-stream'
    tipo_arq = t.get('FileType')
    resumo.append(item('Tipo', f'{tipo_arq} · {mime}' if tipo_arq else mime, chave='tipo'))
    larg = t.get('ImageWidth', grupo='File') or t.get('ImageWidth')
    alt = t.get('ImageHeight', grupo='File') or t.get('ImageHeight')
    tam = t.get('ImageSize')
    if tam or (larg and alt):
        dim = str(tam or f'{larg}x{alt}').replace('x', ' × ')
        mp = num(t.get('Megapixels'))
        resumo.append(item('Dimensões', dim + (f' ({mp:.1f} MP)'.replace('.', ',') if mp and mp >= 0.1 else ''),
                           chave='dimensoes'))
    dur = t.get('Duration')
    if dur and not mime.startswith('image/'):
        resumo.append(item('Duração', dur, chave='duracao'))
    if ff:
        for s in ff.get('streams', [])[:4]:
            nome, desc = descrever_fluxo(s)
            resumo.append(item(nome, desc))
    tam_arq = t.get('FileSize') or (tamanho_legivel(os.path.getsize(caminho)) if os.path.exists(caminho) else None)
    if tam_arq:
        resumo.append(item('Tamanho', tam_arq, chave='tamanho'))

    make, model = t.get('Make'), t.get('Model')
    if make or model:
        cam = str(model or '')
        if make and not cam.lower().startswith(str(make).split()[0].lower()):
            cam = f'{make} {cam}'.strip()
        resumo.append(item('Câmera / aparelho', cam, chave='camera'))
    lente = t.get('LensID', 'LensModel', 'Lens', 'LensInfo')
    if lente:
        resumo.append(item('Lente', lente, chave='lente'))
    exp = []
    if t.get('ExposureTime'):
        exp.append(f"{t.get('ExposureTime')} s")
    if t.get('FNumber'):
        exp.append(f"f/{t.get('FNumber')}")
    if t.get('ISO'):
        exp.append(f"ISO {t.get('ISO')}")
    if t.get('FocalLength'):
        exp.append(str(t.get('FocalLength')))
    if exp:
        resumo.append(item('Exposição', ' · '.join(exp), chave='exposicao'))
    if t.get('Flash') and completo:
        resumo.append(item('Flash', t.get('Flash')))

    captura = t.get('DateTimeOriginal', 'SubSecDateTimeOriginal', 'CreateDate', 'MediaCreateDate',
                    'TrackCreateDate', 'DateCreated', 'CreationDate', 'DateTimeDigitized')
    if not captura and ff:
        captura = (ff.get('format', {}).get('tags') or {}).get('creation_time')
    if captura:
        fuso = t.get('OffsetTimeOriginal', 'OffsetTime')
        resumo.append(item('Data de captura', f'{captura}{" (UTC" + str(fuso) + ")" if fuso else ""}', chave='captura'))
    mod_exif = t.get('ModifyDate', grupo='EXIF')
    if completo and t.get('FileModifyDate'):
        resumo.append(item('Modificado no disco', t.get('FileModifyDate'), chave='modificado'))

    ff_tags = (ff or {}).get('format', {}).get('tags') or {}
    gps = gps_de(t, ff_tags)
    if gps:
        coord = f"{gps['lat']:.6f}, {gps['lon']:.6f}"
        if gps.get('alt') is not None:
            coord += f" · {gps['alt']:.0f} m"
        resumo.append(item('Localização (GPS)', coord, link=mapa(gps['lat'], gps['lon']), chave='gps'))
        alertas.append(alerta('vermelho', 'Contém a localização GPS de onde foi feito. '
                                          'Quem receber o arquivo vê esse lugar no mapa.'))

    software = t.get('Software', 'CreatorTool', 'HistorySoftwareAgent', 'Encoder', 'EncodingTool',
                     'ProcessingSoftware', 'WriterApp') or ff_tags.get('encoder')
    if software:
        resumo.append(item('Software', software, chave='software'))
    autor = t.get('Artist', 'Creator', 'By-line', 'Author', 'OwnerName', 'CameraOwnerName')
    if autor:
        resumo.append(item('Autor', autor, chave='autor'))
    direitos = t.get('Copyright', 'Rights', 'CopyrightNotice')
    if direitos:
        resumo.append(item('Direitos', direitos, chave='direitos'))
    titulo = t.get('Title', 'ObjectName', 'Headline') or ff_tags.get('title')
    if titulo:
        resumo.append(item('Título', titulo, chave='titulo'))
    desc = t.get('ImageDescription', 'Description', 'Caption-Abstract', 'UserComment', 'Comment') or ff_tags.get('comment')
    if desc and str(desc).strip() and completo:
        resumo.append(item('Descrição', str(desc).strip()[:400], chave='descricao'))
    if completo:
        for rot, nomes in (('Orientação', ('Orientation',)), ('Espaço de cor', ('ProfileDescription', 'ColorSpace')),
                           ('Profundidade de cor', ('BitsPerSample', 'BitDepth'))):
            v = t.get(*nomes)
            if v:
                resumo.append(item(rot, v))

    # ------- alertas de privacidade e de autenticidade
    tudo_software = ' '.join(texto(v) for v in (t.todas('Software') + t.todas('CreatorTool')
                                                 + t.todas('HistorySoftwareAgent') + [ff_tags.get('encoder', '')]))
    editores = [e for e in EDITORES if e.lower() in tudo_software.lower()]
    if editores:
        alertas.append(alerta('amarelo', f'Passou por editor de imagem ou vídeo: {", ".join(editores)}.'))
    if t.get('HistoryAction', 'HistoryWhen', 'DocumentAncestors'):
        alertas.append(alerta('amarelo', 'Tem histórico de edição (XMP) gravado no arquivo.'))
    if t.get('ActionsDescription', 'ClaimGenerator') or {'JUMBF', 'C2PA'} & t.grupos0():
        alertas.append(alerta('info', 'Tem credenciais de conteúdo (C2PA), que registram a origem e as edições.'))
    ia = t.get('DigitalSourceType')
    if ia and 'algorithmic' in str(ia).lower() or re.search(r'\b(midjourney|dall.?e|stable diffusion|firefly|'
                                                          r'imagen|ai generated|gerad[ao] por ia)\b',
                                                          tudo_software + ' ' + texto(desc or ''), re.I):
        alertas.append(alerta('amarelo', 'Os metadados indicam conteúdo gerado ou alterado por IA.'))
    seriais = [str(v) for v in (t.get('SerialNumber'), t.get('InternalSerialNumber'),
                                t.get('LensSerialNumber'), t.get('BodySerialNumber')) if v]
    if seriais:
        alertas.append(alerta('amarelo', f'Tem número de série do equipamento ({", ".join(dict.fromkeys(seriais))}), '
                                         'que liga fotos diferentes à mesma câmera.'))
    if autor or t.get('OwnerName', 'CameraOwnerName'):
        alertas.append(alerta('amarelo', f'Tem o nome do autor ou dono do equipamento: {autor}.'))
    pessoas = t.get('RegionName', 'PersonInImage')
    if pessoas:
        alertas.append(alerta('amarelo', f'Tem pessoas marcadas na imagem: {texto(pessoas)}.'))
    if captura and mod_exif and str(mod_exif)[:16] != str(captura)[:16]:
        alertas.append(alerta('info', f'A data de modificação EXIF ({mod_exif}) é diferente da data de captura.'))
    if t.get('ThumbnailImage', 'PreviewImage') and mime == 'image/jpeg':
        alertas.append(alerta('info', 'Tem miniatura embutida. Ela pode mostrar a foto antes de um corte ou edição.'))
    ext = os.path.splitext(caminho)[1].lower().lstrip('.')
    ext_real = str(t.get('FileTypeExtension') or '').lower()
    equivalentes = {'jpg': {'jpeg', 'jpe'}, 'tif': {'tiff'}, 'heic': {'heif'}, 'mp4': {'m4v', 'm4a'},
                    'mov': {'qt'}, 'mkv': {'webm'}}
    if ext and ext_real and ext != ext_real and ext not in equivalentes.get(ext_real, set()) \
            and ext_real not in equivalentes.get(ext, set()) and not caminho.startswith(CACHE):
        alertas.append(alerta('amarelo', f'A extensão .{ext} não bate com o conteúdo, que é {ext_real.upper()}.'))
    if mime in ('image/jpeg', 'image/heic', 'image/heif') and 'EXIF' not in t.grupos0():
        alertas.append(alerta('info', 'Não tem EXIF: os metadados podem ter sido removidos '
                                      '(redes sociais e mensageiros fazem isso) ou é uma captura de tela.'))
    for aviso in t.todas('Warning') + t.todas('Error'):
        alertas.append(alerta('info', f'exiftool: {aviso}'))
    return resumo, alertas, gps


def secoes_exif(t: Tags):
    secoes: dict[str, list] = {}
    for k, v in t.d.items():
        if k == 'SourceFile' or ':' not in k:
            continue
        partes = k.split(':')
        g0, nome = partes[0], partes[-1]
        if g0 == 'ExifTool' and nome == 'ExifToolVersion':
            continue
        titulo = SECOES.get(g0, g0)
        sub = partes[1] if len(partes) > 2 and partes[1] not in (g0, 'System') else ''
        valor = texto(v)
        if len(valor) > 2000:
            valor = valor[:2000] + '…'
        secoes.setdefault(titulo, []).append(item(f'{nome}' + (f'  [{sub}]' if sub else ''), valor))
    ordem = ['Arquivo', 'EXIF', 'Calculados pelo exiftool', 'XMP', 'IPTC', 'QuickTime / MP4']
    return [{'titulo': s, 'itens': secoes[s]} for s in sorted(secoes, key=lambda s: (ordem.index(s) if s in ordem else 99, s))]


def basico_sem_exiftool(caminho):
    st = os.stat(caminho)
    mime = mimetypes.guess_type(caminho)[0] or 'application/octet-stream'
    return {'File:System:FileName': os.path.basename(caminho), 'File:System:FileSize': tamanho_legivel(st.st_size),
            'File:System:FileModifyDate': time.strftime('%Y:%m:%d %H:%M:%S', time.localtime(st.st_mtime)),
            'File:File:MIMEType': mime}


def analisar_arquivo(caminho, origem_url=None, originais=True):
    caminho = os.path.abspath(caminho)
    if not os.path.isfile(caminho):
        return {'ok': False, 'erro': f'Arquivo não encontrado: {caminho}'}
    dados = exiftool([caminho])[0] or basico_sem_exiftool(caminho)
    t = Tags(dados)
    mime = str(t.get('MIMEType') or mimetypes.guess_type(caminho)[0] or '')
    ff = ffprobe(caminho) if mime.startswith(('video/', 'audio/')) else None
    resumo, alertas, gps = resumo_midia(t, caminho, ff)
    secoes = secoes_exif(t)
    if ff:
        itens = [item(*descrever_fluxo(s)) for s in ff.get('streams', [])]
        fmt = ff.get('format', {})
        for k in ('format_long_name', 'duration', 'bit_rate', 'nb_streams'):
            if fmt.get(k):
                itens.append(item(k, fmt[k]))
        for k, v in (fmt.get('tags') or {}).items():
            itens.append(item(f'tag {k}', v))
        secoes.insert(1, {'titulo': 'Fluxos (ffprobe)', 'itens': itens})
    hash_ = sha256(caminho)
    if hash_:
        resumo.append(item('SHA-256', hash_, chave='sha256'))
    if not tem('exiftool'):
        alertas.insert(0, alerta('amarelo', 'O exiftool não está instalado: só aparece o básico do arquivo. '
                                            'Instale com: sudo apt install libimage-exiftool-perl'))
    miniatura = ''
    if mime.startswith('video/'):
        miniatura = miniatura_video(caminho, num(ff.get('format', {}).get('duration')) if ff else None)
    elif mime.startswith('image/') and mime not in MOSTRAVEIS:
        miniatura = miniatura_embutida(caminho)
    elif mime in MOSTRAVEIS:
        miniatura = caminho
    nome = origem_url.rsplit('/', 1)[-1].split('?')[0] if origem_url else os.path.basename(caminho)
    r = {
        'ok': True, 'tipo': 'arquivo', 'alvo': origem_url or caminho, 'titulo': urllib.parse.unquote(nome) or caminho,
        'subtitulo': ' · '.join(x for x in (mime, str(t.get('FileSize') or '')) if x),
        'mime': mime, 'arquivoLocal': caminho, 'miniatura': miniatura, 'gps': gps,
        'resumo': resumo, 'alertas': alertas, 'secoes': secoes, 'imagens': [],
    }
    if origem_url and originais:
        anexar_original(r, origem_url)
    return r


def resumo_curto(t: Tags, caminho):
    """Resumo de uma imagem dentro de uma página ou pasta."""
    resumo, alertas, gps = resumo_midia(t, caminho, completo=False)
    manter = {'dimensoes', 'camera', 'captura', 'gps', 'software', 'autor', 'tamanho', 'exposicao', 'lente', 'duracao'}
    return [r for r in resumo if r.get('chave') in manter], alertas, gps


def analisar_pasta(pasta, max_itens):
    pasta = os.path.abspath(pasta)
    arquivos = sorted(os.path.join(pasta, n) for n in os.listdir(pasta)
                      if os.path.splitext(n)[1].lower() in EXT_MIDIA and os.path.isfile(os.path.join(pasta, n)))
    total = len(arquivos)
    arquivos = arquivos[:max_itens]
    lista, com_gps, com_camera, videos = [], 0, 0, 0
    for caminho, dados in zip(arquivos, exiftool(arquivos)):
        t = Tags(dados or basico_sem_exiftool(caminho))
        resumo, alertas, gps = resumo_curto(t, caminho)
        mime = str(t.get('MIMEType') or mimetypes.guess_type(caminho)[0] or '')
        com_gps += bool(gps)
        com_camera += bool(t.get('Make', 'Model'))
        if mime in MOSTRAVEIS:
            mini = caminho
        elif mime.startswith('video/') and videos < 40:
            videos += 1
            mini = miniatura_video(caminho, num(t.get('Duration')) if re.match(r'^[\d.]+$', str(t.get('Duration') or '')) else None)
        elif mime.startswith('image/'):
            mini = miniatura_embutida(caminho)
        else:
            mini = ''
        lista.append({'url': caminho, 'arquivoLocal': caminho, 'origem': 'pasta', 'titulo': os.path.basename(caminho),
                      'mime': mime, 'miniatura': mini, 'temCamera': bool(t.get('Make', 'Model')),
                      'temExif': 'EXIF' in t.grupos0(), 'gps': gps, 'resumo': resumo, 'alertas': alertas})
    alertas = []
    if com_gps:
        alertas.append(alerta('vermelho', f'{com_gps} arquivo(s) com localização GPS.'))
    if total > len(arquivos):
        alertas.append(alerta('info', f'Mostrando {len(arquivos)} de {total} arquivos de mídia.'))
    return {
        'ok': True, 'tipo': 'pasta', 'alvo': pasta, 'titulo': os.path.basename(pasta) or pasta,
        'subtitulo': f'{total} arquivo(s) de mídia', 'resumo': [
            item('Pasta', pasta), item('Arquivos de mídia', total), item('Com GPS', com_gps),
            item('Com dados de câmera', com_camera)],
        'alertas': alertas, 'secoes': [], 'imagens': lista, 'gps': None, 'miniatura': '',
    }


# ------------------------------------------------------------------- rede
class Redirecionamentos(urllib.request.HTTPRedirectHandler):
    def __init__(self):
        self.cadeia = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.cadeia.append({'de': req.full_url, 'para': newurl, 'codigo': code})
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def abrir(url, metodo='GET', limite=LIMITE_HTML, timeout=TEMPO_REDE, faixa=None):
    """GET com cadeia de redirecionamentos e limite de tamanho. Erros HTTP também voltam."""
    redir = Redirecionamentos()
    opener = urllib.request.build_opener(redir, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    cab = {'User-Agent': AGENTE, 'Accept': '*/*', 'Accept-Language': 'pt-BR,pt;q=0.9,en;q=0.8'}
    if faixa:
        cab['Range'] = faixa
    req = urllib.request.Request(url, headers=cab, method=metodo)
    inicio = time.time()
    try:
        resp = opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        resp = e
    corpo = b''
    truncado = False
    if metodo != 'HEAD':
        corpo = resp.read(limite + 1)
        if len(corpo) > limite:
            corpo, truncado = corpo[:limite], True
    r = {
        'status': getattr(resp, 'status', None) or resp.getcode(), 'motivo': getattr(resp, 'reason', ''),
        'final': resp.geturl(), 'cabecalhos': list(resp.headers.items()), 'corpo': corpo, 'truncado': truncado,
        'cadeia': redir.cadeia, 'tempo': time.time() - inicio,
    }
    resp.close()
    return r


def cabecalho(r, nome, padrao=''):
    nome = nome.lower()
    for k, v in r['cabecalhos']:
        if k.lower() == nome:
            return v
    return padrao


def baixar(url, limite=LIMITE_IMAGEM):
    """Baixa para o cache (reaproveita por 1 dia). Devolve o dicionário de abrir() + 'arquivo'."""
    chave = hashlib.sha1(url.encode()).hexdigest()[:24]
    pasta = pasta_cache('baixados')
    meta = os.path.join(pasta, chave + '.json')
    if os.path.exists(meta) and time.time() - os.path.getmtime(meta) < 86400:
        try:
            with open(meta) as f:
                info = json.load(f)
            if os.path.exists(info.get('arquivo', '')):
                return info
        except (OSError, ValueError):
            pass
    r = abrir(url, limite=limite)
    mime = cabecalho(r, 'Content-Type').split(';')[0].strip().lower()
    ext = mimetypes.guess_extension(mime) or os.path.splitext(urllib.parse.urlparse(url).path)[1][:6] or '.bin'
    if ext == '.jpe':
        ext = '.jpg'
    arquivo = os.path.join(pasta, chave + ext)
    with open(arquivo, 'wb') as f:
        f.write(r.pop('corpo'))
    r.update(arquivo=arquivo, mime=mime, bytes=os.path.getsize(arquivo))
    if r['status'] < 400:
        with open(meta, 'w') as f:
            json.dump(r, f)
    return r


def info_tls(host, porta=443):
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, porta), timeout=10) as s, ctx.wrap_socket(s, server_hostname=host) as t:
            cert = t.getpeercert()
            versao, cifra = t.version(), t.cipher()[0]
    except ssl.SSLCertVerificationError as e:
        return {'ok': False, 'erro': f'Certificado inválido: {e.verify_message}'}
    except (OSError, ssl.SSLError) as e:
        return {'ok': False, 'erro': str(e)}

    def nome(campo):
        return ', '.join(f'{k}={v}' for rdn in cert.get(campo, ()) for k, v in rdn)
    expira = ssl.cert_time_to_seconds(cert['notAfter'])
    return {'ok': True, 'itens': [
        item('Protocolo', versao), item('Cifra', cifra), item('Emitido para', nome('subject')),
        item('Emissor', nome('issuer')), item('Válido de', cert.get('notBefore')),
        item('Válido até', f"{cert.get('notAfter')} (faltam {int((expira - time.time()) // 86400)} dias)"),
        item('Nomes alternativos', ', '.join(v for _, v in cert.get('subjectAltName', ()))[:1500]),
    ], 'dias': int((expira - time.time()) // 86400)}


def info_dns(host):
    try:
        ips = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)))
    except OSError as e:
        return [item('Erro', str(e))]
    itens = [item('IPv4', ', '.join(i for i in ips if ':' not in i) or '—'),
             item('IPv6', ', '.join(i for i in ips if ':' in i) or '—')]
    for ip in ips[:2]:
        try:
            itens.append(item(f'DNS reverso de {ip}', socket.gethostbyaddr(ip)[0]))
        except OSError:
            pass
        try:
            if ipaddress.ip_address(ip).is_private:
                itens.append(item('Observação', f'{ip} é um endereço de rede privada'))
        except ValueError:
            pass
    return itens


SEGUNDO_NIVEL = {'com', 'net', 'org', 'gov', 'edu', 'co', 'ac', 'mil', 'nom', 'art', 'blog', 'app', 'dev',
                 'eco', 'tec', 'ind', 'inf', 'adv', 'arq', 'eng', 'med', 'jus', 'leg', 'mp', 'ltd', 'plc', 'gob'}


def dominio_registrado(host):
    try:
        ipaddress.ip_address(host)
        return ''
    except ValueError:
        pass
    partes = host.lower().rstrip('.').split('.')
    if len(partes) >= 3 and len(partes[-1]) == 2 and partes[-2] in SEGUNDO_NIVEL:
        return '.'.join(partes[-3:])
    return '.'.join(partes[-2:])


def consulta_whois(servidor, pergunta):
    with socket.create_connection((servidor, 43), timeout=10) as s:
        s.sendall(pergunta.encode('idna' if pergunta.isascii() else 'utf-8') + b'\r\n')
        partes = []
        while True:
            b = s.recv(8192)
            if not b or sum(map(len, partes)) > 200_000:
                break
            partes.append(b)
    return b''.join(partes).decode('utf-8', 'replace')


def info_rdap(dominio):
    """RDAP: o sucessor do WHOIS, em JSON e por HTTPS (rdap.org encaminha ao registro do domínio)."""
    r = abrir(f'https://rdap.org/domain/{dominio}', limite=2 * 1024 * 1024)
    if r['status'] != 200:
        raise OSError(f"RDAP respondeu {r['status']}")
    d = json.loads(r['corpo'].decode('utf-8', 'replace'))
    itens = [item('Domínio', d.get('ldhName', dominio).lower()),
             item('Fonte', f"RDAP · {urllib.parse.urlsplit(r['final']).hostname}")]

    def nome_entidade(e):
        for campo in (e.get('vcardArray') or [None, []])[1]:
            if campo[0] in ('fn', 'org') and campo[3]:
                return texto(campo[3])
        return e.get('handle', '')

    def entidades(lista):
        for e in lista or []:
            yield e
            yield from entidades(e.get('entities'))

    papeis = {'registrant': 'Titular', 'registrar': 'Registrador', 'administrative': 'Contato administrativo',
              'technical': 'Contato técnico'}
    vistos = set()
    for e in entidades(d.get('entities')):
        for papel in e.get('roles', []):
            n = nome_entidade(e)
            if papel in papeis and n and (papel, n) not in vistos:
                vistos.add((papel, n))
                itens.append(item(papeis[papel], n))
                for pid in e.get('publicIds', []) or []:
                    itens.append(item(f"{papeis[papel]} · {pid.get('type', 'id')}", pid.get('identifier', '')))
    eventos = {'registration': 'Criado em', 'last changed': 'Alterado em', 'expiration': 'Expira em'}
    for ev in d.get('events', []):
        if ev.get('eventAction') in eventos:
            itens.append(item(eventos[ev['eventAction']], ev.get('eventDate', '')))
    ns = [n.get('ldhName', '') for n in d.get('nameservers', [])]
    if ns:
        itens.append(item('Servidores DNS', ', '.join(ns)))
    if d.get('status'):
        itens.append(item('Situação', ', '.join(d['status'])))
    if d.get('secureDNS', {}).get('delegationSigned') is not None:
        itens.append(item('DNSSEC', 'sim' if d['secureDNS']['delegationSigned'] else 'não'))
    return itens


def info_whois(dominio):
    if not dominio:
        return []
    try:
        return info_rdap(dominio)
    except Exception:  # sem RDAP para o domínio: tenta o WHOIS clássico (porta 43)
        pass
    tld = dominio.rsplit('.', 1)[-1]
    try:
        iana = consulta_whois('whois.iana.org', tld)
        m = re.search(r'^(?:refer|whois):\s*(\S+)', iana, re.M)
        if not m:
            return [item('WHOIS', f'Sem servidor WHOIS para .{tld}')]
        resposta = consulta_whois(m.group(1), dominio)
        m2 = re.search(r'Registrar WHOIS Server:\s*(\S+)', resposta)
        if m2 and m2.group(1).lower() != m.group(1).lower():
            try:
                resposta = consulta_whois(m2.group(1).replace('whois://', ''), dominio) or resposta
            except OSError:
                pass
    except OSError as e:
        return [item('WHOIS', f'Não respondeu: {e}')]
    campos = [
        ('Titular', r'(?:owner|registrant(?: organization| name)?|org-name)'),
        ('Documento do titular', r'(?:ownerid|owner-c)'),
        ('Registrador', r'(?:registrar|sponsoring registrar)'),
        ('Criado em', r'(?:created|creation date|registered on|domain registration date)'),
        ('Alterado em', r'(?:changed|updated date|last updated|last modified)'),
        ('Expira em', r'(?:expires|expiration date|registry expiry date|registrar registration expiration date|paid-till)'),
        ('Servidores DNS', r'(?:nserver|name server)'),
        ('Situação', r'(?:status|domain status)'),
    ]
    itens = [item('Domínio', dominio), item('Servidor WHOIS', m.group(1))]
    for rotulo, padrao in campos:
        valores = re.findall(rf'^\s*{padrao}:\s*(.+?)\s*$', resposta, re.I | re.M)
        valores = list(dict.fromkeys(v.split()[0] if rotulo in ('Servidores DNS', 'Situação') else v for v in valores))
        if valores:
            itens.append(item(rotulo, ', '.join(valores[:6])))
    itens.append(item('Resposta completa', resposta.strip()[:6000]))
    return itens


# ------------------------------------------------------------ HTML
class LeitorPagina(html.parser.HTMLParser):
    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.titulo = ''
        self._no_titulo = False
        self._no_jsonld = False
        self._jsonld_atual = []
        self.jsonld = []
        self.meta = []          # (nome, conteúdo)
        self.links_rel = []     # (rel, href, tipo)
        self.imagens = []       # dicts
        self.midias = []        # vídeos e áudios: dicts
        self._pai_midia = ''
        self.lang = ''
        self.charset = ''
        self.contagem = {'h1': 0, 'h2': 0, 'a': 0, 'script': 0, 'form': 0, 'iframe': 0, 'img': 0}
        self.links_internos = 0
        self.links_externos = 0
        self.h1 = []
        self._no_h1 = False
        self.scripts_src = []

    def absoluto(self, u):
        u = (u or '').strip()
        if not u or u.startswith(('javascript:', 'about:', '#')) or u in ('undefined', 'null', 'none', '/'):
            return ''
        if u.startswith('data:'):
            return 'data:'
        return urllib.parse.urljoin(self.base, u)

    def _img(self, url, origem, alt='', larg=None, alt_px=None):
        u = self.absoluto(url)
        if u:
            self.imagens.append({'url': u, 'origem': origem, 'alt': (alt or '').strip()[:300],
                                 'largura': larg, 'altura': alt_px})

    def _midia(self, url, origem, tipo=None, so_embed=False):
        u = self.absoluto(url)
        if not u or u == 'data:' or u.startswith('blob:'):
            return
        for padrao, nome, tipo_embed, modelo in EMBEDS:
            m = re.search(padrao, u, re.I)
            if m:
                if modelo is None:  # Spotify
                    pagina = f'https://open.spotify.com/{m.group(1)}/{m.group(2)}'
                else:
                    pagina = modelo.format(urllib.parse.unquote(m.group(1)))
                self.midias.append({'url': pagina, 'origem': f'{origem} {nome}'.strip(), 'tipoMidia': tipo_embed,
                                    'streaming': True, 'plataforma': nome})
                return
        if so_embed:
            return
        caminho = urllib.parse.urlsplit(u).path.lower()
        streaming = caminho.endswith(('.m3u8', '.mpd'))
        if not tipo:
            tipo = 'audio' if re.search(rf'\.{EXT_AUDIO}$', caminho) else 'video' \
                if re.search(rf'\.{EXT_VIDEO}$', caminho) or streaming else None
        if tipo:
            self.midias.append({'url': u, 'origem': origem, 'tipoMidia': tipo, 'streaming': streaming})

    def _srcset(self, valor, origem, alt=''):
        # pega o maior candidato do srcset
        melhor, maior = '', -1.0
        for parte in (valor or '').split(','):
            p = parte.strip().split()
            if not p:
                continue
            peso = 1.0
            if len(p) > 1:
                peso = num(p[1].rstrip('wx')) or 1.0
            if peso > maior:
                melhor, maior = p[0], peso
        if melhor:
            self._img(melhor, origem, alt)

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or '') for k, v in attrs}
        if tag in self.contagem:
            self.contagem[tag] += 1
        if tag == 'html':
            self.lang = a.get('lang', '')
        elif tag == 'title':
            self._no_titulo = True
        elif tag == 'h1':
            self._no_h1 = True
            self.h1.append('')
        elif tag == 'meta':
            if a.get('charset'):
                self.charset = a['charset']
            chave = a.get('property') or a.get('name') or a.get('http-equiv') or a.get('itemprop')
            if chave and 'content' in a:
                self.meta.append((chave.strip(), a['content'].strip()))
                if chave.lower() in ('og:image', 'og:image:url', 'og:image:secure_url', 'twitter:image',
                                     'twitter:image:src', 'thumbnail', 'msapplication-tileimage', 'image'):
                    self._img(a['content'], chave.lower())
                elif chave.lower() in ('og:video', 'og:video:url', 'og:video:secure_url', 'twitter:player:stream',
                                       'og:audio', 'og:audio:url', 'og:audio:secure_url'):
                    self._midia(a['content'], chave.lower(), 'audio' if 'audio' in chave.lower() else 'video')
        elif tag == 'link':
            rel = a.get('rel', '').lower()
            href = self.absoluto(a.get('href'))
            if rel and href:
                self.links_rel.append((rel, href, a.get('type', '') or a.get('sizes', '')))
                if 'icon' in rel or rel == 'image_src':
                    self._img(href, 'ícone' if 'icon' in rel else 'link image_src')
                elif rel == 'preload' and a.get('as') == 'image':
                    self._img(href, 'preload')
        elif tag == 'img':
            alt = a.get('alt', '')
            srcset = a.get('srcset') or a.get('data-srcset')
            if srcset and not srcset.startswith('data:'):
                # o maior candidato do srcset é o mais perto do original (e o que mais guarda metadados)
                self._srcset(srcset, 'img srcset', alt)
                return
            for attr in ('src', 'data-src', 'data-lazy-src', 'data-original', 'data-url'):
                if a.get(attr) and not a[attr].startswith('data:'):
                    self._img(a[attr], 'img', alt, a.get('width'), a.get('height'))
                    break
            else:
                if a.get('src', '').startswith('data:'):
                    self._img('data:', 'img (embutida)', alt)
        elif tag == 'source':
            if a.get('srcset'):
                self._srcset(a['srcset'], 'picture')
            elif a.get('src'):
                tipo = 'audio' if a.get('type', '').startswith('audio') or self._pai_midia == 'audio' else \
                    'video' if a.get('type', '').startswith(('video', 'application/x-mpegurl', 'application/vnd.apple'))\
                    or self._pai_midia == 'video' else None
                self._midia(a['src'], f'<{self._pai_midia or "source"}> source', tipo)
        elif tag in ('video', 'audio'):
            self._pai_midia = tag
            if a.get('poster'):
                self._img(a['poster'], 'poster de vídeo')
            for attr in ('src', 'data-src'):
                if a.get(attr):
                    self._midia(a[attr], f'<{tag}>', tag)
                    break
        elif tag in ('iframe', 'embed'):
            self._midia(a.get('src') or a.get('data-src'), tag, None, so_embed=True)
        elif tag == 'a':
            href = self.absoluto(a.get('href'))
            if href and href != 'data:':
                if urllib.parse.urlparse(href).netloc == urllib.parse.urlparse(self.base).netloc:
                    self.links_internos += 1
                else:
                    self.links_externos += 1
                p = urllib.parse.urlsplit(href)
                if re.search(r'\.(jpe?g|png|gif|webp|heic|tiff?|avif)$', p.path, re.I) and not p.query \
                        and ':' not in p.path.rsplit('/', 1)[-1]:
                    self._img(href, 'link para imagem')
                elif re.search(rf'\.(?:{EXT_VIDEO}|{EXT_AUDIO}|m3u8|mpd)$', p.path, re.I):
                    self._midia(href, 'link para mídia')
        elif tag == 'script':
            if a.get('type', '').lower() == 'application/ld+json':
                self._no_jsonld = True
                self._jsonld_atual = []
            if a.get('src'):
                self.scripts_src.append(self.absoluto(a['src']))
        estilo = a.get('style', '')
        if 'url(' in estilo:
            for u in re.findall(r'url\(\s*[\'"]?([^\'")]+)', estilo):
                self._img(u, 'fundo CSS')

    def handle_endtag(self, tag):
        if tag in ('video', 'audio'):
            self._pai_midia = ''
        if tag == 'title':
            self._no_titulo = False
        elif tag == 'h1':
            self._no_h1 = False
        elif tag == 'script' and self._no_jsonld:
            self._no_jsonld = False
            try:
                self.jsonld.append(json.loads(''.join(self._jsonld_atual)))
            except ValueError:
                pass

    def handle_data(self, data):
        if self._no_titulo:
            self.titulo += data
        if self._no_h1 and self.h1:
            self.h1[-1] += data
        if self._no_jsonld:
            self._jsonld_atual.append(data)


def tecnologias(html_txt, r, leitor):
    achados = []
    gerador = next((v for k, v in leitor.meta if k.lower() == 'generator'), '')
    if gerador:
        achados.append(gerador)
    sinais = [
        ('WordPress', r'/wp-content/|/wp-includes/'), ('Drupal', r'Drupal\.settings|/sites/default/files/'),
        ('Joomla', r'/media/jui/|Joomla!'), ('Shopify', r'cdn\.shopify\.com'), ('Wix', r'static\.wixstatic\.com'),
        ('Squarespace', r'squarespace\.com'), ('Next.js', r'__NEXT_DATA__|/_next/static/'),
        ('Nuxt', r'__NUXT__|/_nuxt/'), ('Gatsby', r'___gatsby'), ('React', r'data-reactroot|react-dom'),
        ('Vue', r'data-v-[0-9a-f]{8}|vue(\.runtime)?(\.min)?\.js'), ('Angular', r'ng-version='),
        ('jQuery', r'jquery(\.min)?\.js'), ('Bootstrap', r'bootstrap(\.min)?\.(css|js)'),
        ('Google Analytics', r'googletagmanager\.com/gtag|google-analytics\.com'),
        ('Google Tag Manager', r'googletagmanager\.com/gtm\.js'), ('Meta Pixel', r'connect\.facebook\.net/.+/fbevents'),
        ('Hotjar', r'static\.hotjar\.com'), ('Cloudflare', r'cdnjs\.cloudflare\.com|/cdn-cgi/'),
        ('VTEX', r'vteximg\.com\.br|vtexassets\.com'), ('Magento', r'Mage\.Cookies|/static/version\d+/'),
    ]
    for nome, padrao in sinais:
        if re.search(padrao, html_txt, re.I) and nome not in ' '.join(achados):
            achados.append(nome)
    for h in ('Server', 'X-Powered-By', 'X-Generator', 'Via', 'X-Served-By', 'CF-Ray', 'X-Vercel-Id', 'X-Amz-Cf-Id'):
        v = cabecalho(r, h)
        if v:
            achados.append(f'{h}: {v}' if h not in ('CF-Ray', 'X-Vercel-Id', 'X-Amz-Cf-Id')
                           else {'CF-Ray': 'Cloudflare', 'X-Vercel-Id': 'Vercel', 'X-Amz-Cf-Id': 'Amazon CloudFront'}[h])
    return list(dict.fromkeys(achados))


def seguranca(r, https):
    checagens = [
        ('Strict-Transport-Security', 'HSTS: obriga o navegador a usar HTTPS'),
        ('Content-Security-Policy', 'CSP: limita de onde vêm scripts e conteúdos'),
        ('X-Frame-Options', 'Impede a página de ser embutida (clickjacking)'),
        ('X-Content-Type-Options', 'Impede o navegador de adivinhar o tipo do conteúdo'),
        ('Referrer-Policy', 'Controla o que vai no cabeçalho Referer'),
        ('Permissions-Policy', 'Limita câmera, microfone, localização…'),
    ]
    itens, faltando = [], 0
    for h, desc in checagens:
        v = cabecalho(r, h)
        if h == 'X-Frame-Options' and not v and 'frame-ancestors' in cabecalho(r, 'Content-Security-Policy'):
            v = 'via CSP frame-ancestors'
        if not v:
            faltando += 1
        itens.append(item(('✓ ' if v else '✗ ') + h, v[:300] if v else f'ausente · {desc}'))
    if not https:
        itens.insert(0, item('✗ HTTPS', 'A página foi servida sem criptografia'))
    cookies = [v for k, v in r['cabecalhos'] if k.lower() == 'set-cookie']
    for c in cookies[:20]:
        nome = c.split('=', 1)[0]
        flags = [f for f in ('Secure', 'HttpOnly', 'SameSite') if f.lower() in c.lower()]
        itens.append(item(f'Cookie {nome}', ', '.join(flags) or 'sem Secure/HttpOnly/SameSite'))
    return itens, faltando


# ------------------------------------------------------ originais no servidor
EXT_IMG = r'(?:jpe?g|png|webp|gif|heic|heif|avif|tiff?)'
PARAMS_TAMANHO = {'w', 'h', 'width', 'height', 'resize', 'fit', 'quality', 'q', 'format', 'fm', 'auto', 'crop',
                  'dpr', 'size', 'sz', 'fl', 'scale', 'maxwidth', 'maxheight', 'mw', 'mh', 'ixlib', 'cs', 'strip',
                  'imwidth', 'imheight', 'impolicy', 'tr', 'tx', 'rect', 'thumbnail', 'thumb', 'compress', 'ssl'}


def candidatos_original(url):
    """Endereços prováveis da versão original de uma miniatura, do mais para o menos provável.

    Sites reduzem as fotos (e a redução apaga o EXIF), mas o arquivo enviado costuma
    continuar no servidor, num endereço que dá para deduzir do da miniatura.
    """
    cands = []
    p = urllib.parse.urlsplit(url)
    caminho = p.path
    q = urllib.parse.parse_qsl(p.query, keep_blank_values=True)

    def add(u):
        if u and u.startswith(('http://', 'https://')) and u != url and u not in cands:
            cands.append(u)

    # Thumbor e afins (glbimg.com da Globo, UOL, Estadão…): o original vai embutido no caminho.
    m = re.search(r'/(https?)(?::|%3A)(?:/|%2F){1,2}(.+)$', url, re.I)
    if m:
        embutido = urllib.parse.unquote(f'{m.group(1)}://{m.group(2)}')
        add(embutido)
        for c in candidatos_original(embutido):
            add(c)
    # WordPress com Jetpack (i0.wp.com/site/caminho?w=…): o site de origem vem no caminho.
    if re.match(r'^i\d\.wp\.com$', p.netloc):
        origem = f'https:/{caminho}'
        for c in candidatos_original(origem) + [origem]:
            add(c)
    # Next.js (/_next/image?url=…), proxies e CDNs com o endereço num parâmetro.
    tem_url_em_parametro = False
    for k, v in q:
        if k.lower() in ('url', 'src', 'image', 'img', 'u', 'source', 'file') and v:
            alvo = urllib.parse.urljoin(url, urllib.parse.unquote(v) if '%2F' in v.upper() else v)
            if re.search(rf'\.{EXT_IMG}(\?|$)', urllib.parse.urlsplit(alvo).path, re.I) or alvo.startswith('http'):
                add(alvo)
                tem_url_em_parametro = True
    # Wikimedia: /thumb/a/ab/Arquivo.jpg/800px-Arquivo.jpg -> /a/ab/Arquivo.jpg
    m = re.match(r'^(.*)/thumb(/[0-9a-f]/[0-9a-f]{2}/[^/]+)/[^/]+$', caminho)
    if m:
        add(urllib.parse.urlunsplit((p.scheme, p.netloc, m.group(1) + m.group(2), '', '')))
    # WordPress: foto-1024x768.jpg, foto-scaled.jpg, foto-1024x768-1.jpg -> foto.jpg
    m = re.match(rf'^(.*?)(?:-\d{{2,5}}x\d{{2,5}}|-scaled|-e\d{{10,}})+(\.{EXT_IMG})$', caminho, re.I)
    if m:
        base = m.group(1) + m.group(2)
        add(urllib.parse.urlunsplit((p.scheme, p.netloc, base, '', '')))
        if base.lower().endswith('.webp'):  # plugins que convertem para WebP
            for ext in ('.jpg', '.jpeg', '.png'):
                add(urllib.parse.urlunsplit((p.scheme, p.netloc, base[:-5] + ext, '', '')))
    # Shopify: foto_800x.jpg, foto_grande.jpg, foto_800x600_crop_center@2x.jpg
    m = re.match(rf'^(.*?)_(?:\d*x\d*|pico|icon|thumb|small|compact|medium|large|grande|master|original)'
                 rf'(?:_crop_\w+)?(?:@\dx)?(\.{EXT_IMG})$', caminho, re.I)
    if m and ('shopify' in p.netloc or '/products/' in caminho or '/files/' in caminho):
        add(urllib.parse.urlunsplit((p.scheme, p.netloc, m.group(1) + m.group(2), p.query, '')))
    # Cloudinary: /image/upload/w_800,c_fill,q_auto/v123/foto.jpg -> /image/upload/v123/foto.jpg
    m = re.match(r'^(.*/(?:image|video)/(?:upload|fetch)/)((?:[a-z]{1,3}_[^/]+/)+)(.*)$', caminho)
    if m:
        add(urllib.parse.urlunsplit((p.scheme, p.netloc, m.group(1) + m.group(3), '', '')))
    # Google (Blogger, googleusercontent): =w640-h480-… ou /s1600/ -> s0 (original)
    if 'googleusercontent.com' in p.netloc or 'blogger' in p.netloc or 'bp.blogspot.com' in p.netloc:
        if re.search(r'=[swh]\d+[^/]*$', caminho):
            add(urllib.parse.urlunsplit((p.scheme, p.netloc, re.sub(r'=[swh]\d+[^/]*$', '=s0', caminho), '', '')))
        if re.search(r'/[swh]\d+(?:-[a-z0-9-]+)?/', caminho):
            add(urllib.parse.urlunsplit((p.scheme, p.netloc, re.sub(r'/[swh]\d+(?:-[a-z0-9-]+)?/', '/s0/', caminho), '', '')))
    # Twitter/X: ?name=small -> name=orig
    if p.netloc == 'pbs.twimg.com':
        fmt = dict(q).get('format') or (re.search(rf'\.({EXT_IMG})$', caminho) or [None, 'jpg'])[1]
        base = re.sub(rf'\.{EXT_IMG}$', '', caminho)
        add(urllib.parse.urlunsplit((p.scheme, p.netloc, base, f'format={fmt}&name=orig', '')))
    # Medium: /v2/resize:fit:1400/foto -> /v2/foto
    m = re.match(r'^(/v2)/(?:resize|format)[^/]*(?:/(?:resize|format)[^/]*)*(/.+)$', caminho)
    if m and 'medium.com' in p.netloc:
        add(urllib.parse.urlunsplit((p.scheme, p.netloc, m.group(1) + m.group(2), '', '')))
    # Parâmetros de redimensionamento genéricos (imgix, Squarespace, Akamai…)
    if q and not tem_url_em_parametro and any(k.lower() in PARAMS_TAMANHO for k, _ in q):
        resto = [(k, v) for k, v in q if k.lower() not in PARAMS_TAMANHO]
        add(urllib.parse.urlunsplit((p.scheme, p.netloc, caminho, urllib.parse.urlencode(resto), '')))
        if resto:
            add(urllib.parse.urlunsplit((p.scheme, p.netloc, caminho, '', '')))
    return cands[:4]


def _dimensoes(t: Tags):
    larg = num(t.get('ImageWidth', grupo='File') or t.get('ImageWidth'))
    alt = num(t.get('ImageHeight', grupo='File') or t.get('ImageHeight'))
    return (int(larg), int(alt)) if larg and alt else (0, 0)


def buscar_originais(imagens):
    """Para cada imagem já baixada ({'url', 'arquivoLocal'}), procura o original no servidor.

    Grava img['original'] com o resumo e os alertas do original quando ele é
    um arquivo diferente e maior que a miniatura.
    """
    def tentar(img):
        miniatura_bytes = os.path.getsize(img['arquivoLocal']) if os.path.exists(img['arquivoLocal']) else 0
        hash_mini = sha256(img['arquivoLocal']) if miniatura_bytes else ''
        for cand in candidatos_original(img['url']):
            try:
                r = baixar(cand, limite=LIMITE_ORIGINAL)
            except Exception:  # endereço deduzido que não existe: tenta o próximo
                continue
            if r['status'] in (401, 403, 429) and 'recusado' not in img:
                img['recusado'] = {'url': cand, 'status': r['status']}
            if r['status'] >= 400 or not r.get('mime', '').startswith('image/') or r['bytes'] < 512:
                continue
            if sha256(r['arquivo']) == hash_mini:
                continue  # é o mesmo arquivo
            return {'url': cand, 'arquivoLocal': r['arquivo'], 'mime': r['mime'], 'bytes': r['bytes'],
                    'truncado': r.get('truncado', False)}
        return None

    com_candidatos = [i for i in imagens if i.get('arquivoLocal') and candidatos_original(i['url'])]
    if not com_candidatos:
        return imagens
    with cf.ThreadPoolExecutor(6) as ex:
        achados = list(ex.map(tentar, com_candidatos))
    pares = [(img, o) for img, o in zip(com_candidatos, achados) if o]
    tags_mini = dict(zip((i['arquivoLocal'] for i, _ in pares), exiftool([i['arquivoLocal'] for i, _ in pares])))
    for (img, o), dados in zip(pares, exiftool([o['arquivoLocal'] for _, o in pares])):
        t = Tags(dados)
        dim_o = _dimensoes(t)
        dim_m = _dimensoes(Tags(tags_mini.get(img['arquivoLocal']) or {}))
        if dim_o[0] * dim_o[1] and dim_m[0] * dim_m[1] and dim_o[0] * dim_o[1] < dim_m[0] * dim_m[1]:
            continue  # menor que a miniatura: não é o original
        resumo, alertas, gps = resumo_curto(t, o['arquivoLocal'])
        mime = str(t.get('MIMEType') or o['mime'])
        o.update(mime=mime, resumo=resumo, alertas=alertas, gps=gps, temExif='EXIF' in t.grupos0(),
                 temCamera=bool(t.get('Make', 'Model')), largura=dim_o[0], altura=dim_o[1],
                 miniatura=o['arquivoLocal'] if mime in MOSTRAVEIS and not o['truncado'] else '')
        img['original'] = o
    return imagens


def resumir_original(o, dim_mini=None):
    """Item do resumo e alerta que descrevem o original encontrado."""
    dim = f"{o['largura']} × {o['altura']}" if o.get('largura') else ''
    valor = ' · '.join(x for x in (dim, tamanho_legivel(o['bytes'])) if x)
    extras = [x['valor'] for x in o.get('resumo', []) if x.get('chave') in ('camera', 'captura', 'autor', 'software')]
    if o.get('gps'):
        al = alerta('vermelho', 'O original desta imagem, ainda no servidor, tem localização GPS '
                                f"({o['gps']['lat']:.5f}, {o['gps']['lon']:.5f}).")
    elif o.get('temCamera') or extras:
        al = alerta('amarelo', 'O original no servidor ainda tem metadados que a miniatura perdeu: '
                               + '; '.join(extras[:4]) + '.')
    else:
        al = alerta('info', f'Achamos o original no servidor ({valor}), mas ele também não tem EXIF.')
    return item('Original no servidor', valor + (f" · {'; '.join(extras[:2])}" if extras else ''),
                link=o['url'], chave='original'), al


def anexar_original(r, url):
    """Procura o original de uma imagem baixada de `url` e anexa ao resultado da análise."""
    if not r.get('ok') or not str(r.get('mime', '')).startswith('image/') or not candidatos_original(url):
        return r
    img = {'url': url, 'arquivoLocal': r['arquivoLocal']}
    buscar_originais([img])
    o = img.get('original')
    if not o:
        if img.get('recusado'):
            rec = img['recusado']
            r['resumo'].insert(1, item('Provável original', rec['url'], link=rec['url'], chave='original'))
            r['alertas'].insert(0, alerta('info', f"O provável original está no servidor, mas ele recusou o download "
                                                  f"(HTTP {rec['status']}). Abra o link do resumo no navegador."))
        return r
    r['original'] = o
    it, al = resumir_original(o)
    r['resumo'].insert(1, it)
    r['alertas'].insert(0, al)
    if o.get('gps') and not r.get('gps'):
        r['gps'] = o['gps']
    r['secoes'].insert(0, {'titulo': 'Original no servidor', 'itens': [item('Endereço', o['url'], link=o['url'])]
                           + o.get('resumo', []) + [item('Alerta', a['texto']) for a in o.get('alertas', [])]})
    return r


def inspecionar_imagens(lista, max_exif, baixar_exif=True, originais=True):
    """Baixa as primeiras imagens, roda o exiftool em lote e devolve a lista enriquecida."""
    alvo = [i for i in lista if i['url'].startswith('http')][:max_exif] if baixar_exif else []

    def um(img):
        try:
            r = baixar(img['url'])
            img.update(arquivoLocal=r['arquivo'], mime=r['mime'], bytes=r['bytes'], status=r['status'])
            if r['status'] >= 400:
                img['erro'] = f"HTTP {r['status']}"
        except Exception as e:  # rede: qualquer falha vira erro da imagem
            img['erro'] = str(getattr(e, 'reason', e))[:200]
        return img

    with cf.ThreadPoolExecutor(6) as ex:
        list(ex.map(um, alvo))
    # um "link para imagem" que devolveu HTML não é imagem
    lista[:] = [i for i in lista if not (i.get('mime', '').startswith('text/') and not i.get('erro'))]
    alvo = [i for i in alvo if i in lista]
    validos = [i for i in alvo if i.get('arquivoLocal') and not i.get('erro')]
    for img, dados in zip(validos, exiftool([i['arquivoLocal'] for i in validos])):
        t = Tags(dados)
        resumo, alertas, gps = resumo_curto(t, img['arquivoLocal'])
        mime = str(t.get('MIMEType') or img.get('mime') or '')
        img.update(mime=mime, resumo=resumo, alertas=alertas, gps=gps,
                   temExif='EXIF' in t.grupos0(), temCamera=bool(t.get('Make', 'Model')))
        larg, alt = t.get('ImageWidth'), t.get('ImageHeight')
        if larg and alt:
            img['largura'], img['altura'] = larg, alt
        if mime in MOSTRAVEIS:
            img['miniatura'] = img['arquivoLocal']
        elif mime.startswith('image/'):
            img['miniatura'] = miniatura_embutida(img['arquivoLocal'])
    if originais:
        buscar_originais([i for i in validos if str(i.get('mime', '')).startswith('image/')])
        for img in validos:
            o = img.get('original')
            if not o:
                if img.get('recusado'):
                    img['resumo'].append(item('Provável original', img['recusado']['url'],
                                              link=img['recusado']['url'], chave='original'))
                continue
            it, al = resumir_original(o)
            img['resumo'].append(it)
            img['alertas'].insert(0, al)
            img['gps'] = img.get('gps') or o.get('gps')
            img['temCamera'] = img.get('temCamera') or o.get('temCamera')
    for img in lista:
        img.setdefault('titulo', urllib.parse.unquote(img['url'].rstrip('/').rsplit('/', 1)[-1].split('?')[0])[:120]
                       or img['url'])
        img.setdefault('resumo', [])
        img.setdefault('alertas', [])
    return lista


def info_ytdlp(url):
    """Metadados de um vídeo de plataforma ou streaming pelo yt-dlp, sem baixar o vídeo."""
    erro = []
    try:
        r = subprocess.run(['yt-dlp', '-J', '--no-warnings', '--no-playlist', '--skip-download', '--', url],
                           capture_output=True, timeout=60)
        d = json.loads(r.stdout.decode('utf-8', 'replace') or 'null')
        erro = r.stderr.decode('utf-8', 'replace').strip().splitlines()[-1:]
    except (subprocess.TimeoutExpired, ValueError, OSError) as e:
        d, erro = None, [str(e)]
    if not d:
        return None, erro
    resumo = []
    for rot, chave in (('Título', 'title'), ('Canal / autor', 'uploader'), ('Publicado em', 'upload_date'),
                       ('Duração', 'duration_string'), ('Visualizações', 'view_count'), ('Plataforma', 'extractor_key')):
        v = d.get(chave)
        if v not in (None, ''):
            if chave == 'upload_date' and re.match(r'^\d{8}$', str(v)):
                v = f'{v[:4]}-{v[4:6]}-{v[6:]}'
            elif chave == 'duration_string' and re.match(r'^\d+$', str(v)):
                v = f'0:{int(v):02d}'  # o yt-dlp escreve "3" para três segundos
            resumo.append(item(rot, v, chave={'title': 'titulo', 'uploader': 'autor', 'upload_date': 'captura',
                                              'duration_string': 'duracao'}.get(chave)))
    if d.get('width') and d.get('height'):
        resumo.append(item('Dimensões', f"{d['width']} × {d['height']}", chave='dimensoes'))
    if d.get('location'):
        resumo.append(item('Local', d['location']))
    return d, resumo


def inspecionar_midias(lista, max_n=8):
    """Lê os metadados dos vídeos e áudios de uma página sem baixá-los inteiros.

    Arquivos diretos: baixa só o começo (até 8 MB), onde os metadados costumam
    estar, e passa pelo exiftool e ffprobe. Plataformas e streaming: yt-dlp, se houver.
    """
    def um(m):
        m.setdefault('titulo', urllib.parse.unquote(m['url'].rstrip('/').rsplit('/', 1)[-1].split('?')[0])[:120]
                     or m['url'])
        m.setdefault('resumo', [])
        m.setdefault('alertas', [])
        if m.get('plataforma'):
            m['titulo'] = f"{m['plataforma']}: {m['url'].rstrip('/').rsplit('/', 1)[-1].replace('watch?v=', '')}"
        if m.get('streaming'):
            if not tem('yt-dlp'):
                return m
            d, resumo = info_ytdlp(m['url'])
            if not d:
                m['erro'] = 'yt-dlp: ' + ' '.join(resumo)[:200] if resumo else 'yt-dlp não leu'
                return m
            m['resumo'] = resumo
            m['titulo'] = d.get('title') or m['titulo']
            m['duracao'] = d.get('duration')
            if d.get('thumbnail'):
                try:
                    th = baixar(d['thumbnail'])
                    if th['status'] < 400:
                        m['miniatura'] = th['arquivo'] if th['mime'] in MOSTRAVEIS else ''
                except Exception:  # sem miniatura não é erro
                    pass
            return m
        try:
            r = abrir(m['url'], limite=LIMITE_AMOSTRA, faixa=f'bytes=0-{LIMITE_AMOSTRA - 1}', timeout=30)
        except Exception as e:  # rede
            m['erro'] = str(getattr(e, 'reason', e))[:200]
            return m
        if r['status'] >= 400:
            m['erro'] = f"HTTP {r['status']}"
            return m
        m['mime'] = cabecalho(r, 'Content-Type').split(';')[0].strip().lower()
        total = re.search(r'/(\d+)$', cabecalho(r, 'Content-Range'))
        m['bytes'] = int(total.group(1)) if total else int(cabecalho(r, 'Content-Length') or len(r['corpo']))
        if m['mime'].startswith('text/'):
            m['erro'] = 'não é mídia'
            return m
        ext = mimetypes.guess_extension(m['mime']) or os.path.splitext(urllib.parse.urlsplit(m['url']).path)[1][:6]
        amostra = os.path.join(pasta_cache('baixados'), hashlib.sha1(m['url'].encode()).hexdigest()[:24] + '-amostra' + (ext or ''))
        with open(amostra, 'wb') as f:
            f.write(r['corpo'])
        m['amostraLocal'] = amostra
        m['parcial'] = len(r['corpo']) < m['bytes']
        return m

    with cf.ThreadPoolExecutor(6) as ex:
        list(ex.map(um, lista[:max_n]))
    for m in lista[max_n:]:
        m.setdefault('titulo', m['url'].rsplit('/', 1)[-1][:120] or m['url'])
        m.setdefault('resumo', [])
        m.setdefault('alertas', [])
    lista[:] = [m for m in lista if m.get('erro') != 'não é mídia']
    com_amostra = [m for m in lista if m.get('amostraLocal')]
    for m, dados in zip(com_amostra, exiftool([m['amostraLocal'] for m in com_amostra])):
        t = Tags(dados)
        ff = ffprobe(m['amostraLocal'])
        resumo, alertas, gps = resumo_midia(t, m['amostraLocal'], ff, completo=False)
        manter = {'dimensoes', 'duracao', 'camera', 'captura', 'gps', 'software', 'autor', 'titulo'}
        m['resumo'] = [x for x in resumo if x.get('chave') in manter or x['rotulo'].startswith(('Vídeo #', 'Áudio #'))]
        m['resumo'].append(item('Tamanho', tamanho_legivel(m['bytes']), chave='tamanho'))
        m['alertas'] = [a for a in alertas if 'extensão' not in a['texto'] and 'EXIF' not in a['texto']]
        m['gps'] = gps
        m['temCamera'] = bool(t.get('Make', 'Model'))
        if m['tipoMidia'] == 'video':
            dur = num((ff or {}).get('format', {}).get('duration'))
            m['miniatura'] = miniatura_video(m['amostraLocal'], dur)
    return lista


def normalizar_url(alvo):
    if not re.match(r'^[a-z][a-z0-9+.-]*://', alvo, re.I):
        alvo = 'https://' + alvo
    p = urllib.parse.urlsplit(alvo)
    if p.scheme not in ('http', 'https') or not p.hostname:
        raise ValueError('Só endereços http:// e https://')
    host = p.hostname.encode('idna').decode('ascii')
    netloc = host + (f':{p.port}' if p.port else '')
    if p.username:
        netloc = f'{p.username}@{netloc}'
    caminho = urllib.parse.quote(p.path or '/', safe="/%:@!$&'()*+,;=~-._")
    return urllib.parse.urlunsplit((p.scheme, netloc, caminho, p.query, ''))


def analisar_url(alvo, max_exif=24, baixar_exif=True, fazer_whois=True, originais=True):
    url = normalizar_url(alvo)
    host = urllib.parse.urlsplit(url).hostname
    ex = cf.ThreadPoolExecutor(4)
    fut_dns = ex.submit(info_dns, host)
    fut_whois = ex.submit(info_whois, dominio_registrado(host)) if fazer_whois else None

    r = abrir(url)
    final = r['final']
    p_final = urllib.parse.urlsplit(final)
    https = p_final.scheme == 'https'
    fut_tls = ex.submit(info_tls, p_final.hostname, p_final.port or 443) if https else None
    mime = cabecalho(r, 'Content-Type').split(';')[0].strip().lower()
    alertas = []

    url_info = [item('Endereço pedido', alvo), item('Endereço final', final, link=final),
                item('Esquema', p_final.scheme), item('Host', p_final.hostname),
                item('Domínio registrado', dominio_registrado(p_final.hostname) or '—')]
    if p_final.hostname and p_final.hostname.startswith('xn--') or '.xn--' in (p_final.hostname or ''):
        url_info.append(item('Host Unicode', p_final.hostname.encode().decode('idna')))
        alertas.append(alerta('amarelo', 'O endereço usa caracteres Unicode (punycode): confira se não imita outro site.'))
    if p_final.port:
        url_info.append(item('Porta', p_final.port))
    url_info.append(item('Caminho', urllib.parse.unquote(p_final.path) or '/'))
    for k, v in urllib.parse.parse_qsl(p_final.query, keep_blank_values=True):
        url_info.append(item(f'Parâmetro {k}', v))
        if re.match(r'(utm_|fbclid|gclid|mc_eid|igshid|_hs|yclid|msclkid)', k, re.I):
            alertas.append(alerta('info', f'O endereço tem parâmetro de rastreamento ({k}).'))
    if p_final.fragment:
        url_info.append(item('Âncora', p_final.fragment))

    http_itens = [item('Situação', f"{r['status']} {r['motivo']}"), item('Tempo de resposta', f"{r['tempo'] * 1000:.0f} ms"),
                  item('Tipo de conteúdo', cabecalho(r, 'Content-Type') or '—'),
                  item('Tamanho baixado', tamanho_legivel(len(r['corpo'])) + (' (cortado)' if r['truncado'] else ''))]
    redir = [item(f"{c['codigo']}", f"{c['de']} → {c['para']}") for c in r['cadeia']]
    cab = [item(k, v) for k, v in r['cabecalhos']]
    if r['status'] >= 400:
        alertas.append(alerta('vermelho', f"O servidor respondeu {r['status']} {r['motivo']}."))
    if not https:
        alertas.append(alerta('amarelo', 'A página não usa HTTPS: o conteúdo trafega sem criptografia.'))
    if any(c['para'].startswith('http:') for c in r['cadeia']) and url.startswith('https:'):
        alertas.append(alerta('amarelo', 'Um redirecionamento leva de HTTPS para HTTP.'))
    if urllib.parse.urlsplit(url).hostname != p_final.hostname:
        alertas.append(alerta('info', f'Redirecionou para outro host: {p_final.hostname}.'))

    resultado = {
        'ok': True, 'tipo': 'url', 'alvo': final, 'titulo': p_final.hostname, 'subtitulo': f"{r['status']} · {mime or '?'}",
        'mime': mime, 'gps': None, 'miniatura': '', 'resumo': [], 'alertas': alertas, 'secoes': [], 'imagens': [],
    }

    # --- URL que aponta direto para uma mídia: analisa o arquivo
    if mime.startswith(('image/', 'video/', 'audio/')) or mime == 'application/pdf':
        ex_midia = baixar(final, limite=max(LIMITE_IMAGEM, 200 * 1024 * 1024))
        a = analisar_arquivo(ex_midia['arquivo'], origem_url=final, originais=originais)
        resultado.update({k: a[k] for k in ('titulo', 'subtitulo', 'mime', 'gps', 'miniatura', 'arquivoLocal')})
        if a.get('original'):
            resultado['original'] = a['original']
        resultado['resumo'] = a['resumo']
        resultado['alertas'] = a['alertas'] + alertas
        resultado['truncado'] = bool(ex_midia.get('truncado'))
        if ex_midia.get('truncado'):
            resultado['alertas'].append(alerta('info', 'O arquivo é grande e só o começo foi baixado.'))
        resultado['secoes'] = a['secoes']
    else:
        charset = (re.search(r'charset=([\w-]+)', cabecalho(r, 'Content-Type'), re.I) or [None, None])[1]
        bruto = r['corpo']
        if not charset:
            m = re.search(rb'<meta[^>]+charset=["\']?([\w-]+)', bruto[:4096], re.I)
            charset = m.group(1).decode() if m else 'utf-8'
        try:
            html_txt = bruto.decode(charset, 'replace')
        except LookupError:
            html_txt = bruto.decode('utf-8', 'replace')
        leitor = LeitorPagina(final)
        try:
            leitor.feed(html_txt)
            leitor.close()
        except Exception:  # HTML muito quebrado: fica com o que deu para ler
            pass
        titulo = ' '.join(leitor.titulo.split())
        metas = {k.lower(): v for k, v in reversed(leitor.meta)}
        resultado['titulo'] = metas.get('og:title') or titulo or p_final.hostname
        resultado['subtitulo'] = f"{p_final.hostname} · {r['status']} {r['motivo']}"
        desc = metas.get('description') or metas.get('og:description') or metas.get('twitter:description')
        tecs = tecnologias(html_txt, r, leitor)
        resumo = [item('Título', titulo or '—', chave='titulo')]
        if desc:
            resumo.append(item('Descrição', desc[:400], chave='descricao'))
        resumo.append(item('Endereço final', final, link=final, chave='url'))
        resumo.append(item('Situação HTTP', f"{r['status']} {r['motivo']} · {r['tempo'] * 1000:.0f} ms"))
        if r['cadeia']:
            resumo.append(item('Redirecionamentos', len(r['cadeia'])))
        if leitor.lang:
            resumo.append(item('Idioma', leitor.lang))
        for rot, chave in (('Autor', 'author'), ('Site', 'og:site_name'), ('Publicado em', 'article:published_time'),
                           ('Atualizado em', 'article:modified_time'), ('Tipo (Open Graph)', 'og:type')):
            if metas.get(chave):
                resumo.append(item(rot, metas[chave]))
        canon = next((h for rel, h, _ in leitor.links_rel if rel == 'canonical'), '')
        if canon:
            resumo.append(item('Endereço canônico', canon, link=canon))
        if tecs:
            resumo.append(item('Tecnologias', ', '.join(tecs[:12]), chave='tecnologias'))

        imagens, vistos = [], set()
        embutidas = 0
        for img in leitor.imagens:
            if img['url'] == 'data:':
                embutidas += 1
                continue
            if img['url'] in vistos or not img['url'].startswith(('http://', 'https://')):
                continue
            vistos.add(img['url'])
            imagens.append(img)
        prioridade = {'og:': 0, 'twitter:': 0, 'image': 1, 'thumbnail': 1, 'img': 2, 'picture': 2, 'poster': 3,
                      'link para imagem': 3, 'preload': 4, 'fundo CSS': 5}
        imagens.sort(key=lambda i: next((v for k, v in prioridade.items() if i['origem'].startswith(k)), 6))
        imagens = imagens[:300]
        item_imagens = item('Imagens encontradas', len(imagens) + embutidas, chave='imagens')
        resumo.append(item_imagens)
        # mídias também vêm de dados estruturados (VideoObject/AudioObject)
        def nos_jsonld(b):
            if isinstance(b, list):
                for x in b:
                    yield from nos_jsonld(x)
            elif isinstance(b, dict):
                yield b
                for v in b.values():
                    if isinstance(v, (list, dict)):
                        yield from nos_jsonld(v)
        for no in (n for b in leitor.jsonld for n in nos_jsonld(b)):
            tipo_ld = texto(no.get('@type', ''))
            if tipo_ld in ('VideoObject', 'AudioObject', 'Clip'):
                t = 'audio' if tipo_ld == 'AudioObject' else 'video'
                for chave in ('contentUrl', 'embedUrl'):
                    if isinstance(no.get(chave), str):
                        leitor._midia(no[chave], f'JSON-LD {chave}', t, so_embed=chave == 'embedUrl')
                th = no.get('thumbnailUrl')
                for u in (th if isinstance(th, list) else [th]):
                    if isinstance(u, str):
                        leitor._img(u, 'thumbnail')
        midias, vistos_m = [], set()
        for m in leitor.midias:
            if m['url'] not in vistos_m and m['url'] != final:
                vistos_m.add(m['url'])
                midias.append(m)
        midias = midias[:60]
        n_videos = sum(1 for m in midias if m['tipoMidia'] == 'video')
        n_audios = len(midias) - n_videos
        if n_videos:
            resumo.append(item('Vídeos encontrados', n_videos, chave='videos'))
        if n_audios:
            resumo.append(item('Áudios encontrados', n_audios, chave='audios'))

        pagina = [item('Título', titulo or '—'), item('Idioma', leitor.lang or '—'), item('Codificação', charset),
                  item('H1', ' | '.join(' '.join(h.split()) for h in leitor.h1[:5]) or '—')]
        for k, v in leitor.contagem.items():
            pagina.append(item(f'Quantidade de <{k}>', v))
        pagina += [item('Links internos', leitor.links_internos), item('Links externos', leitor.links_externos)]
        if embutidas:
            pagina.append(item('Imagens embutidas (data:)', embutidas))
        metas_itens = [item(k, v) for k, v in leitor.meta if not k.lower().startswith(('og:', 'twitter:', 'article:', 'fb:'))]
        social = [item(k, v) for k, v in leitor.meta if k.lower().startswith(('og:', 'twitter:', 'article:', 'fb:'))]
        rels = [item(rel, f'{h}' + (f'  ({t})' if t else '')) for rel, h, t in leitor.links_rel]
        jsonld = []
        for bloco in leitor.jsonld:
            for no in (bloco if isinstance(bloco, list) else bloco.get('@graph', [bloco]) if isinstance(bloco, dict) else []):
                if isinstance(no, dict):
                    tipo = texto(no.get('@type', '?'))
                    campos = {k: v for k, v in no.items() if not k.startswith('@') and isinstance(v, (str, int, float))}
                    jsonld.append(item(tipo, '; '.join(f'{k}: {v}' for k, v in list(campos.items())[:8])[:800] or '—'))
        scripts_ext = sorted({urllib.parse.urlsplit(s).hostname for s in leitor.scripts_src
                              if s and urllib.parse.urlsplit(s).hostname not in (None, p_final.hostname)})
        if scripts_ext:
            pagina.append(item('Domínios de scripts de terceiros', ', '.join(scripts_ext[:30])))

        seg, faltando = seguranca(r, https)
        if https and faltando >= 4:
            alertas.append(alerta('info', f'Faltam {faltando} de 6 cabeçalhos de segurança comuns.'))
        if metas.get('robots') and 'noindex' in metas['robots'].lower():
            alertas.append(alerta('info', 'A página pede para não ser indexada (robots noindex).'))

        imagens_ok = inspecionar_imagens(imagens, max_exif, baixar_exif, originais)
        item_imagens['valor'] = str(len(imagens_ok) + embutidas)
        midias = inspecionar_midias(midias, 8 if baixar_exif else 0)
        resultado['imagens'] = midias + imagens_ok
        sem_ytdlp = [m for m in midias if m.get('streaming') and not tem('yt-dlp')]
        if sem_ytdlp:
            alertas.append(alerta('info', f'{len(sem_ytdlp)} vídeo(s) ou áudio(s) por streaming ou de plataformas '
                                          '(YouTube, Vimeo…) precisam do yt-dlp para metadados e download.'))
        com_gps = [i for i in resultado['imagens'] if i.get('gps')]
        com_cam = [i for i in resultado['imagens'] if i.get('temCamera')]
        if com_gps:
            alertas.insert(0, alerta('vermelho', f'{len(com_gps)} mídia(s) da página têm localização GPS.'))
        n_orig = [i for i in resultado['imagens'] if i.get('original')]
        if n_orig:
            com_meta = [i for i in n_orig if i['original'].get('temCamera') or i['original'].get('gps')
                        or any(x.get('chave') in ('captura', 'autor') for x in i['original'].get('resumo', []))]
            alertas.insert(0, alerta('amarelo' if com_meta else 'info',
                                     f'Original encontrado no servidor para {len(n_orig)} imagem(ns)'
                                     + (f'; {len(com_meta)} com metadados que a página não mostra.' if com_meta else '.')))
        if com_cam:
            alertas.append(alerta('amarelo', f'{len(com_cam)} imagem(ns) ainda têm os dados da câmera (EXIF não foi limpo).'))
        analisadas = sum(1 for i in imagens_ok if i.get('arquivoLocal'))
        if analisadas < len(imagens_ok):
            alertas.append(alerta('info', f'Metadados lidos de {analisadas} de {len(imagens_ok)} imagens '
                                          '(ajuste o limite nas preferências).'))
        og = next((i for i in imagens_ok if i['origem'].startswith(('og:', 'twitter:')) and i.get('miniatura')), None)
        primeira = og or next((i for i in resultado['imagens'] if i.get('miniatura')), None)
        resultado['miniatura'] = primeira['miniatura'] if primeira else ''
        resultado['resumo'] = resumo
        resultado['secoes'] = [s for s in [
            {'titulo': 'Página', 'itens': pagina},
            {'titulo': 'Metadados (meta)', 'itens': metas_itens},
            {'titulo': 'Redes sociais (Open Graph / Twitter)', 'itens': social},
            {'titulo': 'Dados estruturados (JSON-LD)', 'itens': jsonld},
            {'titulo': 'Links relacionados (<link>)', 'itens': rels},
            {'titulo': 'Vídeos e áudios', 'itens': [item(f"{m['tipoMidia']} · {m['origem']}", m['url'], link=m['url'])
                                                    for m in midias]},
            {'titulo': 'Segurança', 'itens': seg},
        ] if s['itens']]

    resultado['secoes'] = [{'titulo': 'Endereço', 'itens': url_info},
                           {'titulo': 'Resposta HTTP', 'itens': http_itens}] + \
        ([{'titulo': 'Redirecionamentos', 'itens': redir}] if redir else []) + resultado['secoes'] + \
        [{'titulo': 'Cabeçalhos HTTP', 'itens': cab}]
    if fut_tls:
        tls = fut_tls.result()
        if tls['ok']:
            resultado['secoes'].append({'titulo': 'Certificado TLS', 'itens': tls['itens']})
            if tls['dias'] < 15:
                alertas.append(alerta('amarelo', f"O certificado TLS vence em {tls['dias']} dias."))
        else:
            resultado['secoes'].append({'titulo': 'Certificado TLS', 'itens': [item('Erro', tls['erro'])]})
            alertas.append(alerta('vermelho', tls['erro']))
    resultado['secoes'].append({'titulo': 'DNS', 'itens': fut_dns.result()})
    if fut_whois:
        try:
            w = fut_whois.result(timeout=30)
        except cf.TimeoutError:
            w = [item('WHOIS', 'Não respondeu a tempo')]
        if w:
            resultado['secoes'].append({'titulo': 'WHOIS (registro do domínio)', 'itens': w})
            criado = next((i['valor'] for i in w if i['rotulo'] == 'Criado em'), '')
            ano = re.search(r'(19|20)\d{2}', criado)
            m = re.search(r'(\d{4})-?(\d{2})-?(\d{2})', criado)
            if m:
                idade = (time.time() - time.mktime((int(m[1]), int(m[2]), int(m[3]), 0, 0, 0, 0, 0, -1))) / 86400
                if 0 <= idade < 90:
                    alertas.insert(0, alerta('amarelo', f'O domínio foi registrado há só {idade:.0f} dias.'))
            if ano and resultado['tipo'] == 'url':
                resultado['resumo'].append(item('Domínio criado em', criado))
    ex.shutdown(wait=False, cancel_futures=True)
    return resultado


# ------------------------------------------------------------------ entrada
def classificar(alvo: str):
    alvo = alvo.strip().strip('"\'')
    if alvo.startswith('file://'):
        return 'caminho', urllib.parse.unquote(urllib.parse.urlsplit(alvo).path)
    if re.match(r'^https?://', alvo, re.I):
        return 'url', alvo
    caminho = os.path.expanduser(alvo)
    if os.path.exists(caminho):
        return 'caminho', caminho
    if re.match(r'^(www\.)?[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?$', alvo) and not alvo.startswith(('/', '.', '~')):
        return 'url', alvo
    return 'caminho', caminho


def analisar(alvo, max_exif=24, baixar_exif=True, fazer_whois=True, originais=True):
    limpar_cache()
    tipo, valor = classificar(alvo)
    try:
        if tipo == 'url':
            r = analisar_url(valor, max_exif, baixar_exif, fazer_whois, originais)
        elif os.path.isdir(valor):
            r = analisar_pasta(valor, max(max_exif, 200))
        else:
            r = analisar_arquivo(valor)
    except urllib.error.URLError as e:
        r = {'ok': False, 'erro': f'Não foi possível abrir o endereço: {getattr(e, "reason", e)}'}
    except (socket.timeout, TimeoutError):
        r = {'ok': False, 'erro': 'O servidor demorou demais para responder.'}
    except (ValueError, OSError) as e:
        r = {'ok': False, 'erro': str(e)}
    r.setdefault('alvo', valor)
    r['consultadoEm'] = int(time.time())
    r['ferramentas'] = {c: tem(c) for c in ('exiftool', 'ffprobe', 'ffmpeg')}
    return r


def nome_seguro(url, mime=''):
    """Nome de arquivo a partir da URL, com a extensão certa para o conteúdo."""
    p = urllib.parse.urlsplit(url)
    nome = urllib.parse.unquote(p.path.rstrip('/').rsplit('/', 1)[-1]) or p.hostname or 'imagem'
    nome = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', '_', nome).strip(' .') or 'imagem'
    raiz, ext = os.path.splitext(nome)
    ext_mime = mimetypes.guess_extension(mime or '') or ''
    if ext_mime == '.jpe':
        ext_mime = '.jpg'
    if ext_mime and ext.lower() not in (ext_mime, '.jpeg' if ext_mime == '.jpg' else ext_mime, '.jpg' if ext_mime == '.jpeg' else ''):
        nome = (raiz if ext.lower() in ('.php', '.aspx', '.ashx', '') or len(ext) > 6 else nome) + ext_mime
    return nome[:150]


def pasta_downloads():
    try:
        r = subprocess.run(['xdg-user-dir', 'DOWNLOAD'], capture_output=True, text=True, timeout=5)
        pasta = r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pasta = ''
    if not pasta or pasta == os.path.expanduser('~'):
        pasta = os.path.expanduser('~/Downloads')
    return os.path.join(pasta, 'Inspetor de Metadados')


TIPOS = ('imagem', 'video', 'audio')


def tipo_de(img):
    t = img.get('tipoMidia')
    if t:
        return t
    mime = str(img.get('mime', ''))
    return 'video' if mime.startswith('video/') else 'audio' if mime.startswith('audio/') else 'imagem'


def baixar_arquivo(url, destino, limite=LIMITE_MIDIA):
    """Download em blocos direto para o disco (vídeos grandes não passam pela memória)."""
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    req = urllib.request.Request(url, headers={'User-Agent': AGENTE, 'Accept': '*/*'})
    total = 0
    with opener.open(req, timeout=60) as resp, open(destino + '.parte', 'wb') as f:
        mime = resp.headers.get('Content-Type', '').split(';')[0].strip().lower()
        while True:
            bloco = resp.read(1 << 20)
            if not bloco:
                break
            total += len(bloco)
            if total > limite:
                raise OSError(f'maior que {tamanho_legivel(limite)}')
            f.write(bloco)
    os.replace(destino + '.parte', destino)
    return mime


def baixar_com_ytdlp(url, pasta):
    """Baixa vídeo ou áudio de plataforma/streaming com o yt-dlp. Devolve o caminho do arquivo."""
    if not tem('yt-dlp'):
        raise OSError('precisa do yt-dlp (sudo apt install yt-dlp)')
    cmd = ['yt-dlp', '--no-warnings', '--no-playlist', '--no-progress', '--restrict-filenames',
           '-o', os.path.join(pasta, '%(title).120B [%(id)s].%(ext)s'), '--print', 'after_move:filepath', '--', url]
    r = subprocess.run(cmd, capture_output=True, timeout=3600)
    linhas = [x for x in r.stdout.decode('utf-8', 'replace').splitlines() if x.strip()]
    if r.returncode != 0 or not linhas or not os.path.exists(linhas[-1]):
        erro = r.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise OSError(erro[-1] if erro else 'o yt-dlp não baixou')
    return linhas[-1]


def baixar_imagens(resultado, pasta, preferir_original=True, urls=None, icones=False, tipos=TIPOS):
    """Salva em `pasta` as mídias de um resultado (página ou arquivo único), sem alterar os bytes.

    Imagens: usa o original do servidor quando foi encontrado. Vídeos e áudios:
    baixa o arquivo inteiro (ou pelo yt-dlp, se for de plataforma/streaming).
    `urls` limita aos itens com esses endereços (ex.: só os filtrados no app).
    Grava também indice.csv com a origem e os metadados principais de cada arquivo.
    """
    import csv
    if resultado.get('imagens'):
        itens = [i for i in resultado['imagens'] if (urls is None or i['url'] in urls) and tipo_de(i) in tipos]
        if not icones and urls is None and any(i.get('origem') != 'ícone' for i in itens):
            itens = [i for i in itens if i.get('origem') != 'ícone']
    elif resultado.get('arquivoLocal') or str(resultado.get('alvo', '')).startswith('http'):
        itens = [{'url': resultado.get('alvo', ''), 'arquivoLocal': resultado.get('arquivoLocal'),
                  'mime': resultado.get('mime', ''), 'original': resultado.get('original'),
                  'truncado': resultado.get('truncado', False),
                  'resumo': resultado.get('resumo', []), 'gps': resultado.get('gps')}]
    else:
        itens = []
    os.makedirs(pasta, exist_ok=True)
    usados = set(os.listdir(pasta))
    trava = threading.Lock()

    def destino_para(nome):
        with trava:
            return _destino(nome)

    def _destino(nome):
        raiz, ext = os.path.splitext(nome)
        n, final = 1, nome
        while final in usados:
            n += 1
            final = f'{raiz}-{n}{ext}'
        usados.add(final)
        return os.path.join(pasta, final)

    def preparar(img):
        if tipo_de(img) in ('video', 'audio') and (img.get('streaming') or not img.get('arquivoLocal')
                                                   or img.get('truncado')):
            url = img['url']
            try:
                if img.get('streaming'):
                    caminho = baixar_com_ytdlp(url, pasta)
                    usados.add(os.path.basename(caminho))
                    return {'img': img, 'url': url, 'pronto': caminho, 'mime': mimetypes.guess_type(caminho)[0] or '',
                            'original': False}
                destino = destino_para(nome_seguro(url, img.get('mime', '')))
                mime = baixar_arquivo(url, destino)
                return {'img': img, 'url': url, 'pronto': destino, 'mime': mime, 'original': False}
            except Exception as e:  # rede ou yt-dlp
                return {'img': img, 'url': url, 'erro': str(getattr(e, 'reason', e))[:300]}
        o = img.get('original') if preferir_original else None
        fonte = o or img
        url = fonte.get('url', '')
        local = fonte.get('arquivoLocal')
        if not url.startswith('http') and not local:
            return None
        try:
            if not (local and os.path.exists(local)) or fonte.get('truncado'):
                if not url.startswith('http'):
                    return {'img': img, 'erro': 'arquivo não encontrado'}
                r = baixar(url, limite=LIMITE_ORIGINAL)
                if r['status'] >= 400:
                    return {'img': img, 'url': url, 'erro': f"HTTP {r['status']}"}
                local, mime = r['arquivo'], r['mime']
            else:
                mime = fonte.get('mime', '')
        except Exception as e:  # rede
            return {'img': img, 'url': url, 'erro': str(getattr(e, 'reason', e))[:200]}
        return {'img': img, 'url': url or local, 'local': local, 'mime': mime, 'original': bool(o)}

    with cf.ThreadPoolExecutor(4) as ex:
        preparados = [p for p in ex.map(preparar, itens) if p]
    salvos, erros, vistos = [], [], set()
    for p in preparados:
        if p.get('url') in vistos:
            continue  # a mesma imagem em dois tamanhos que levam ao mesmo original
        vistos.add(p.get('url'))
        if p.get('erro'):
            erros.append({'url': p.get('url') or p['img'].get('url'), 'erro': p['erro']})
            continue
        if p.get('pronto'):
            destino = p['pronto']
        else:
            destino = destino_para(nome_seguro(p['url'], p['mime']))
            shutil.copyfile(p['local'], destino)
        img = p['img']
        fonte = img.get('original') if p['original'] else img
        valores = {x.get('chave'): x['valor'] for x in (fonte.get('resumo') or [])}
        gps = fonte.get('gps') or {}
        salvos.append({'arquivo': os.path.basename(destino), 'tipo': tipo_de(img), 'url': p['url'],
                       'miniatura': img.get('url', '') if p['original'] else '',
                       'original': 'sim' if p['original'] else 'não', 'bytes': os.path.getsize(destino),
                       'dimensoes': valores.get('dimensoes', ''), 'camera': valores.get('camera', ''),
                       'captura': valores.get('captura', ''), 'autor': valores.get('autor', ''),
                       'software': valores.get('software', ''),
                       'gps': f"{gps['lat']:.6f}, {gps['lon']:.6f}" if gps.get('lat') is not None else ''})
    if salvos:
        indice = os.path.join(pasta, 'indice.csv')
        novo = not os.path.exists(indice)
        with open(indice, 'a', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=list(salvos[0]))
            if novo:
                w.writeheader()
            w.writerows(salvos)
    return {'ok': bool(salvos) or not erros, 'pasta': pasta, 'salvos': salvos, 'erros': erros,
            'originais': sum(1 for x in salvos if x['original'] == 'sim'),
            'porTipo': {t: sum(1 for x in salvos if x['tipo'] == t) for t in TIPOS}}


def pasta_para(resultado):
    """Subpasta padrão de Downloads para um resultado: site e data."""
    host = urllib.parse.urlsplit(str(resultado.get('alvo', ''))).hostname or 'arquivos'
    return os.path.join(pasta_downloads(), f"{host} {time.strftime('%Y-%m-%d %H%M%S')}")


def remover_metadados(origem, destino):
    """Grava uma cópia sem metadados (mantém a orientação e o perfil de cor)."""
    if not tem('exiftool'):
        raise RuntimeError('Precisa do exiftool: sudo apt install libimage-exiftool-perl')
    if os.path.exists(destino):
        os.remove(destino)
    cmd = ['exiftool', '-all=', '-tagsfromfile', '@', '-Orientation', '-ICC_Profile', '-ColorSpaceTags',
           '-o', destino, '--', origem]
    r = subprocess.run(cmd, capture_output=True, timeout=300)
    if r.returncode != 0 or not os.path.exists(destino):
        raise RuntimeError(r.stderr.decode('utf-8', 'replace').strip() or 'o exiftool não gravou o arquivo')
    return destino


def main(argv=None):
    ap = argparse.ArgumentParser(description='Lê metadados de imagens, vídeos, pastas e URLs e imprime JSON.')
    ap.add_argument('alvo', help='arquivo, pasta ou URL')
    ap.add_argument('--imagens', type=int, default=24, help='quantas imagens de uma página baixar para ler o EXIF')
    ap.add_argument('--sem-exif-imagens', action='store_true', help='só lista as imagens da página, sem baixar')
    ap.add_argument('--sem-whois', action='store_true', help='não consulta o WHOIS do domínio')
    ap.add_argument('--sem-originais', action='store_true',
                    help='não procura no servidor a versão original (com metadados) das miniaturas')
    ap.add_argument('--saida', help='grava o JSON neste arquivo (além de imprimir)')
    ap.add_argument('--origem', help='URL de onde o arquivo foi baixado (só para mostrar)')
    ap.add_argument('--limpar', metavar='DESTINO', help='grava em DESTINO uma cópia do arquivo sem metadados')
    ap.add_argument('--baixar', metavar='PASTA', nargs='?', const='',
                    help='salva as imagens (originais quando houver) em PASTA; sem PASTA, em Downloads/Inspetor de '
                         'Metadados. O alvo pode ser uma URL ou um JSON salvo com --saida')
    ap.add_argument('--so-miniaturas', action='store_true', help='com --baixar: não troca pelo original')
    ap.add_argument('--tipos', default='imagem,video,audio',
                    help='com --baixar: quais mídias (imagem, video, audio; separadas por vírgula)')
    a = ap.parse_args(argv)
    if a.baixar is not None:
        if a.alvo.endswith('.json') and os.path.isfile(a.alvo):
            with open(a.alvo, encoding='utf-8') as f:
                r = json.load(f)
        else:
            r = analisar(a.alvo, max(0, min(a.imagens, 200)), True, False, not a.so_miniaturas)
        if not r.get('ok'):
            print(json.dumps(r, ensure_ascii=False))
            return 1
        pasta = os.path.expanduser(a.baixar) if a.baixar else pasta_para(r)
        tipos = tuple(t.strip() for t in a.tipos.split(',') if t.strip() in TIPOS) or TIPOS
        res = baixar_imagens(r, pasta, not a.so_miniaturas, tipos=tipos)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res['ok'] else 1
    if a.limpar:
        try:
            remover_metadados(os.path.expanduser(a.alvo), os.path.expanduser(a.limpar))
            print(json.dumps({'ok': True, 'arquivo': a.limpar}, ensure_ascii=False))
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            print(json.dumps({'ok': False, 'erro': str(e)}, ensure_ascii=False))
            return 1
        return 0
    if a.origem and os.path.isfile(a.alvo):
        r = analisar_arquivo(a.alvo, origem_url=a.origem, originais=not a.sem_originais)
        r['consultadoEm'] = int(time.time())
    else:
        r = analisar(a.alvo, max(0, min(a.imagens, 200)), not a.sem_exif_imagens, not a.sem_whois,
                     not a.sem_originais)
    saida = json.dumps(r, ensure_ascii=False)
    if a.saida:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(a.saida)) or '.')
        with os.fdopen(fd, 'w') as f:
            f.write(saida)
        os.replace(tmp, a.saida)
    print(saida)
    return 0


if __name__ == '__main__':
    sys.exit(main())
