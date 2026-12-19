# Inspetor de Metadados para GNOME

App de desktop (GTK4 + libadwaita) e extensão para o GNOME Shell (46 a 49)
que mostram os metadados de imagens, vídeos, áudios e pastas, e as
informações e imagens de uma URL. Feito para o Debian 13 com GNOME, funciona
também no Ubuntu 24.04 e mais novos.

| Entrada | O que mostra |
|---|---|
| Imagem (JPEG, PNG, HEIC, WebP, RAW, PSD…) | EXIF, XMP, IPTC, ICC, MakerNotes, câmera, lente, exposição, data de captura, GPS com link para o mapa, software, autor, SHA-256 |
| Vídeo e áudio (MP4, MOV, MKV, WebM, MP3…) | Tudo do exiftool mais os fluxos do ffprobe (codec, resolução, fps, taxa, idioma), GPS de celulares, miniatura |
| Pasta | Todos os arquivos de mídia com miniatura e quais têm GPS ou dados de câmera |
| URL de página | Título, descrição, Open Graph, Twitter Cards, JSON-LD, links, tecnologias do site, redirecionamentos, cabeçalhos HTTP, cabeçalhos de segurança, cookies, certificado TLS, DNS, registro do domínio (RDAP/WHOIS) e **todas as mídias da página** (imagens, vídeos e áudios, inclusive YouTube, Vimeo e outros embutidos), com os metadados de cada uma |
| URL de imagem ou vídeo | Baixa o arquivo e analisa como acima, mais os dados HTTP |

## Recuperar os metadados: o original no servidor

Sites reduzem as fotos para publicar, e a redução apaga o EXIF. Mas o
arquivo enviado costuma continuar no servidor, num endereço que dá para
deduzir do da miniatura. Para cada imagem, o Inspetor tenta esses
endereços, baixa o que existir e compara com a miniatura. Numa página do
g1, por exemplo, nenhuma miniatura tinha EXIF, mas os originais traziam a
câmera, a data e hora da captura, o nome do fotógrafo e o copyright.

| Onde | Miniatura | Original tentado |
|---|---|---|
| Thumbor (Globo/glbimg, UOL…) | `…/540x304/https://servidor/foto.jpg` | `https://servidor/foto.jpg` |
| WordPress | `foto-1024x768.jpg`, `foto-scaled.jpg` | `foto.jpg` (e `.jpg`/`.png` quando a miniatura é WebP) |
| WordPress com Jetpack | `i0.wp.com/site/…/foto-300x200.jpg` | `site/…/foto.jpg` |
| Wikimedia | `/thumb/a/ab/Foto.jpg/800px-Foto.jpg` | `/a/ab/Foto.jpg` |
| Shopify | `produto_800x.jpg` | `produto.jpg` |
| Cloudinary | `/image/upload/w_400,c_fill/v12/foto.jpg` | `/image/upload/v12/foto.jpg` |
| Google (Blogger, googleusercontent) | `/s1600/`, `=w640-h480` | `/s0/`, `=s0` |
| Twitter/X | `?name=small` | `?name=orig` |
| Next.js | `/_next/image?url=/img/foto.jpg&w=1080` | `/img/foto.jpg` |
| Medium | `/v2/resize:fit:1400/foto` | `/v2/foto` |
| Imgix, Squarespace, Akamai… | `?w=800&h=600&q=75` | sem os parâmetros de tamanho |

- Na grade, as imagens com original encontrado ganham um selo azul; o
  alerta e o resumo dizem o que o original tem e a miniatura perdeu, e o
  botão **Ver original** abre a análise completa dele.
- Um original menor que a miniatura, ou idêntico a ela, é descartado.
- Se o servidor recusar o download (401, 403 ou 429), o link do provável
  original aparece no resumo para abrir no navegador.
- Desligue em **Preferências › Procurar a versão original das imagens no
  servidor**, ou com `--sem-originais` no leitor.

## Baixar

Baixa todas as mídias da página: imagens, vídeos e áudios. Os arquivos são
salvos como vieram do servidor, sem recompressão, então os metadados vão
junto. Quando o original de uma imagem foi encontrado, ele é salvo no lugar
da miniatura.

| Mídia na página | Como é achada | Como é baixada |
|---|---|---|
| Imagens | `<img>`, `srcset`, `<picture>`, `og:image`, fundos CSS, links | Direto (o original quando houver) |
| Vídeos e áudios diretos | `<video>`, `<audio>`, `<source>`, `og:video`, `og:audio`, JSON-LD `VideoObject`/`AudioObject`, links para .mp4, .webm, .mp3, .m4a… | Direto, em blocos (até 4 GB por arquivo) |
| Embutidos e streaming | `<iframe>` do YouTube, Vimeo, Dailymotion, Twitch, SoundCloud, Spotify, Instagram, Facebook e TikTok; listas HLS (`.m3u8`) e DASH (`.mpd`) | Pelo `yt-dlp`, que junta vídeo e áudio |

Para os vídeos e áudios diretos, o leitor baixa só os primeiros 8 MB para
ler os metadados (codec, duração, GPS, autor) e fazer a miniatura; o arquivo
inteiro só é baixado quando você pede. Dos embutidos ele mostra título,
canal, data, duração e visualizações pelo `yt-dlp`, sem baixar o vídeo.
Sem o `yt-dlp`, os embutidos aparecem na lista mas não são baixados.

- **Página:** botão **Baixar todas as mídias** (ou **Baixar imagens**,
  quando só há imagens) no resumo, **Menu › Baixar…** ou **Ctrl+D**. Você
  escolhe a pasta e o app cria nela uma subpasta `<site> <data e hora>`
  (sem os ícones do site e sem repetir a mesma imagem em dois tamanhos).
  Na aba *Mídias* dá para filtrar por tipo (imagens, vídeos ou áudios), por
  texto ou só as que têm câmera ou GPS: com um filtro ativo, ou pelo botão
  de download ao lado dos filtros, só o que está na tela é baixado.
- **Imagem ou vídeo de uma URL:** **Baixar** (ou **Baixar original**) pede
  onde salvar o arquivo.
- **Painel da barra:** o botão de download salva em
  `~/Downloads/Inspetor de Metadados/<site> <data e hora>/` e avisa com uma
  notificação com o botão **Abrir pasta**.
- Junto vai o `indice.csv`: arquivo, tipo (imagem, vídeo ou áudio),
  endereço de origem, miniatura, se é o original, tamanho, dimensões,
  câmera, data de captura, autor, software e GPS de cada mídia.

Pela linha de comando:

```bash
python3 metadados.py https://www.exemplo.com.br/noticia --baixar
python3 metadados.py https://www.exemplo.com.br/noticia --baixar ~/Imagens/noticia
python3 metadados.py resultado.json --baixar        # a partir de um JSON salvo com --saida
python3 metadados.py https://www.exemplo.com.br/noticia --baixar --tipos video,audio
```

`--tipos` escolhe o que baixar (`imagem`, `video`, `audio`; o padrão é
tudo). `--so-miniaturas` baixa as imagens como aparecem na página, sem
trocar pelo original.

Quando não há original no servidor, ainda vale tentar: a busca reversa de
imagem (Google Lens, TinEye, Bing) às vezes acha a foto no Flickr ou num
portfólio com o EXIF intacto; a cópia de quem tirou a foto (celular, nuvem,
arquivo enviado "como documento") mantém tudo; e o `photorec` (pacote
`testdisk`) recupera do cartão ou do disco originais apagados, com os
metadados. O "Salvar cópia sem metadados" do próprio app nunca altera o
original.

## Alertas

O resumo destaca o que pode expor alguém ou indicar edição:

| Alerta | Quando |
|---|---|
| 🔴 Localização GPS | O arquivo (ou alguma imagem da página/pasta) tem coordenadas |
| 🟡 Editor de imagem ou vídeo | Photoshop, Lightroom, GIMP, Snapseed, Canva, CapCut… no `Software`/`CreatorTool` |
| 🟡 Histórico de edição | XMP com `History` |
| 🟡 Gerado por IA | `DigitalSourceType` algorítmico ou nomes de geradores nos metadados |
| 🟡 Número de série | Da câmera ou da lente: liga fotos diferentes ao mesmo equipamento |
| 🟡 Autor ou dono | `Artist`, `Creator`, `OwnerName`… |
| 🟡 Extensão falsa | `.png` que na verdade é JPEG, por exemplo |
| 🟡 Imagens da página com EXIF | O site publicou fotos sem limpar os dados da câmera |
| 🟡 Original no servidor | A miniatura não tem metadados, mas o original ainda no servidor tem (🔴 se tiver GPS) |
| 🔵 Sem EXIF | JPEG/HEIC sem EXIF: limpo por rede social/mensageiro ou captura de tela |
| 🔵 Miniatura embutida | Pode mostrar a foto antes de um corte |
| 🔵 Credenciais de conteúdo | C2PA presente |
| Página | Sem HTTPS, certificado inválido ou vencendo, domínio registrado há menos de 90 dias, endereço em punycode, parâmetros de rastreamento, erro HTTP |

## O app

- **Abrir:** botão de abrir (arquivo ou pasta), **arrastar** para a janela,
  **Ctrl+V** (arquivo copiado no Arquivos ou texto com caminho/URL), ou
  digitar no campo do topo e apertar Enter.
- **Abas:** *Resumo* (miniatura, alertas, resumo com botão de copiar),
  *Todos os metadados* (todas as seções, com filtro) e *Mídias* (grade das
  imagens, vídeos e áudios da página ou da pasta, com duração e plataforma
  nos vídeos, filtro por texto e por tipo e o botão "Só com câmera ou
  GPS"). Clique numa mídia para ver os metadados dela; a seta volta.
- **Menu:** baixar, copiar resumo, exportar JSON, **salvar cópia sem metadados**
  (mantém orientação e perfil de cor), abrir com o app padrão,
  preferências e limpar o cache.
- **Integração:** aparece no menu de aplicativos, em **Abrir com** para
  imagens, vídeos e pastas, e em **clique direito › Scripts › Inspecionar
  metadados** no Arquivos.

| Atalho | Ação |
|---|---|
| Ctrl+O | Abrir arquivo |
| Ctrl+L | Ir para o campo de endereço |
| Ctrl+V | Analisar a área de transferência |
| Ctrl+S | Exportar JSON |
| Ctrl+D | Baixar (mídias da página ou o arquivo) |
| Ctrl+Shift+C | Copiar resumo |
| Alt+← ou Backspace | Voltar |

## Na barra superior

Ícone no lado direito da barra. Ao clicar abre um painel com:

- um campo para colar caminho, pasta ou URL, e botões para analisar, colar
  da área de transferência e escolher um arquivo;
- miniatura, título, alertas e resumo (clique numa linha para copiar o
  valor; a do GPS abre o mapa);
- as mídias da página ou da pasta (vídeos e áudios com o selo ▶ ou ♪), com
  as que têm GPS ou câmera primeiro; clique numa para analisá-la;
- **Ver tudo**, que abre o app com o mesmo resultado, sem baixar de novo;
- **Baixar** (ícone de download), que salva todas as mídias em Downloads;
- as análises recentes.

| Clique / tecla | Ação |
|---|---|
| Esquerdo | Abre o painel |
| Do meio | Analisa o que estiver na área de transferência |
| Direito | Abre o último resultado no app |
| Super+Shift+I | Analisa a área de transferência e abre o painel |

Fluxo rápido: copie um arquivo no Arquivos (Ctrl+C) ou um link no navegador
e clique com o botão do meio no ícone (ou Super+Shift+I). Com o painel
fechado, chega uma notificação com os alertas e o ícone fica vermelho ou
amarelo até você abrir o painel.

## Instalação

Dependências (todas nos repositórios do Debian):

```bash
sudo apt install python3-gi gir1.2-adw-1 libimage-exiftool-perl ffmpeg
```

O `ffmpeg` é opcional (codecs e miniatura de vídeos). Para ler e baixar
vídeos embutidos (YouTube, Vimeo, Instagram…) e transmissões HLS, instale
também o `yt-dlp`. O pacote do Debian costuma ficar defasado em relação aos
sites, então prefira a versão do `pipx`:

```bash
sudo apt install pipx
```

```bash
pipx install yt-dlp
```

Depois:

```bash
git clone https://github.com/brenowiler/inspetor-metadados.git ~/inspetor-metadados
```

```bash
~/inspetor-metadados/install.sh
```

O instalador coloca o app em `~/.local/share/inspetor-metadados`, o
comando `inspetor-metadados` em `~/.local/bin`, o atalho do menu e o
script do Arquivos, e a extensão em
`~/.local/share/gnome-shell/extensions/inspetor-metadados@b1n`. Nada vai
para fora do seu `$HOME`.

No Wayland o GNOME só carrega uma extensão nova no login: depois da
primeira instalação, saia e entre de novo.

Só o app, sem a extensão: `./install.sh --sem-extensao`.
Para atualizar: `cd ~/inspetor-metadados && git pull && ./install.sh`.
Para remover: `~/inspetor-metadados/install.sh --remove`.

## Configuração

No app, **Menu › Preferências** (vale também para o painel da barra):

| Opção | Padrão | O que faz |
|---|---|---|
| Imagens baixadas para ler os metadados | `24` | Quantas imagens de uma página baixar para ler o EXIF (0 só lista) |
| Consultar o registro do domínio | ligado | RDAP/WHOIS: titular, registrador, datas, DNS |
| Procurar a versão original das imagens | ligado | Tenta o original de cada miniatura no servidor (até 60 MB cada) |

Na extensão, pelo app **Extensões** (engrenagem) ou
`gnome-extensions prefs inspetor-metadados@b1n`:

| Opção (gsettings) | Padrão | O que faz |
|---|---|---|
| `notificar` | `true` | Notifica quando a análise termina com o painel fechado |
| `tamanho-historico` | `8` | Quantas análises recentes guardar (0 desliga) |
| `atalho` | `['<Super><Shift>i']` | Atalho que analisa a área de transferência |

```bash
gsettings --schemadir ~/.local/share/gnome-shell/extensions/inspetor-metadados@b1n/schemas \
  set org.gnome.shell.extensions.inspetor-metadados atalho "['<Super><Alt>m']"
```

## Como funciona

O mesmo leitor, `metadados.py`, serve o app e a extensão. Ele só usa a
biblioteca padrão do Python e chama o `exiftool` e o `ffprobe`; imprime um
JSON com `resumo`, `alertas`, `secoes`, `imagens` e `gps`.

```bash
python3 metadados.py foto.jpg | python3 -m json.tool | less
python3 metadados.py https://www.exemplo.com.br/noticia --imagens 50
python3 metadados.py ~/Imagens/viagem
python3 metadados.py foto.jpg --limpar foto-sem-metadados.jpg
```

- **Páginas:** lê o HTML (até 5 MB), junta imagens de `<img>`, `srcset`
  (o maior candidato, que costuma guardar mais metadados), `<picture>`,
  `og:image`, `twitter:image`, ícones, pôsteres de vídeo, fundos CSS e
  links para imagens. As primeiras N são baixadas em paralelo (até 25 MB
  cada) e passam por um único `exiftool` em lote. Um link que devolve
  HTML em vez de imagem é descartado.
- **Vídeos e áudios:** de arquivos diretos, baixa os primeiros 8 MB (pedido
  `Range`) e passa pelo `exiftool` e pelo `ffprobe`; de embutidos e HLS,
  pede os dados ao `yt-dlp -J` sem baixar o vídeo.
- **TLS:** a verificação de certificado nunca é desligada; um certificado
  inválido vira alerta vermelho.
- **Domínio:** consulta primeiro o RDAP (HTTPS, via rdap.org, que encaminha
  ao registro: Verisign, Registro.br…) e, se não houver, o WHOIS clássico
  na porta 43.
- **Cache:** downloads e miniaturas ficam em `~/.cache/inspetor-metadados`
  e são apagados depois de 2 dias (ou pelo menu do app).

## Arquivos

| Arquivo | Função |
|---|---|
| `metadados.py` | Leitor: arquivos, pastas e URLs; imprime JSON |
| `inspetor.py` | App GTK4/libadwaita |
| `install.sh` | Instala, atualiza ou remove o app e a extensão |
| `gnome/inspetor-metadados@b1n/` | Extensão do GNOME Shell (barra, painel, notificações, atalho e preferências) |
