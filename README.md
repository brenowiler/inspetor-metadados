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
| URL de página | Título, descrição, Open Graph, Twitter Cards, JSON-LD, links, tecnologias do site, redirecionamentos, cabeçalhos HTTP, cabeçalhos de segurança, cookies, certificado TLS, DNS, registro do domínio (RDAP/WHOIS) e **todas as imagens da página**, baixadas para ler o EXIF de cada uma |
| URL de imagem ou vídeo | Baixa o arquivo e analisa como acima, mais os dados HTTP |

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
| 🔵 Sem EXIF | JPEG/HEIC sem EXIF: limpo por rede social/mensageiro ou captura de tela |
| 🔵 Miniatura embutida | Pode mostrar a foto antes de um corte |
| 🔵 Credenciais de conteúdo | C2PA presente |
| Página | Sem HTTPS, certificado inválido ou vencendo, domínio registrado há menos de 90 dias, endereço em punycode, parâmetros de rastreamento, erro HTTP |

## O app

- **Abrir:** botão de abrir (arquivo ou pasta), **arrastar** para a janela,
  **Ctrl+V** (arquivo copiado no Arquivos ou texto com caminho/URL), ou
  digitar no campo do topo e apertar Enter.
- **Abas:** *Resumo* (miniatura, alertas, resumo com botão de copiar),
  *Todos os metadados* (todas as seções, com filtro) e *Imagens* (grade das
  imagens da página ou da pasta, com filtro e o botão "Só com câmera ou
  GPS"). Clique numa imagem para ver os metadados dela; a seta volta.
- **Menu:** copiar resumo, exportar JSON, **salvar cópia sem metadados**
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
| Ctrl+Shift+C | Copiar resumo |
| Alt+← ou Backspace | Voltar |

## Na barra superior

Ícone no lado direito da barra. Ao clicar abre um painel com:

- um campo para colar caminho, pasta ou URL, e botões para analisar, colar
  da área de transferência e escolher um arquivo;
- miniatura, título, alertas e resumo (clique numa linha para copiar o
  valor; a do GPS abre o mapa);
- as imagens da página ou da pasta, com as que têm GPS ou câmera primeiro;
  clique numa para analisá-la;
- **Ver tudo**, que abre o app com o mesmo resultado, sem baixar de novo;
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

O `ffmpeg` é opcional (codecs e miniatura de vídeos). Depois:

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
