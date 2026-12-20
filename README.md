# PrtMCP

Servidor MCP para o Claude imprimir direto numa impressora de rede via **IPP**, sem driver e sem o spooler do Windows.
Testado numa **Lexmark X864de** (monocromática, duplex, A4/A3). Outras impressoras IPP podem funcionar, mas não foram testadas.

Exemplos de pedido: *"crie um checklist e imprima em caderninho no A3"* ou *"imprima este PDF em duplex, A4"*.

## Recursos
- Imprime arquivo (PDF, imagem, texto), trecho de HTML (listas, tabelas) ou texto simples.
- **Caderninho**: livreto dobrado. Reordena as páginas, 2 por face em paisagem, frente e verso (borda curta). Dobre as folhas ao meio e empilhe. Papel A3 gera livreto A4; papel A4 gera livreto A5.
- Várias páginas por folha, duplex, cópias, seleção de páginas e os papéis A3, A4, A5, B4, B5, Carta, Ofício e Tabloide.
- Regras de bandeja: bandeja padrão por tamanho de papel (configurável) e uma **bandeja de rascunho** só para um lado (nunca duplex nem caderninho).
- Segurança: acima de **5 páginas/folhas** nada é impresso sem confirmação do usuário (`IMPRESSORA_MAX_FOLHAS`).
- Status da impressora, capacidades, fila, cancelar/pausar/retomar e histórico. Cada trabalho guarda em `impressos/` uma cópia do que foi enviado.
- Saída padrão: raster PCL5 de 1 bit a 600 dpi. `IMPRESSORA_FORMATO=ps` usa PostScript (**não testado** em impressora real).

## Instalação
```
pip install -r requirements.txt
```
Acrescente ao `claude_desktop_config.json` (dentro de `mcpServers`; vírgula só **entre** as entradas, nunca depois da última):
```json
"prtmcp": {
  "command": "python",
  "args": ["C:\\caminho\\para\\prtmcp.py"],
  "env": { "IMPRESSORA_HOSTS": "192.168.0.22" }
}
```
Depois feche o Claude por completo e abra de novo.

## Configuração
| Variável | Significado | Padrão |
|---|---|---|
| `IMPRESSORA_HOSTS` | hosts/IPs da impressora, separados por vírgula, na ordem de tentativa | `192.168.0.22,Genoveva.local,192.168.0.23` (do autor: **troque pelo seu**) |
| `IMPRESSORA_PORTA` | porta IPP | `631` |
| `IMPRESSORA_FORMATO` | `pcl` ou `ps` | `pcl` |
| `IMPRESSORA_MAX_FOLHAS` | páginas/folhas permitidas sem confirmação | `5` |
| `IMPRESSORA_CONFIG` | caminho do JSON de bandejas | `prtmcp.json` ao lado do script |

Copie `prtmcp.exemplo.json` para `prtmcp.json` e descreva as bandejas da **sua** impressora (bandeja padrão por papel, rótulos, bandeja de rascunho). Rode `impressora_status` para ver as bandejas que a sua impressora informa.

## Ferramentas
`impressora_status`, `impressora_capacidades`, `impressora_imprimir_arquivo`, `impressora_imprimir_html`, `impressora_imprimir_texto`, `impressora_pagina_teste`, `impressora_trabalhos`, `impressora_cancelar`, `impressora_cancelar_todos`, `impressora_pausar`, `impressora_retomar`, `impressora_historico`.

## Privacidade
As cópias dos trabalhos (`impressos/`) e o `historico.jsonl` ficam no seu computador, ao lado do script, e não vão para o Git (`.gitignore`). Podem conter tudo o que você imprimiu.

## Limites conhecidos
A margem não imprimível está fixa em 4,23 mm (valor da Lexmark X864de). Digitalizar, copiar e fax não aparecem no IPP. Testado em uma única impressora.

## Licença
MIT.

## Licença

Conteúdo original sob **CC BY‑NC 4.0**: uso livre, inclusive em outros projetos, **desde que citada a origem (Tabajara Labs)** e **sem fins comerciais**. Detalhes em [`LICENCA.md`](LICENCA.md); texto legal em `LICENSE`. Material de terceiros mantém as licenças originais.
