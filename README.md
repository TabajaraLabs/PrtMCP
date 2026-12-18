# PrtMCP

An MCP server that lets Claude print straight to a network printer over **IPP** — no driver, no Windows spooler.
Tested on a **Lexmark X864de** (monochrome, duplex, A4/A3). Other IPP printers may work; they are untested.

Ask things like *"make a checklist and print it as a booklet on A3"* or *"print this PDF, duplex, A4"*.

## Features
- Print a PDF/image/text file, an HTML snippet (lists, tables) or plain text.
- **Booklet mode ("caderninho")**: reorders pages, two per face, landscape, duplex short-edge. Fold the sheets in half and stack them. A3 paper gives an A4 booklet, A4 paper gives an A5 booklet.
- N-up (several pages per sheet), duplex, copies, page selection, A3/A4/A5/B4/B5/Letter/Legal/Tabloid.
- Tray rules: configurable default tray per paper size, plus a **scrap-paper tray** that is single-sided only (never duplex/booklet).
- Safety: anything above **5 pages/sheets** is not printed until the user confirms (`IMPRESSORA_MAX_FOLHAS`).
- Printer status, capabilities, job list, cancel/pause/resume, and a print history. Every job keeps a copy of what was sent in `impressos/`.
- Output is rasterized to 1-bit PCL5 at 600 dpi by default (`IMPRESSORA_FORMATO=ps` for PostScript — **untested** on real hardware).

## Install
```
pip install -r requirements.txt
```
Add to your Claude Desktop config (`mcpServers`; commas go **between** entries, never after the last one):
```json
"prtmcp": {
  "command": "python",
  "args": ["C:\\path\\to\\prtmcp.py"],
  "env": { "IMPRESSORA_HOSTS": "192.168.0.22" }
}
```
Restart Claude completely afterwards.

## Configuration
| Variable | Meaning | Default |
|---|---|---|
| `IMPRESSORA_HOSTS` | comma-separated printer hosts/IPs, tried in order | `192.168.0.22,Genoveva.local,192.168.0.23` (the author's — **change it**) |
| `IMPRESSORA_PORTA` | IPP port | `631` |
| `IMPRESSORA_FORMATO` | `pcl` or `ps` | `pcl` |
| `IMPRESSORA_MAX_FOLHAS` | pages/sheets allowed without confirmation | `5` |
| `IMPRESSORA_CONFIG` | path of the tray config JSON | `prtmcp.json` next to the script |

Copy `prtmcp.exemplo.json` to `prtmcp.json` and describe **your** trays (default tray per paper size, labels, scrap tray). Run `impressora_status` to see which trays your printer reports.

## Tools
`impressora_status`, `impressora_capacidades`, `impressora_imprimir_arquivo`, `impressora_imprimir_html`, `impressora_imprimir_texto`, `impressora_pagina_teste`, `impressora_trabalhos`, `impressora_cancelar`, `impressora_cancelar_todos`, `impressora_pausar`, `impressora_retomar`, `impressora_historico`.

Tool names, messages and docstrings are in Portuguese (the author's language).

## Privacy
Copies of printed jobs and `historico.jsonl` are stored locally next to the script and are git-ignored. They can contain whatever you printed.

## Known limits
The printer's non-printable margin is hard-coded to 4.23 mm (Lexmark X864de). Scanning/copy/fax are not exposed via IPP. Only tested on one printer.

---

# PrtMCP (português)

Servidor MCP para o Claude imprimir direto numa impressora de rede via IPP, sem driver. Testado na Lexmark X864de.

- **Caderninho**: livreto dobrado (4 páginas por folha). Papel A3 → livreto A4; A4 → A5.
- **Bandejas configuráveis** em `prtmcp.json` (veja `prtmcp.exemplo.json`), incluindo uma bandeja de rascunho só de um lado.
- **Pede confirmação** acima de 5 páginas/folhas.
- Instalação: `pip install -r requirements.txt`, adicione o `prtmcp` ao `claude_desktop_config.json` (vírgula só entre as entradas, nunca depois da última) e reinicie o Claude por completo.
- Defina `IMPRESSORA_HOSTS` com o IP da **sua** impressora.

Licença MIT.
