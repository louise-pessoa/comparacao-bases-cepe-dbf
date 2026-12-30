# Uso

Como rodar cada modo, o que ele mostra e o que fazer quando algo dá errado. Todos os comandos são rodados da raiz do
repositório (`python main.py ...`, ou `dbf-cepe ...` com o pacote instalado).

## Instalação: detalhes

- As versões das dependências diretas ficam fixas em `requirements*.txt`, para a instalação ser reproduzível. O
  Dependabot propõe atualizações semanais por pull request.
- `pyproject.toml` guarda a versão mínima do Python e a configuração do pytest e do ruff.
- **WSL2:** mantenha o repositório no sistema de arquivos do Linux (por exemplo, `~/projetos`), não em `/mnt/c`. O
  drive da base precisa estar montado: `sudo mount -t drvfs G: /mnt/g`.
- **Pacote instalado:** use sempre `pip install -e .` na pasta do repositório. O `.env` e a pasta `dados/` são
  procurados na raiz do repositório.

## Como ler a saída

O terminal e o `logs/pipeline.log` mostram os mesmos blocos. A única diferença é que, no `.log`, cada linha de conteúdo
começa com a data e a hora (`2026-11-27 10:15:02 | ...`), e cada rodada vem depois de duas linhas em branco, para
separar uma execução da outra.

```
---------- SEPARAR CADERNOS (GRAVAR) — 27/11/2026 10:15:02 ----------
2 caderno(s) em dados/cadernos; grava os inéditos em pendentes.

---- 20260626_PoderExecutivo.pdf (1 p., 3 ato(s)) ----
Decreto 60903.pdf | p. 1 | AUTORIZACAO_PROIND | PROIND | INÉDITO (gravado em pendentes: ...)
Decreto 60905.pdf | p. 1 | CONCESSAO | PRODEPE | REVISÃO MANUAL (reprovado no critério de leitura: sem fecho; não gravado)
    [AVISO] reprovado no critério de leitura (sem fecho) em todos os níveis; revisão manual

-------------------------- AVISOS E ERROS (1) --------------------------
[AVISO] 20260626_PoderExecutivo.pdf | Decreto 60905.pdf | reprovado no critério de leitura (sem fecho) ...

------------------------------- RESUMO ---------------------------------
Total: 2 caderno(s), 13 ato(s).
    8  fora do escopo da DBF
    3  INÉDITO
Duração: 0.5 s
```

- **Rodada:** o título traz o modo e a data e hora de início. Logo abaixo vêm os parâmetros (pastas, simulação, OCR).
- **Blocos:** cada bloco abre com `---- título ----` (um caderno, os PDFs do lote, os cadernos que ficam na limpeza) e
  termina com uma linha em branco.
- **`[AVISO]` e `[ERRO]`:** no terminal, saem também em amarelo e vermelho (sem cor quando a saída vai para um arquivo
  ou com a variável `NO_COLOR` definida). O aviso de um ato ou PDF sai recuado, logo abaixo da linha dele, assim como as
  diferenças de texto e as renomeações na base.
- **`AVISOS E ERROS (n)`:** repete, no fim da rodada, todos os avisos e erros, com o caderno e o ato na frente. Basta ler
  esse bloco para saber o que conferir. Não aparece quando não há nenhum.
- **No lote,** os PDFs que vão para `erros` ou para `conferir duplicata` saem como `[AVISO]`, porque pedem uma ação, e a
  falha ao gravar na base sai como `[ERRO]`.
- Erros que encerram o programa (configuração inválida, caderno inexistente...) saem como `[ERRO]` no stderr e também
  vão para o `.log`.
- `--catalogar`, `--verificar-ocr` e as ferramentas de `ferramentas/` usam os mesmos títulos e marcadores, mas só no
  terminal (não gravam no `.log`).

## Etapa 1: baixar os cadernos (`--baixar`)

```bash
python main.py --baixar --de 2026-10-01 --simular                       # mostra o que baixaria; sem rede
python main.py --baixar --de 2026-10-01 --ate 2026-10-20
python main.py --baixar --de 2020-04-01 --ate 2020-04-30                # período antigo: a fonte sai da data
```

Só o caderno completo do dia é baixado, não os arquivos isolados por órgão. Os decretos sempre estão no caderno, e assim
nenhum decreto chega duas vezes.

- `--ate` é opcional; o padrão é hoje.
- **A fonte sai da data** (decisão de 10/12/2026), sem precisar de `--fonte`; um período que atravessa um corte é
  dividido e cada trecho usa a sua:
  - de 01/2004 a 05/2026, `s3` (bucket histórico): Poder Executivo, Executivo Extra e Poder Legislativo
    (`AAAAMMDD_PoderExecutivo.pdf` e assim por diante);
  - de 06/2026 em diante, `resumo` (site atual, `diariooficial.cepe.com.br/.../resumoDiario/AAAA-MM-DD/`): o caderno do
    dia e a edição extra (`AAAAMMDD_ResumoDiario.pdf`, `AAAAMMDD_ResumoDiarioExtra.pdf`);
  - antes de 2004 não há PDF: o `--baixar` pula esses dias com um aviso (sai com 1 se o período for só deles) e indica o
    `ferramentas.lote_historico`, que baixa do acervo digitalizado.
- `--fonte s3` ou `--fonte resumo` força uma fonte para o período inteiro (para testes). Não misture as duas no mesmo
  período: o mesmo dia seria baixado duas vezes.
- `dados/cadernos/manifesto.json` registra o que já veio; rodar de novo não baixa outra vez. Um dia sem edição (resposta
  403 ou 404) não é registrado e é consultado de novo na próxima execução.
- Ctrl+C interrompe sem deixar arquivo parcial.

### Problemas de rede

- **Sem conexão** (timeout, proxy, firewall): o programa tenta 2 vezes cada caderno. Depois de 2 cadernos seguidos sem
  conexão, cancela o resto do período e termina com código 1.
- **O navegador abre o link e o Python não:** a rede deve exigir um proxy automático (PAC ou WPAD). Coloque
  `HTTPS_PROXY=auto` no `.env`: a cada captura o programa pergunta ao Windows qual é o proxy para o site da CEPE, então a
  porta pode mudar entre sessões. Se o Windows não indicar proxy, a captura segue direto; se a consulta falhar, o log
  avisa e a captura segue sem proxy explícito.
- **Proxy fixo:** `HTTPS_PROXY=http://127.0.0.1:9000`. Para descobrir o endereço:
  `([System.Net.WebRequest]::GetSystemWebProxy().GetProxy([uri]"https://diariooficial.cepe.com.br/")).AbsoluteUri`.
  Não coloque senha nessa linha.
- **`HTTPS_PROXY` definido na janela do PowerShell** vale mais que o `.env` e, com uma porta antiga, faz a captura (e o
  Git) falhar. Apague com `Remove-Item Env:HTTPS_PROXY`.
- **`CERTIFICATE_VERIFY_FAILED ... Missing Authority Key Identifier`** (Python 3.13 ou mais novo, com proxy que inspeciona
  o HTTPS): coloque `SSL_ESTRITO=nao` no `.env`. Isso desliga só a checagem de conformidade do certificado; a cadeia de
  confiança e o nome do servidor continuam sendo verificados.

### Limitações da captura

- **Download truncado:** os PDFs da CEPE têm dados depois do último `%%EOF`, e o PyMuPDF os marca como "reparados" mesmo
  íntegros. Por isso a etapa 1 confere o tamanho recebido contra o `Content-Length` e recusa respostas sem esse
  cabeçalho.
- **Endereços:** os da fonte `s3` foram conferidos de janeiro a maio de 2026 (Executivo) e até 2025 (Extra e
  Legislativo), mas responderam 403 de 19 a 22/10/2026. Os da fonte `resumo` foram vistos de julho a outubro de 2026 e
  ainda precisam ser confirmados na rede da DBF. Se nenhum caderno for encontrado em 5 ou mais consultas, o log avisa.
  Nesse caso, copie o endereço do PDF de um caderno recente no site e ajuste `Caderno.modelo_url` em `captura.py`. Nem
  todo dia tem edição extra.
- **403:** o S3 (e talvez o site da CEPE) responde 403 para arquivo inexistente. Por isso 403 é lido como "sem edição" e
  não se distingue de um bloqueio real. Além do aviso acima, o log avisa de **possível bloqueio** quando dias que
  deveriam ter edição (terça a sábado) respondem só 403: na hora, ao chegar a 3 dias seguidos, e no fim do download,
  se houver 3 ou mais seguidos ou se pelo menos 25% desses dias (no mínimo 5) derem só 403. Feriados explicam 1 ou 2
  dias, não isso. Nesse caso, espere algumas horas (ou até o dia seguinte), reduza o volume e rode o mesmo período de
  novo: dias sem edição não vão para o manifesto. O `lote_historico` para nesse caso (ver "Vários meses de uma vez").
  Segunda e domingo não contam, e um dia com algum caderno encontrado também não (a Extra e o Legislativo faltam com
  frequência). Uma **lacuna** do S3 também não conta: 3 ou mais dias seguidos só com 403 seguidos de um dia com
  caderno, porque o servidor voltou a entregar logo depois. Por exemplo, o S3 não tem 21 a 27/02/2004, a semana do
  Carnaval, e 28/02 está lá. Por isso o `lote_historico` só interrompe o mês na hora com 8 dias seguidos só com 403.
  E, antes de interromper (e no fim do mês, com 3 ou mais seguidos), pede de novo o caderno mais recente que o servidor
  entregou: se vier, é lacuna, os dias ficam anotados como tal e o download segue. Só um servidor que recusa até o que
  já entregou é tratado como bloqueio. O S3 de 2004 tem lacunas longas: de abril, só 01/04 e 17/04, e nada de 20/04 a
  07/05. O acervo digitalizado (acervo.sdoe.com.br) termina em 2003-12, então esses dias não estão em nenhuma das duas
  fontes.
- **Anos antigos (`--fonte s3`):** o S3 responde de 2025 até pelo menos 2005. Não há caderno às segundas-feiras (o
  Diário sai de terça a sábado), e algumas Extras não estão no S3 (por exemplo, 14/03/2020). Para baixar um período
  antigo sem misturar com `dados/cadernos`, defina `PASTA_CADERNOS` só para aquela execução (cada pasta tem o próprio
  manifesto). Antes de 2020 há problemas de leitura: [`funcionamento.md`](funcionamento.md#cadernos-antigos-ano-limite).
- **Antes de 2004 não há PDF:** o S3 só tem cadernos a partir de 01/01/2004 (conferido em 10/12/2026: nenhum dia de
  1999 a 2003). As edições antigas estão só no acervo digitalizado (páginas escaneadas, sem texto), que o
  `lote_historico` usa sozinho nesses meses: ver `ferramentas.acervo_sdoe` em "Ferramentas".
- **Caderno republicado no mesmo endereço** não é baixado de novo, porque o manifesto só guarda o que já veio. Para
  rebaixar, apague a entrada dele no manifesto.

## Lote histórico

Para gravar na base os decretos de meses anteriores a 2026:

- **Um mês por vez, em ordem cronológica** (do mais antigo para o mais novo), para a publicação original chegar
  antes da republicação.
- **A fonte sai da data** (o S3 até 05/2026). O S3 tem os cadernos de 2004 a 2025, mas o pipeline só lê corretamente a partir de **2020**
  ([`funcionamento.md`](funcionamento.md#cadernos-antigos-ano-limite)).
- **Cada mês na própria pasta, dentro da pasta do ano** (`dados\historico\AAAA\AAAA-MM`, ex.: `dados\historico\2020\2020-02`),
  com `PASTA_CADERNOS` definido só para o download. Assim o mês não se mistura com `dados\cadernos`, cada pasta tem o
  próprio manifesto, e os 27 anos do histórico não ficam em centenas de pastas lado a lado. Até 17/11/2026 os meses
  ficavam direto em `dados\historico\AAAA-MM`; para mover essas pastas para o formato novo (nada se perde: os
  manifestos guardam só o nome dos cadernos):

```powershell
python -m ferramentas.lote_historico --reorganizar             # mostra o que seria movido
python -m ferramentas.lote_historico --reorganizar --executar  # move
```

  O `lote_historico` não começa enquanto houver pasta no formato antigo, para não baixar de novo um mês que já existe.
  Se o mês já existe na pasta do ano (foi baixado de novo numa pasta solta), o `--reorganizar` junta as duas:
  move os arquivos novos, apaga as cópias idênticas (mesmo SHA-256), combina os manifestos (o mesmo caderno nos dois,
  com o mesmo arquivo, fica com o processamento de quem o tem e a data do primeiro download) e descarta a simulação da
  limpeza (rode o `--limpar-cadernos --simular` de novo). Com qualquer conflito (o mesmo nome com outro conteúdo, o
  mesmo caderno com dados diferentes nos dois manifestos, uma subpasta), a pasta solta fica como está e o motivo é
  mostrado. Desde 18/11/2026, `PASTA_CADERNOS` apontando para uma pasta de mês solta (`dados\historico\AAAA-MM`) é
  recusado com a indicação do caminho certo.

Em PowerShell, para fevereiro de 2020:

```powershell
$mes = "2020-02"; $de = "2020-02-01"; $ate = "2020-02-29"
$pasta = "dados\historico\$($mes.Substring(0,4))\$mes"   # dados\historico\2020\2020-02

$env:PASTA_CADERNOS = $pasta
python main.py --baixar --de $de --ate $ate
Remove-Item Env:PASTA_CADERNOS

python main.py --separar $pasta --comparar
python main.py --separar $pasta | Select-String "reprovado no crit"
python main.py --separar $pasta --gravar
python main.py --simular
python main.py
python main.py --conferir --simular
python main.py --conferir
python main.py --limpar-cadernos $pasta --simular
python main.py --limpar-cadernos $pasta
```

O que conferir em cada passo:

| Passo | O que olhar |
|---|---|
| `--baixar` | o resumo: "baixado" e "sem edição nesse dia" (feriados, domingos, segundas e dias sem Extra). Nenhum baixado no mês inteiro é problema de rede ou de proxy (ver "Problemas de rede") |
| `--separar --comparar` | o bloco "COMPARAÇÃO COM A BASE": idênticos, de 99% a menos de 100% (vão para conferência), abaixo de 95% (investigar antes de gravar) e "PDF da base não lido" (base em imagem) |
| `Select-String "reprovado no crit"` | nenhuma linha. Se aparecer um decreto reprovado que não esteja "fora do escopo da DBF", apague o PDF dele em `dados\pendentes` depois do `--gravar`. A busca é sem acento por causa da codificação do console |
| `--gravar` | nenhum "não puderam ser gravados em pendentes" |
| `--simular` | o que vai para a base ("normalizado e armazenado na DBF") e o que vai para conferência |
| `--conferir` | decidir cada PDF (usar o Diário ou manter a base) |

Para o console mostrar os acentos, rode antes, na mesma janela: `$env:PYTHONUTF8 = "1"` e
`[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`. Depois do `--conferir`, apague os cadernos do mês com
`--limpar-cadernos` ([abaixo](#limpeza-dos-cadernos---limpar-cadernos)); o manifesto da pasta guarda o que foi baixado
e o que foi feito com cada caderno.

### Vários meses de uma vez (`ferramentas.lote_historico`)

```powershell
python -m ferramentas.lote_historico --de 2020-03 --ate 2020-12              # baixa, separa e simula; nada vai para a base
python -m ferramentas.lote_historico --de 2020-03 --ate 2020-12 --executar   # o mesmo, gravando na base
python main.py --conferir                                                     # no fim, decide o que foi para conferência
```

Primeiro **baixa todos os meses**; depois roda os outros passos acima mês a mês, em ordem. O download e o processamento
são independentes: um problema no processamento (ou no download de um mês) não impede o download dos outros meses, e a
data de sincronização dos cadernos não atrasa por causa de um mês travado. As duas fases também rodam separadas:

```powershell
python -m ferramentas.lote_historico --de 2026-12 --ate 2026-12 --so-baixar                  # só baixa (ex.: todo dia)
python -m ferramentas.lote_historico --de 2026-11 --ate 2026-12 --so-processar --executar    # só processa o que já foi baixado
```

- `--so-baixar` baixa cada mês nas pastas `dados\historico\AAAA\AAAA-MM` e **nunca para** num mês com problema: segue
  para o próximo e, no fim, lista os meses com falha (código de saída 1; rode de novo, o manifesto não baixa o que já
  veio). Não precisa de `PASTA_DBF` nem de `dados\pendentes` vazio, e não se combina com `--executar`.
- `--so-processar` não acessa a rede: usa os cadernos que já estão na pasta de cada mês. Mês sem caderno na pasta para
  a sequência ("baixe antes"). Como não sabe se o download do mês ficou completo, rode o `--so-baixar` até sair sem
  falhas antes de processar.
- Sem nenhum dos dois, um mês cujo download teve falha para o processamento nesse mês (os anteriores são processados).
  Sobra em `dados\pendentes` ou falta de `PASTA_DBF` não impedem o download: só o processamento não começa.
- **Possível bloqueio do servidor** (muitos dias com edição respondendo só 403; ver "403" na etapa 1) é a exceção ao
  "nunca para": no 5º dia com edição seguido só com 403, o download do mês para na hora, e os meses seguintes não são
  baixados (vale também para o `--automatico`, sem contar como falha na fila). Espere algumas horas (ou até o dia
  seguinte) e rode de novo a partir do mês que parou. No acervo digitalizado, o mesmo vale para HTTP 403 ou 429 e para o
  site fora do ar (sem resposta ou com erro 5xx depois de todas as tentativas).
- Não rode o `--so-baixar` e o processamento do mesmo mês ao mesmo tempo: os dois gravam o manifesto da pasta.

O processamento **para antes de gravar o mês** no primeiro sinal de problema:

- o download não trouxe nenhum caderno, ou houve falha ou falta de conexão;
- o download indicou **possível bloqueio** do servidor (muitos dias com edição respondendo só 403; ver "403" na etapa 1);
- um decreto da DBF foi reprovado no critério de leitura (texto cortado ou misturado);
- um decreto da DBF que a base já tem ficou abaixo de 95% de similaridade (não vale para a base em imagem lida por
  OCR: ali, a diferença que o OCR não explica manda o decreto para "conferir duplicata", sem parar o lote; nem para o
  arquivo da base que o registro de publicações dá como gravado pelo lote: a regra 6 da republicação, abaixo, cuida
  dele);
- algum decreto não pôde ir para `dados\pendentes`;
- a simulação do lote mandaria algo para erros ou para OCR, ou falharia ao gravar.

O processamento também não começa se `dados\pendentes` tiver sobra de uma rodada anterior. O que vai para "conferir
duplicata" não para a sequência: fica para o `--conferir`, no fim. **A fonte sai do mês, sem opção** (decisão de
10/12/2026): o acervo digitalizado antes de 2004, `s3` de janeiro de 2004 a maio de 2026, o site atual depois. O mês do
acervo (sem PDF no site) só baixa as páginas escaneadas do Poder Executivo e faz o OCR (`ferramentas.acervo_sdoe`, em
"Ferramentas"), na fase de download (também com `--so-baixar`): **primeiro o download de todos os meses, depois o OCR**
dos meses do acervo, só com o que está na pasta (decisão de 14/12/2026). Fica em `dados\historico\AAAA\AAAA-MM` um PDF
pesquisável e um `.txt` por dia e o `conferencia.csv` (os CNPJs e CACEPEs dos decretos conferidos pelo dígito
verificador), o resumo mostra os decretos achados e quantos números estão para revisar (confira-os um por um com
`python -m ferramentas.conferir_acervo`, em ["Conferência dos números do OCR do acervo"](#conferência-dos-números-do-ocr-do-acervo-conferir_acervo)),
e **nada vai para a base, com ou sem `--executar`**. Um erro do OCR não para o download nem conta como falha de download: o resumo diz `baixado; OCR
PENDENTE` e os dias sem OCR são refeitos na rodada seguinte do download automático, ou com `--so-processar` (que, no mês
do acervo, faz o OCR que falta, sem rede), sem baixar de novo. O OCR lê várias páginas ao mesmo tempo
(`OCR_PROCESSOS` no `.env`; em branco, metade dos processadores lógicos). A página que passa do tempo do OCR (120 s) é
lida de novo no fim do mês, com até 300 s; se falhar de novo, entra no PDF sem texto e vai para o `conferencia.csv` como
`PÁGINA` a revisar. Quando mais de uma página de um dia passa do tempo, o PC não está dando conta: dali em diante, o OCR
lê metade das páginas por vez (decisão de 16/12/2026; antes, centenas de páginas passavam do tempo e eram relidas uma
por uma, e a rodada de 15/12 levou 9h23). O mês ganha um aviso só, com quantas páginas passaram do tempo e com quantas
páginas por vez o OCR terminou: se for sempre bem menos que o começo, diminua o `OCR_PROCESSOS`. O dia já baixado por
completo (anotado em `dias_do_acervo.json`, com todas as páginas na pasta) nem é consultado no acervo, e a conexão que
cai sem resposta, ou que recebe erro 5xx do site (como o `503 Service Unavailable` de 16 e 17/12/2026), é tentada
de novo depois de 15 s, 1 min e 3 min (ou do `Retry-After` que o site pedir, até 10 min). Se o site continuar fora
do ar num mês, a rodada **tenta o mês seguinte** para saber se é o site todo ou só aquele mês. Se o seguinte responde,
o erro era do mês: ele fica pendente e conta como falha comum (e, depois de 3, vai para a issue de download manual),
e a rodada segue com os outros. Só com **dois meses seguidos** sem resposta a rodada para, sem tentar os demais, e
nenhum deles conta como falha nem entra nos pendentes. Assim, um mês com erro só dele nunca trava a fila. Se
o acervo **recusar** o pedido (HTTP 403 ou 429, o jeito comum de um site barrar quem pede demais), a rodada também
para na hora, sem tentar de novo, com o aviso de **possível bloqueio**: espere algumas horas. Ele para o lote se o
acervo não tiver o mês, se o site do acervo falhar, ou
com OCR pendente (por exemplo, sem o Tesseract: o acervo usa o Tesseract mesmo com `OCR_ATIVO=nao`, que só desliga o OCR
da comparação com a base). Ao parar, a ferramenta diz o mês e o motivo; resolva e rode de novo a
partir desse mês (`--de`). Os meses já
gravados são reconhecidos como já registrados.

Sem `--executar`, cada mês é baixado, separado e simulado, e `dados\pendentes` é esvaziado no fim do mês. Como nada é
gravado, a simulação de um mês não enxerga o que o anterior gravaria: uma republicação entre meses aparece como
inédita. Isso só afeta a simulação. Se o mês parar depois de gravar em pendentes e antes do lote de verdade (um decreto que não pôde ser gravado, ou a
simulação mandaria algo para erros), `dados\pendentes` também é esvaziado, com ou sem `--executar`: nada dali foi para a
base, e rodar o mês de novo gera tudo outra vez. Se parar no lote de verdade, o que sobrou em pendentes fica.

Com `--executar`, no fim de cada mês gravado sem problema, a ferramenta **apaga os cadernos do mês já processados por
completo** ([limpeza](#limpeza-dos-cadernos---limpar-cadernos)): mostra no log a lista do que pode ser apagado e apaga
em seguida, sem pedir a simulação separada. O caderno com alguma pendência (por exemplo, um decreto em "conferir
duplicata" ainda sem decisão) fica, com o motivo no log; depois do `--conferir`, apague-o com `--limpar-cadernos`. Para
não apagar nada, use `--manter-cadernos`. Se um caderno não puder ser apagado (arquivo em uso, por exemplo), a
ferramenta para nesse mês.

No fim, uma linha por mês: cadernos, decretos, inéditos, já existentes, para conferir, gravados na base e, com
`--executar`, cadernos apagados e guardados. O log completo fica em `logs\pipeline.log`.

### Download automático do histórico (`--automatico`)

Decisão de 11/12/2026: o **download** do histórico roda sozinho, pelo Agendador de Tarefas do Windows, de manhã e à
noite; o **processamento** continua manual (quase todo mês ainda tem algum problema a resolver à mão). É diferente da
[rotina diária](#rotina-diária-agendador-de-tarefas-do-windows), que baixa **e grava** o mês em andamento depois de o
histórico estar em dia.

```powershell
python -m ferramentas.lote_historico --automatico               # baixa os próximos meses que faltam (6; do acervo, 3)
python -m ferramentas.lote_historico --automatico --meses 1     # só o próximo
```

- **A fila** vai de **1999-01** (o primeiro ano do histórico: PRODEPE, Lei 11.675/1999) até o **mês anterior ao
  atual**, que já acabou. Com a rotina diária ligada (`ROTINA_DIARIA_ATIVA=sim`), vai só até o mês antes do primeiro
  dela (o de `dados\rotina_diaria.json`): dali em diante, quem baixa é a rotina. Cada rodada pega os pendentes de
  download (abaixo) e os meses mais antigos que nunca foram tentados, em ordem cronológica, **só os de 2004 em
  diante** (S3 e site atual, sem OCR). Decisões de 30/12/2026: a base nova começa por 2004 em diante, e é dela que
  sai a lista dos atos antigos citados; do acervo digitalizado (1999 a 2003), só os dias desses atos vão ser
  baixados, de uma vez, depois. Por isso, **acabados os meses sem OCR, a fila para**: avisa uma vez na issue
  (`🏁 Acabaram os meses sem OCR`) e, nas rodadas seguintes, só atualiza o título. O OCR dos meses do acervo que já
  vieram continua nas rodadas (só lê a pasta, sem rede). Uma fila só com meses do acervo, pedida à mão
  (`--automatico --ate 2003-12`), ainda baixa o acervo mês a mês, como antes. Mês do acervo com OCR pendente conta como baixado; a rodada seguinte refaz o OCR dele (até 3 meses
  pendentes por rodada), sem baixar de novo, **antes** do OCR dos meses novos (decisão de 19/12/2026: assim os meses
  ficam prontos em ordem, e o OCR atrasado não fica só com o tempo que sobra). `--de` e `--ate` mudam o começo e o fim da fila; `--meses N`, quantos
  meses novos por rodada (do acervo, no máximo 3 mesmo assim).
- **Quantos meses novos por rodada** (decisão de 18/12/2026): até **6**, dos quais no máximo **3 do acervo
  digitalizado** (até 2003). O custo de um mês muda com o período (medido em 18/12/2026):

  | | Acervo (1999–2003, com OCR) | S3 e site atual (2004 em diante, sem OCR) |
  |---|---|---|
  | O que baixa | uma imagem por página | um PDF por caderno do dia |
  | Pedidos ao servidor por mês | cerca de 1.000 | cerca de 70 |
  | Tempo | download longo e cerca de 3 h de OCR | poucos minutos (50 a 100 MB) |

  No acervo, 3 meses já ocupam a rodada inteira (o OCR é no PC) e o servidor dele é o mais frágil (ficou fora do ar
  de 16 a 18/12/2026); no S3, 6 meses são uns 400 pedidos e menos de 1 GB. Os meses seguem a ordem: com 3 do acervo, a
  rodada não pula para 2004; na virada, os últimos do acervo e o S3 completam os 6 (por exemplo, 2003-11, 2003-12 e
  2004-01 a 2004-04). Os pendentes de download continuam fora da conta, nos dois períodos.
- **O ritmo dos pedidos** (decisão de 30/12/2026), para a rodada não parecer um ataque ao servidor:

  | | Antes | Agora (só no `--automatico`) |
  |---|---|---|
  | Pedidos ao mesmo tempo | 1 | 1 |
  | Pausa entre dois pedidos (S3 e site atual) | 0,5 s fixos | 3 s mais um acréscimo sorteado de até 2 s |
  | Pausa entre um mês e o seguinte | nenhuma | 1 minuto |
  | Erro 5xx com `Retry-After` | espera fixa (2 s, 4 s) | espera o que o site pediu, até 2 minutos |
  | HTTP 429 (o site pediu para ir mais devagar) | falha do caderno, e o resto seguia | a rodada para na hora, como possível bloqueio, sem gastar tentativa |

  Um mês do S3 leva uns 5 minutos, e a rodada de 6 meses, uns 35. O `User-Agent` diz quem pede
  (`comparacao-bases-CEPE-DBF (DBF/SEFAZ-PE)`). O lote manual (`--so-baixar`, o lote completo) e o acervo seguem no
  ritmo de antes (o acervo já pausa 2 s entre páginas).
- **O que já foi baixado** fica em `dados\historico\download_automatico.json`, um registro por mês (`baixado`, com a
  data, os cadernos e a fonte; ou `falha`, com as tentativas e o motivo). Mês `baixado` não volta para a fila. O
  `--so-baixar` manual (e o lote completo) também anota o mês que baixou sem falha. Mês só conta como baixado se o
  download foi depois do fim dele: um `--so-baixar` no meio do mês não o fecha, e a fila o baixa de novo depois (o
  manifesto não baixa o que já veio, então só os dias que faltavam).
- **Mês com falha no download** (na rodada automática ou num lote manual, `--so-baixar` ou completo) fica **pendente
  de download**. A rodada seguinte baixa **primeiro todos os pendentes** e **depois os meses novos** de sempre: o
  pendente não ocupa a vaga de um mês novo, então uma falha não atrasa o resto do histórico. O resumo e a notificação
  mostram a lista (`Pendentes de download (vão primeiro na próxima rodada): ...`) e o começo da rodada mostra a ordem
  (`pendentes de download primeiro: 1999-04; depois 1999-08, 1999-09, 1999-10`).
- Depois de **3 falhas na rodada automática**, o mês sai da fila, para não gastar toda rodada num mês que o site não
  tem, e aparece em todo resumo com o motivo; resolva e baixe à mão com `--de AAAA-MM --ate AAAA-MM --so-baixar`:
  dando certo, ele sai da lista. Não contam tentativa: a rodada em que **todos** os meses falharam (é rede, proxy,
  site fora do ar ou Tesseract faltando, não o mês) e a falha do lote manual. A falha manual de um mês já `baixado`
  não o tira de `baixado`.
- **Limite de tempo:** passadas 9h30, a rodada não começa mais nenhum mês (nem dia de OCR); os que não começaram
  continuam na fila para a próxima rodada, sem contar como falha.
- **Duas rodadas ao mesmo tempo:** a segunda não faz nada (sai com código 0) enquanto houver
  `dados\historico\download_automatico.lock`. Trava com mais de 11h30 é de uma rodada que não terminou (computador
  desligado, ou parada pelo limite do agendador) e é desfeita, com aviso no log.
- **Para processar:** o resumo de cada rodada mostra os meses já baixados (`Baixados: 1999-01 a 2004-01, ...`).
  Processe um por vez, em ordem cronológica, com `--so-processar` (primeiro sem `--executar`). A fila nunca baixa de
  novo um mês já `baixado`, então processar um mês baixado não cruza com a rodada automática.
  Os meses do acervo (até 2003) não têm processamento: confira os números que ficaram para revisar, um por um, com
  `python -m ferramentas.conferir_acervo` (com `--so-processar`, o mês do acervo só refaz o OCR pendente, sem rede;
  [conferência dos números](#conferência-dos-números-do-ocr-do-acervo-conferir_acervo)).
- Arquivo da fila ilegível (editado à mão, por exemplo): a rodada para antes de baixar, com código 2. Corrija ou
  apague o arquivo; apagado, a fila confere de novo os meses desde 1999-01, sem baixar de novo o que já está na pasta
  de cada mês (no S3, só os dias sem caderno no manifesto, como segundas e domingos, são consultados outra vez).

Saída: o mesmo `logs\pipeline.log` do resto, com um bloco `LOTE HISTÓRICO — DOWNLOAD AUTOMÁTICO` por rodada.
Código 0 sem falha (também com a fila no fim ou outra rodada em andamento), 1 com algum mês com falha, 2 em erro.

**Agendar** (uma vez; não precisa de administrador; usa o Python de `.venv`):

```powershell
powershell -ExecutionPolicy Bypass -File ferramentas\agendar_download_historico.ps1                # todo dia, 07:30 e 19:30
powershell -ExecutionPolicy Bypass -File ferramentas\agendar_download_historico.ps1 -Manha 06:00 -Noite 18:00
powershell -ExecutionPolicy Bypass -File ferramentas\agendar_download_historico.ps1 -Meses 6      # meses por rodada (padrão 12)
powershell -ExecutionPolicy Bypass -File ferramentas\agendar_download_historico.ps1 -Remover       # desagenda
```

- A tarefa roda `--automatico --meses 12` (decisão de 30/12/2026): com a fila só em 2004 em diante, sem OCR, a rodada
  de 12 meses leva cerca de 1h10 no ritmo das pausas, e os 275 meses acabam em cerca de 12 dias. Do acervo, continua
  no máximo 3 meses por rodada. Tarefa registrada antes de 30/12/2026 baixa 6: **rode o script de novo**.

- Os horários ficam longe das 22h da rotina diária: as duas juntas dobram as consultas ao site, e volume alto pode dar
  403 (ver "Problemas de rede").
- PC desligado no horário: a rodada roda assim que ele ligar e a sessão for aberta (bloqueada serve: o
  `HTTPS_PROXY=auto` depende dela).
- PC suspenso no horário: a tarefa o acorda (`WakeToRun`), e a rodada não o deixa suspender de novo enquanto roda (a
  tela pode apagar e a sessão bloquear). Hibernado, só acorda com "Permitir temporizadores de ativação" ligado nas
  Opções de energia. Tarefa registrada antes de 15/12/2026 não acorda o PC: **rode o script de novo**.
- Uma execução por vez e no máximo 11 horas: a rodada da noite não começa enquanto a da manhã ainda baixa (os meses do
  acervo, com OCR, podem demorar), e a trava da rodada parada pelo limite vence antes da seguinte. Para não chegar a
  esse limite (que mata a rodada sem o aviso do fim no GitHub), depois de **9h30** a rodada não começa nenhum dia novo
  de OCR: termina, avisa, e os dias que faltaram ficam como OCR pendente, refeitos nas rodadas seguintes sem baixar de
  novo. Na notificação, cada mês ganha um aviso só com esses dias (`17 dia(s) sem OCR (1999/12/08 a 1999/12/31): ...`),
  não um por dia.
- Testar agora: `Start-ScheduledTask -TaskName "DBF CEPE - download do historico"`. Ver o último resultado:
  `Get-ScheduledTaskInfo -TaskName "DBF CEPE - download do historico"` (`LastTaskResult` 0 é sem falha, 1 é mês com
  falha; o detalhe está no `logs\pipeline.log`).

## Rotina diária (Agendador de Tarefas do Windows)

Depois de o histórico estar em dia, a `ferramentas.rotina_diaria` mantém a base atualizada sem rodar nada no terminal.
Ela fica **desligada** até `ROTINA_DIARIA_ATIVA=sim` no `.env`. Enquanto estiver `nao` (o padrão), cada execução só
anota "DESLIGADA" no resumo e termina. Por isso dá para agendar a tarefa antes e ligar a rotina depois.
O Agendador do Windows a roda **de terça a sábado às 22h**, na noite do dia da publicação (o Diário sai de manhã).
Cada execução faz com o mês em andamento o mesmo que o `lote_historico --executar` faz com um mês: baixa os cadernos do
início do mês até hoje em `dados\historico\AAAA\AAAA-MM`, separa, compara, simula e grava na base. Ela **para antes de
gravar** nos mesmos sinais de problema ([lista acima](#vários-meses-de-uma-vez-ferramentaslote_historico)).

- **Rodar o mês de novo não grava nada duas vezes:** o que já foi gravado aparece como "já registrado". O manifesto não
  baixa de novo o que já veio e consulta outra vez os dias sem edição. Assim, uma Extra publicada depois das 22h entra
  na noite seguinte.
- **Encerramento do mês:** na primeira execução depois do último dia do mês (por exemplo, terça, 03/11, para outubro),
  o mês é rodado até o fim, os cadernos processados são apagados ([limpeza](#limpeza-dos-cadernos---limpar-cadernos)),
  e a rotina passa a começar no mês seguinte. Enquanto o mês não acaba, nenhum caderno é apagado.
- **PC desligado às 22h:** a tarefa roda assim que o PC ligar e a sessão for aberta, e recupera os dias que faltaram.
  Ela precisa da sessão do seu usuário aberta (bloqueada serve), porque o `G:`, o `HTTPS_PROXY=auto` e a notificação
  dependem dela.
- **Problema num mês:** nada mais é gravado depois dele, nem nos meses seguintes. Resolva como no lote histórico. A
  próxima execução tenta de novo sozinha. "Conferir duplicata" não para a rotina: rode `python main.py --conferir`
  quando o resumo pedir.
- **Uma execução por vez:** a trava `dados\rotina_diaria.lock` recusa uma segunda execução, como a do Agendador e uma
  manual ao mesmo tempo. Se o PC desligar no meio, a trava fica. Depois de 12 horas ela é ignorada, ou você pode
  apagá-la à mão.

**De que mês ela começa:** do mês seguinte ao último que o `lote_historico --executar` concluiu sem problema. Ele
anota cada mês já acabado em `dados\rotina_diaria.json`, e a rotina continua a partir dali, sem nenhum comando. Se não
houver nada anotado (o histórico foi feito antes de 11/12/2026), ela começa no mês de hoje e avisa no resumo. Se faltou
algum mês, rode o `lote_historico` para ele. O `--iniciar AAAA-MM` só serve para corrigir esse mês à mão.

Para começar:

1. Leve o histórico até o último mês acabado com o `lote_historico --executar`.
2. Agende a tarefa (uma vez só; pode ser antes do passo 1, já que a rotina fica desligada).
3. Troque para `ROTINA_DIARIA_ATIVA=sim` no `.env`.

```powershell
python -m ferramentas.rotina_diaria --situacao            # ligada? de que mês a próxima execução começa? (só lê)
python -m ferramentas.rotina_diaria                       # roda agora, como o Agendador (teste)
powershell -ExecutionPolicy Bypass -File ferramentas\agendar_rotina.ps1                # agenda: terça a sábado, 22h
powershell -ExecutionPolicy Bypass -File ferramentas\agendar_rotina.ps1 -Hora 21:30    # outro horário
powershell -ExecutionPolicy Bypass -File ferramentas\agendar_rotina.ps1 -Remover       # desagenda
```

O agendamento não precisa de administrador e usa o Python de `.venv`. Para testar pelo Agendador:
`Start-ScheduledTask -TaskName "DBF CEPE - rotina diaria"`.

O que cada execução deixa:

| Onde | O quê |
|---|---|
| `logs\rotina_diaria.log` | um resumo de poucas linhas por execução: OK, PAROU ou ERRO, uma linha por mês (cadernos, decretos, inéditos, para conferir, gravados na base), o mês encerrado, avisos (por exemplo, "nenhum caderno de hoje": feriado ou o site ainda não publicou) e o que fazer |
| notificação do Windows | o mesmo, em uma linha; clicada, abre o `rotina_diaria.log` |
| `logs\pipeline.log` | os blocos completos de cada etapa, como no lote histórico |
| issue `Rotina diária` no GitHub | com `NOTIFICACAO_GITHUB_*` no `.env`: um comentário quando começa e outro quando termina; parada e erro chegam como notificação no celular ([Notificação no GitHub](#notificação-no-github)) |

Código de saída: 0 tudo em dia (ou desligada), 1 parou num mês, 2 erro (`.env`, base inacessível, sobra em
`dados\pendentes`, outra execução em andamento).

## Notificação no GitHub

Para acompanhar de fora do PC da automação (pelo celular, por exemplo) o que o Agendador roda, cada execução comenta numa
issue do repositório, uma para cada assunto:

| Issue (começo do título) | Quem comenta | `.env` | Criar |
|---|---|---|---|
| `Download automático do histórico` | o [download automático](#download-automático-do-histórico---automatico), de manhã e à noite | `NOTIFICACAO_GITHUB_ISSUE` | `--criar-issue` |
| `Rotina diária` | a [rotina diária](#rotina-diária-agendador-de-tarefas-do-windows), de terça a sábado às 22h | `NOTIFICACAO_GITHUB_ISSUE_ROTINA` | `--criar-issue --rotina` |
| `Download manual pendente` | o download automático, quando desiste de um mês (3 falhas), e o `--so-baixar` manual que o resolve | `NOTIFICACAO_GITHUB_ISSUE_MANUAL` | `--criar-issue --manual` |

O que aparece em cada uma:

- ao **começar**: `⏳ Começou`, com o que a execução vai fazer (no download, os meses da rodada e o andamento do
  histórico; na rotina, de que mês a que mês ela roda, gravando na base);
- ao **terminar**: `✅ Terminou sem falha` ou `❌ Terminou com falha`, com o resumo. No download: a linha de cada mês, o
  andamento, os meses que saíram da fila e os avisos. Na rotina: as mesmas linhas do `logs\rotina_diaria.log` (cada
  mês com cadernos, decretos, inéditos, para conferir e gravados na base, o mês encerrado, os avisos, como "nenhum
  caderno de hoje", e o que fazer). Na rotina, **parar num mês é `❌`**: é o sinal de que algo precisa ser resolvido à
  mão. "Conferir duplicata" não é falha: aparece no texto do `✅`;
- `❌ Não começou`: um erro impediu a execução de começar (o `.env` recusado, por exemplo uma pasta ou um
  `OCR_*` inválido; pastas do histórico no formato antigo; a fila ilegível; outra execução da rotina em andamento).
  Com o `.env` recusado, o token, o proxy e a pasta dos logs ainda são lidos dele para avisar; se o problema for
  justamente o token ou o repositório, não há como avisar daqui, e quem avisa é o vigia (abaixo);
- `❌ Interrompido`: um erro parou a execução no meio (sobra em `dados\pendentes`, `PASTA_DBF` inacessível, Ctrl+C);
  no download, também `❌ Interrompido: erro inesperado (Tipo: mensagem) em arquivo.py:linha (função)`, um erro
  sem tratamento (um bug): o traceback fica no `logs\pipeline.log`; mande-o para corrigir. Antes de 23/12/2026,
  esse erro saía sem nenhum comentário na issue;
- `❌ A rodada anterior não terminou` (só no download): a trava dela ficou para trás (PC desligado no meio ou parada pelo
  limite de 11 horas);
- `⏸️ Parou: acervo fora do ar desde ...` (só no download): o site do acervo não respondeu (503, por exemplo). Não há o
  que corrigir aqui, então o comentário vem **sem** a marca ❌ (não manda e-mail), e as rodadas seguintes tentam de novo
  sozinhas. Os meses que nem foram tentados vêm numa linha só (`Não tentados (...)`). Passado **um dia** com o acervo
  fora do ar, vem `❌ Acervo fora do ar desde ...`, uma vez por dia, para conferir o site no navegador. A contagem fica em
  `dados\historico\acervo_fora_do_ar.json`, que some na primeira rodada em que o acervo responde;
- o **título** mostra o último estado (`Rotina diária — ✅ ok em 15/12 22:07`), visível na lista de issues sem abrir
  nada. Uma execução que começou e nunca terminou deixa o título em `⏳ em andamento desde ...`;
- execução sem nada a fazer só atualiza o título: `✅ nada a baixar` (a fila do download acabou), `⏳ outra rodada ainda
  em andamento` (o download da manhã ou da noite enquanto o anterior ainda baixa) e `⏸ desligada` (a rotina com
  `ROTINA_DIARIA_ATIVA=nao`).

**Download manual pendente:** essa issue não acompanha uma execução; mostra o que precisa ser baixado à mão.

- quando o download automático desiste de um mês (3 falhas), ela recebe `❌ 🛠️ Download manual necessário`, com o mês,
  o motivo e o comando (`python -m ferramentas.lote_historico --de AAAA-MM --ate AAAA-MM --so-baixar`). Cada mês é
  avisado **uma vez** (a entrada dele no `download_automatico.json` ganha `avisado`); sem a issue no `.env`, ou com o
  GitHub fora do ar, o aviso fica para a rodada seguinte;
- quando o `--so-baixar` (ou o lote completo) baixa à mão um mês da lista: `✅ Baixado à mão`, com o que ainda falta;
- o **título** mostra quantos e quais faltam (`Download manual pendente — ❌ 2 mês(es) para baixar à mão: 1999-04,
  2001-07`). Com a lista vazia, a issue é **fechada** (`✅ nada pendente`) e reabre sozinha quando entrar outro mês:
  aberta quer dizer que há o que fazer à mão;
- o vigia não confere essa issue (ela não tem horário).

**Notificação no celular e no e-mail:** os comentários saem com o seu token, e o GitHub não notifica ninguém do que a
própria pessoa fez. Por isso o workflow `.github/workflows/aviso-de-falha.yml` responde, como `github-actions`, a todo
comentário que começa com ❌ nessas issues; essa resposta chega como notificação para quem acompanha a issue (quem
a criou acompanha). Ou seja: **falha notifica; o resto se vê abrindo a issue.** O workflow só roda depois de estar na
`main`, e só responde a comentário da dona do repositório (a conta do token): o repositório é público, e o comentário
"❌" de qualquer outra conta não vira aviso de falha.

**O que não vai para a issue (repositório público):** o nome do PC e os caminhos locais. Antes de sair do PC, o texto
troca a pasta do repositório por `.`, a `PASTA_DBF` por `<PASTA_DBF>` e a pasta do usuário (`C:\Users\nome`) por `~`;
um endereço com usuário e senha (proxy) perde a senha. O caminho completo continua no `logs\pipeline.log`.

**Vigia (execução que nem rodou):** PC desligado ou sem rede, tarefa do Agendador desativada, token vencido ou uma
execução travada não comentam nada. Para isso, o workflow `.github/workflows/vigia-das-notificacoes.yml`
(`ferramentas/vigia_das_notificacoes.py`) roda no próprio GitHub de hora em hora e confere a data no fim do título de
cada issue aberta: se ela é anterior ao último horário do Agendador com mais de 2 horas de atraso (download: todo dia
07:30 e 19:30; rotina: terça a sábado 22:00, horário de Recife), comenta `⏰ Sem notícia` como `github-actions`, com as
causas prováveis, e a notificação chega. Exceção: com o título em `⏳ em andamento desde ...`, a execução está viva até
o limite de tempo da tarefa no Agendador (download: 11 h; rotina: 4 h) mais as 2 horas. A tarefa roda uma execução por
vez, então o Windows descarta o horário que cai no meio dela (por exemplo, a rodada iniciada à mão às 13:58 com OCR até
as 23h faz o Windows descartar a das 19:30), e isso não é atraso. Repete o aviso a cada 24 horas enquanto o título não
mudar. Para conferir na
hora: aba **Actions** → **Vigia das notificações** → **Run workflow** (o resultado de cada issue fica no resumo da
execução). Os horários são os padrões dos scripts `agendar_*.ps1`: se registrar a tarefa com outros (`-Manha`,
`-Noite`, `-Hora`), mude também `AGENDAS` no script do vigia. O GitHub desliga workflows agendados de repositório
público depois de 60 dias sem commit (avisa por e-mail antes); para religar: **Actions** → **Vigia das notificações** →
**Enable workflow**.

O envio nunca atrapalha a execução: GitHub fora do ar, token vencido ou proxy recusando viram um aviso no
`logs\pipeline.log`, e a execução segue (depois da primeira falha, ela não tenta mais naquela execução). Na rotina, o
`--sem-notificacao` desliga a notificação na tela e o comentário no GitHub.

**Configurar (uma vez, no PC da automação):**

1. No GitHub: foto do perfil → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained
   tokens** → **Generate new token**. Em *Repository access*, **Only select repositories** e só este repositório; em
   *Permissions*, só **Issues: Read and write** (o *Metadata: Read* vem junto). Com esse token não dá para ler nem
   mudar o código. O mesmo token serve para todas as issues. Anote a data de validade: o GitHub avisa por e-mail antes
   de vencer; vencido, as notificações param (e os títulos das issues param de mudar).
2. No `.env`: `NOTIFICACAO_GITHUB_TOKEN=` com o token e `NOTIFICACAO_GITHUB_REPOSITORIO=` com `dono/nome` do
   repositório. O token é um segredo: fica só no `.env`, que não vai para o Git.
3. Crie as issues e ponha os números no `.env` (o comando mostra a linha pronta); na página de cada uma, **Pin issue** a
   deixa no topo da lista:

   ```powershell
   python -m ferramentas.notificacao_github --criar-issue            # download automático
   python -m ferramentas.notificacao_github --criar-issue --rotina   # rotina diária
   python -m ferramentas.notificacao_github --criar-issue --manual   # meses para baixar à mão
   ```

4. Teste o caminho todo. O comentário de teste começa com ❌, então o `github-actions` responde e a notificação chega:

   ```powershell
   python -m ferramentas.notificacao_github --testar
   python -m ferramentas.notificacao_github --testar --rotina
   python -m ferramentas.notificacao_github --testar --manual
   ```

   No celular, o app **GitHub Mobile** com as notificações ligadas; no GitHub, **Settings** → **Notifications** →
   *Participating, @mentions and custom* com *Email* e/ou *GitHub Mobile* marcados.

Para desligar tudo, apague o `NOTIFICACAO_GITHUB_TOKEN` do `.env` e feche as issues (o vigia só confere as abertas);
para desligar um assunto só, deixe o número da issue dele em branco (a execução avisa no log) e feche a issue dele.
Enquanto a automação comenta, não feche as issues: cada execução as reabre.

## Etapa 1b: separar os decretos (`--separar`)

```bash
python main.py --separar "dados/cadernos/20260626_ResumoDiario.pdf"     # só lista
python main.py --separar dados/cadernos --gravar                         # grava os inéditos em dados/pendentes
python main.py --separar dados/cadernos --comparar                       # compara o texto com o da base
```

Para cada decreto do caderno (ou de todos os PDFs da pasta), mostra:

- o nome do arquivo (`Decreto 60929.pdf`) e as páginas;
- o tipo (concessão, alteração etc., ou "tipo não reconhecido") e o programa da DBF;
- a situação: `fora do escopo da DBF`, `já existe na DBF` ou `INÉDITO`.

Sem `--gravar`, só lê. Com `--gravar`, cada decreto de programa da DBF vira um PDF em `dados/pendentes/`, pronto para
o lote. O comando:

- exige `PASTA_DBF` e lê o registro de publicações (`dados/registro_publicacoes.json`) sem alterá-lo; registro ilegível
  interrompe o comando (código 2) sem gravar nada;
- nunca sobrescreve um arquivo, e rodar de novo não duplica nada;
- termina com código 1 se algum decreto não puder ser gravado.

**Caderno com data no nome** (`AAAAMMDD_...`, como os baixados pela etapa 1): a data do caderno é a data de publicação e
segue dentro do PDF de pendentes até a etapa 5. O PDF se chama `Decreto 61055 - 20260715_ResumoDiario p3.pdf`, então o
mesmo número repetido no mesmo caderno ou em cadernos diferentes sai em PDFs separados. A situação mostrada é:

| Situação | O que acontece |
|---|---|
| `INÉDITO (gravado em pendentes: ...)` | número que a base não tem |
| `REPUBLICAÇÃO (gravado em pendentes: Decreto N (republicação).pdf ...)` | publicação mais nova de um número já gravado, com texto diferente |
| `ANTERIOR À DA BASE (gravado em pendentes: ...; antes, renomear ...)` | publicação mais antiga que a gravada: o lote renomeia o arquivo da base para abrir lugar |
| `CONFERIR DUPLICATA (gravado em pendentes: ...)` | a base tem o número sem registro e com texto diferente; o lote manda para conferência manual |
| `REVISÃO MANUAL (reprovado no critério de leitura: ...; não gravado)` | não grava: nenhum nível da leitura em cascata leu o decreto inteiro ([`funcionamento.md`](funcionamento.md#leitura-em-cascata)); confira o caderno e grave à mão, se for o caso |
| `já existe na DBF (texto idêntico)` | não grava |
| `já existe na DBF (base lida por OCR, sem diferença)` | não grava: o PDF da base é imagem ou tem texto ilegível, e o OCR dele não tem nenhuma diferença que o OCR não explique; o registro anota `duplicata (base lida por OCR)` |
| `CONFERIR DUPLICATA` com a base lida por OCR | o OCR da base tem alguma diferença de verdade (número lido com confiança e diferente, outra palavra, texto do caderno que falta) ou confiança média abaixo de 80; o `--conferir` mostra só essas diferenças, sem o ruído do OCR |
| `já existe na DBF (PDF da base é imagem ou ilegível; não comparado)` | não grava: o PDF da base é digitalizado, ou tem texto que sai como códigos de controle (fonte sem conversão para Unicode, comum em 2010), e não há sinal de republicação (marca "REPUBLICADO" no caderno ou outro texto do mesmo número no lote) |
| `já registrado (mesma publicação)` | não grava (mesma data, caderno e página já no registro) |

O lote decide o nome final de novo, com a base daquele momento. **Caderno sem data no nome:** regra antiga (só o que a
base não tem; número repetido no caderno grava só a primeira ocorrência).

Os pontos de atenção aparecem como `[AVISO]` recuado sob a linha do ato (e de novo no bloco `AVISOS E ERROS` do fim): cabeçalho no meio da linha, decreto sem o preâmbulo `A GOVERNADORA`,
fecho não encontrado (caderno cortado), mesmo número repetido no caderno (republicação), página digitalizada ou com texto ilegível, programa
citado só no corpo do decreto, programa citado só nos considerandos de um decreto sem tipo (fica fora do escopo),
decreto recuperado por um nível da leitura em cascata (`lido no nível 3 (leitura por
coluna): ...; confira o texto`), decreto com um trecho de outro ato removido (`trecho de outro ato removido (N palavras,
lido por coluna): "..."; confira o texto`) e decreto reprovado no critério da leitura em cascata (`reprovado no critério de leitura
(sem fecho) em todos os níveis; revisão manual`; ver [`funcionamento.md`](funcionamento.md#leitura-em-cascata)).

### `--comparar`

Compara o texto de cada decreto que "já existe na DBF" com o do PDF da base. Serve para saber se um decreto repetido é a
mesma publicação ou uma possível republicação. Só lê.

- A comparação é elemento por elemento: palavras, números e cada sinal de pontuação. Maiúsculas, acentos e pontuação
  contam.
- Espaços, quebras de linha e pontilhado (três ou mais pontos seguidos, reticências) não contam. O pontilhado marca,
  nos decretos de alteração, o trecho não alterado; a base de 2020 não o guarda. Ligaduras, aspas e apóstrofos curvos e travessões são padronizados: "Recife/ PE"
  e "Recife/PE" são iguais.
- Cada linha diz "texto idêntico ao da base" ou dá a similaridade, quantos elementos estão só no caderno ou só na base e
  as 8 primeiras diferenças, com contexto.
- O fim do relatório conta quantos caem em cada faixa (idêntico, 99% a menos de 100%, 95% a 99%, abaixo de 95%, PDF da
  base não lido) e lista os 20 menos parecidos.

## Lote: etapas 2 a 5

Coloque os PDFs, um ato por arquivo, em `dados/pendentes/` e rode:

```bash
python main.py --simular   # mostra o que seria feito; nada é movido ou apagado
python main.py             # executa de verdade
```

O que acontece com cada PDF está em [`funcionamento.md`](funcionamento.md#lote-etapas-2-a-5). A execução é **abortada sem
tocar em nenhum arquivo** se:

- a pasta da DBF não existir, não puder ser lida ou estiver vazia (drive não montado, ainda sem sincronizar). Para uma
  base realmente vazia, use `--permitir-pasta-vazia`;
- a pasta da DBF e as pastas de trabalho não forem todas diferentes, ou uma ficar dentro de outra. Exemplo: com
  `PASTA_TEMP` igual a `PASTA_DBF`, cada decreto da base seria tratado como duplicado e apagado.

Se a gravação na DBF falhar por acesso (drive desmontado, sem permissão, disco cheio), o original continua em
`dados/pendentes`, o log registra o erro e o programa termina com código 1. Basta rodar de novo depois de resolver.

Se o Windows não deixar apagar o original depois de uma gravação confirmada, o log avisa para apagá-lo à mão; se isso não
for feito, o próximo lote o descarta como duplicado.

Se o computador desligar ou o drive cair durante a cópia, pode sobrar um `Decreto NNNNN.pdf.part` na pasta da DBF. Ele é
substituído na próxima gravação do mesmo decreto, mas pode ser apagado à mão. O Drive pode sincronizá-lo antes disso.

### Republicação no lote

- **Rode os lotes em ordem cronológica**, dos cadernos mais antigos aos mais novos. Dentro do lote, os PDFs são
  processados em ordem de publicação (data; no mesmo dia, a edição normal antes da Extra; no mesmo caderno, a página).
- Republicação gravada: `normalizado e armazenado na DBF | Decreto N (republicação).pdf`. Se a publicação que chega for
  mais antiga que a gravada, o log mostra, recuado abaixo da linha do PDF, `renomeado na DBF: Decreto N.pdf -> Decreto N (republicação).pdf`.
- Texto idêntico ao de uma publicação já gravada: descartado como duplicata e anotado no registro.
- Arquivo da base sem registro (gravado antes deste controle existir) e com texto diferente: o PDF normalizado vai para
  `dados/conferir duplicata/Decreto N (conferir duplicata).pdf`. **Nada é gravado nem renomeado na base nesse caso.**
  Decida no `--conferir`.
- **Texto diferente sem sinal de republicação** (regra 6, decisão de 29/12/2026): o arquivo da base está no registro,
  mas nem a publicação que chega (se for a mais nova) nem a primeira gravada (se a que chega for mais antiga) traz o
  "(REPUBLICADO ...)" do Diário. Pode ser republicação sem a marca, outro ato com o número lido errado ou um PDF que a
  separação cortou errado: o PDF vai para `conferir duplicata`, e a base não é tocada. No `--conferir`, `d` grava como
  republicação e `e` manda o PDF para `erros`. A marca vale também para quem foi confirmado no `--conferir`.
- PDF posto à mão em `dados/pendentes` (sem data de publicação): regra antiga, descartado se a base já tiver o nome.
- **Registro ilegível** (`dados/registro_publicacoes.json`): o lote para antes de mexer em qualquer arquivo (código 2).
  Restaure o arquivo de uma cópia ou, se tiver certeza, apague-o; aí os arquivos da base passam a ser tratados como
  anteriores ao registro.
- **Queda no meio de uma renomeação:** a operação fica anotada no registro, e a próxima execução (sem `--simular`) a
  desfaz ou conclui antes de tudo, com um aviso no log. Com `--simular`, o programa só avisa e para. Se os arquivos da
  base não conferirem com nenhum passo da operação, ele pede conferência manual e não mexe em nada.

## Conferência (`--conferir`)

```bash
python main.py --conferir --simular   # só mostra as diferenças de cada PDF, sem perguntar nem mexer em nada
python main.py --conferir             # pergunta, PDF a PDF, o que fazer
```

Revisa os PDFs de `dados/conferir duplicata`: publicações do Diário com texto diferente do arquivo da base com o mesmo
número. Para cada PDF, mostra a publicação (data, caderno, página), a similaridade e as diferenças para o arquivo da
base, no formato `...contexto [Diário: X | base: Y] contexto...`, e pergunta. As opções dependem do arquivo da base:

| Resposta | Quando aparece | O que acontece |
|---|---|---|
| `d` | arquivo da base **sem registro** (gravado antes do registro existir, como na base da DBF) | **usa o texto do Diário**: o arquivo da base vai para `dados/substituidos` (com data e hora no nome) e o PDF do Diário entra no lugar dele, conferido; se algo falhar depois da troca, o antigo volta. O PDF sai da conferência e o registro passa a "gravado" |
| `b` | idem | **mantém a base**: o PDF sai da conferência; a base não é tocada |
| `d` | arquivo da base **gravado pelo lote** (regra 6; é o caso da base nova) | **é republicação**: grava o PDF com o nome da ordem de publicação (por exemplo, `Decreto N (republicação).pdf`); se ele for mais antigo, o da base é renomeado antes, como no lote. A tela mostra o nome e as renomeações. Nenhum arquivo da base é substituído |
| `e` | sempre | **PDF gerado errado** (separação ou leitura): o PDF vai para `dados/erros`; a base não é tocada. A publicação não conta como registrada: separar o caderno de novo a traz outra vez, e a limpeza guarda o caderno |
| `v` | sempre | mostra todas as diferenças (a tela mostra as 3 primeiras) |
| `p` ou Enter | sempre | pula: o PDF fica para a próxima vez |

- A decisão e a data ficam no registro de publicações (`decisao`, `decidido_em`). Uma publicação já decidida não volta
  para a conferência.
- Quando o PDF da base é imagem, a tela avisa que não há texto para comparar; o texto do Diário está no PDF da
  conferência.
- Se o número não tiver mais arquivo na base, a opção `d` não aparece.
- A pasta das cópias pode ser trocada com `PASTA_SUBSTITUIDOS` no `.env`. As cópias nunca são apagadas pelo programa.
- Para registro ilegível ou com uma operação do lote pela metade, o comando para sem mexer em nada (rode o lote antes).

## Base nova (só com o Diário Oficial)

Decisão de 29/12/2026: a base é montada do zero, só com o Diário Oficial, numa pasta nova e vazia. A base da DBF não é
tocada durante a construção: fica como referência, só para leitura.

1. Crie a pasta nova (vazia) e aponte o `.env` para ela. O registro de publicações e as pastas locais da base nova
   ficam separados dos da base da DBF: o registro antigo pularia as publicações já processadas, e o lote recusa a
   base vazia com um registro que tem arquivos gravados.

   ```dotenv
   PASTA_DBF=G:\Meu Drive\DBF\Base nova
   PASTA_DBF_REFERENCIA=G:\Meu Drive\DBF\Decretos
   REGISTRO_PUBLICACOES=dados/base_nova/registro_publicacoes.json
   PASTA_CONFERIR_DUPLICATA=dados/base_nova/conferir duplicata
   PASTA_SUBSTITUIDOS=dados/base_nova/substituidos
   ROTINA_DIARIA_ATIVA=nao
   ```

   `PASTA_DBF_REFERENCIA` não pode coincidir com nenhuma outra pasta, e nenhuma etapa grava nela. Deixe a rotina diária
   desligada até a base nova ficar em dia: ela grava na `PASTA_DBF`.
2. Rode o lote histórico com as duas opções da base nova:

   ```powershell
   python -m ferramentas.lote_historico --de 2004-01 --ate 2004-12 --executar --permitir-pasta-vazia --rebaixar-apagados
   python main.py --conferir
   ```

   - `--permitir-pasta-vazia` aceita a `PASTA_DBF` vazia, só enquanto o registro de publicações não tiver nada gravado
     (com arquivos gravados e a pasta vazia, o lote para: ou o drive não sincronizou, ou o `.env` mistura as bases).
   - `--rebaixar-apagados` baixa de novo os cadernos que a limpeza já tinha apagado (os meses já processados para a
     base da DBF). Não vale para o acervo digitalizado, nem com `--so-processar` ou `--automatico`.
3. Na base nova, o `--conferir` só aparece para o mesmo número com texto diferente dentro dela (regra 6): `d` grava
   como republicação, `e` manda o PDF para `erros`.
4. **Etapa 1: os atos antigos citados.** Com o lote de 2004 em diante feito, liste os decretos e editais de 1999 a 2003
   que a base cita (o acervo dessa época só tem imagem, e só eles interessam):

   ```powershell
   python -m ferramentas.citacoes_antigas                    # base nova e base da DBF (PASTA_DBF_REFERENCIA)
   python -m ferramentas.citacoes_antigas --sem-referencia   # só a base nova
   ```

   Só lê as duas bases. Grava `citacoes_1999_a_2003.csv` ao lado do registro de publicações (com o `.env` acima, em
   `dados\base_nova`; outro lugar com `--saida`, nunca dentro de uma das bases), um ato citado por linha:

   | Coluna | O que é |
   |---|---|
   | `especie`, `numero`, `ano` | o ato citado; o ano vem da data citada ("de 27 de dezembro de 1999") ou da barra ("23.239/2001", "05/03") |
   | `ano_estimado` | decreto citado sem ano: o intervalo possível pelo número (a numeração é sequencial), a partir dos decretos citados com data e dos gravados no registro; ou os anos diferentes com que foi citado |
   | `situacao` | `no período`, ou `ano a confirmar` (o intervalo passa do período, ou as citações trazem anos diferentes) |
   | `tipos_de_referencia` | prorrogação, alteração, revogação, errata, republicação, regulamentação ou citação, pela frase em volta |
   | `citacoes`, `citado_por` | quantas citações e quais arquivos citam |
   | `origem` | `base nova`, `base da DBF` ou as duas |
   | `na_base_nova` | `sim` se o ato já está na base nova (não precisa buscar) |
   | `trecho` | um exemplo da citação |

   Ficam de fora a lei, a portaria, o decreto federal e o decreto-lei, o edital citado sem ano (a numeração recomeça
   todo ano; o resumo conta quantos) e a citação ao próprio ato do arquivo. Os PDFs sem texto (imagem) não são lidos:
   o resumo diz quantos. Os períodos com `--de-ano` e `--ate-ano`.
5. **Etapa 2: buscar os decretos da lista no acervo do Diário.** Procura cada decreto da lista que ainda não está na
   base nova no OCR dos dias que o lote histórico já leu (`dados\historico\AAAA\AAAA-MM`). Não usa a rede:

   ```powershell
   python -m ferramentas.busca_no_acervo              # procura e gera os recortes; nada vai para a base
   python -m ferramentas.busca_no_acervo --executar   # e grava os achados na base nova
   ```

   - Onde procura: o mês da data citada e o seguinte; sem data, os meses do ano citado ou do intervalo estimado (até
     12/2003). Sem achar nos meses da data, procura no resto do ano citado (a data da citação pode estar errada) e avisa
     na coluna `nota`. Achado em mais de um dia (republicação), vale o mais antigo; os outros vão para a coluna
     `outras_publicacoes`.
   - O decreto achado vira um PDF com o **recorte da imagem** (um pedaço por coluna e por página, na ordem de leitura)
     e o texto do OCR invisível por cima, só para a busca: o documento é a imagem. Vai do título até o fecho
     ("PALÁCIO DO CAMPO DAS PRINCESAS") e as assinaturas. Os recortes ficam em `dados\base_nova\recortes do acervo`:
     **confira-os na imagem antes do `--executar`**.
   - Ficam fora do recorte o cabeçalho da página, o carimbo da CEPE e o expediente do jornal (o quadro do governador,
     dos secretários e da CEPE no pé da página 2; a coluna `nota` avisa). O carimbo foi impresso por cima da página
     digitalizada em 2005: quando o decreto vai até o pé da página, um pedaço dele aparece na imagem do recorte.
   - Com `--executar`, só o `achado` vai para a base nova, com a publicação nos metadados e uma entrada no registro com
     a origem "acervo digitalizado do Diário". Nunca sobrescreve: o decreto que já está na base ou no registro fica de
     fora.
   - O relatório `dados\base_nova\busca_no_acervo.csv` tem uma linha por ato, com a situação:

   | Situação | O que fazer |
   |---|---|
   | `achado` | conferir o recorte e rodar com `--executar` |
   | `achado, a conferir` | o fecho não apareceu (o recorte pode estar cortado), ou há um anexo depois das assinaturas (o recorte vai até o título do ato seguinte: confira onde o anexo termina). Não vai para a base sozinho: confira na imagem |
   | `gravado na base` | nada |
   | `não achado no acervo` | todos os dias procurados têm OCR: fica para a Etapa 3 (ALEPE). Se a coluna `nota` lista um título com um algarismo diferente na data citada, confira na imagem: pode ser erro do OCR, mas quase sempre é o decreto vizinho, do mesmo dia |
   | `meses sem OCR` | rode o lote histórico dos meses da coluna `meses_sem_ocr` e busque de novo |
   | `edital (buscar na ALEPE)` | o acervo só é lido para decreto |
   | `já na base nova`, `já no registro` | nada |
   | `erro` | veja a coluna `nota` |

   Não rode a busca com `--executar` ao mesmo tempo que o lote: os dois gravam o registro de publicações.

## Limpeza dos cadernos (`--limpar-cadernos`)

```powershell
python main.py --limpar-cadernos dados\historico\2020\2020-03 --simular   # lista o que seria apagado e por que o resto fica
python main.py --limpar-cadernos dados\historico\2020\2020-03        # apaga exatamente a lista simulada
python main.py --limpar-cadernos dados\cadernos --mes 2026-09 --simular   # só os cadernos de um mês
```

Apaga o PDF dos cadernos já processados por completo e deixa no `manifesto.json` da pasta o registro do que foi feito.
Um caderno só é apagado se:

1. o mês dele já acabou;
2. o `--separar --gravar` rodou nele até o fim, sem falha ao gravar em pendentes (ele anota isso no manifesto);
3. não tem página digitalizada nem com texto ilegível;
4. nenhum decreto da DBF dele ficou em revisão manual, nem com a base em imagem ou ilegível sem comparação
   ("já existe na DBF (PDF da base é imagem ou ilegível; não comparado)"): esse caderno fica guardado para o OCR da base;
5. nenhum PDF dele está em pendentes, erros, leitura tesseract ou conferir duplicata;
6. todo decreto da DBF dele que foi para pendentes está no registro de publicações, e o que foi para "conferir
   duplicata" já foi decidido no `--conferir`.

Senão, o caderno fica, e a saída diz o motivo no bloco `FICAM` (`20200310_PoderExecutivo.pdf | Decreto 48700 em
conferir duplicata, sem decisão (rode --conferir)`).

- **Simulação obrigatória:** o `--simular` grava a lista em `limpeza_simulada.json`, na pasta. Sem ela, ou se a lista
  (ou o `--mes`) mudou desde a simulação, nada é apagado e o comando termina com código 2.
- **O que fica no manifesto:** endereço, tamanho, SHA-256 e data do download, mais `processado_em`, `processamento`
  (decretos, decretos da DBF com número, página e situação) e `apagado_em`. O caderno apagado continua no manifesto, e
  por isso a captura não o baixa de novo; para rebaixar, apague a entrada dele no manifesto.
- **Cadernos baixados antes desta versão** não têm a anotação do `--separar --gravar`: rode o `--separar --gravar` de
  novo na pasta (não grava nada repetido) e depois a limpeza.
- **Base em imagem:** o caderno com decreto da base em imagem fica (`Decreto N com a base em imagem ou ilegível, não
  comparado (guardado para o OCR)`), para o mês ser rodado de novo com o OCR sem baixar nada: a captura não baixa de novo
  o que está no manifesto, nem o caderno apagado. Rodar o mês de novo com o OCR atualiza o manifesto, e o caderno passa
  a poder ser apagado. O manifesto anotado antes de 24/11/2026 não separa esse caso de "já existe na DBF": para ele, a
  limpeza confere na base (só lê) se o PDF daquele número é imagem ou ilegível (`[manifesto antigo; conferido na
  base]`); com a base inacessível, o caderno fica.
- Nunca mexe na base da DBF: recusa uma pasta dentro dela.

## Catálogo (`--catalogar`)

```bash
python main.py --catalogar dados/cadernos                   # grava dados/catalogo_atos.csv
python main.py --catalogar dados/cadernos --saida outro.csv
python main.py --catalogar dados/cadernos --com-base        # também consulta a base, para as erratas
```

Reconhece decretos, editais, portarias, erratas e republicações e grava um CSV com um ato por linha. Separador `;` e
UTF-8 com BOM, que o Excel em português abre sem ajuste. Colunas: `especie, numero, ano, orgao, tipo, data_do_ato,
data_de_publicacao, caderno, pagina, republicacao, situacao`.

- **Só lê os cadernos.** Não usa o `.env`, a base, os logs nem as pastas do pipeline, e só grava o CSV (um arquivo
  existente no mesmo caminho é substituído).
- **`--com-base`** lê o `.env` e a **lista** de arquivos da base, para decidir o escopo das erratas. Não grava nada. Se a
  base estiver indisponível, avisa e segue sem ela.
- **Rode os lotes em ordem cronológica**, dos mais antigos aos mais novos: assim o ato e a errata dele não caem em lotes
  trocados.
- Ao final, imprime as contagens por espécie e por tipo e a lista **"não reconhecido ou a conferir"**, com caderno,
  página e trecho.

O significado de cada coluna e as regras de escopo estão em [`funcionamento.md`](funcionamento.md#catálogo).

## OCR (Tesseract): instalação e verificação

O OCR lê o PDF da base em imagem ou com texto ilegível, para compará-lo com o decreto do caderno (fase 5 do
[plano do OCR](plano_ocr.md); regras em [`funcionamento.md`](funcionamento.md)). As páginas digitalizadas dos cadernos
ainda não são lidas (fase 3, a fazer).

1. Instale o Tesseract 5 para Windows (instalador da UB Mannheim, o indicado na documentação do Tesseract) e marque o
   idioma **Portuguese** na instalação. Se ele já estiver instalado, basta conferir o passo 3.
2. No `.env`, se o `tesseract` não estiver no PATH, informe o caminho do executável:
   `TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe` (no WSL2: `sudo apt install tesseract-ocr
   tesseract-ocr-por` e deixe em branco).
3. Confira:

```powershell
python main.py --verificar-ocr
```

Mostra o executável, a versão, os idiomas instalados, o SHA-256 do `por.traineddata` e o OCR de uma página de teste
gerada na hora. Termina com `OK: o OCR está pronto para uso.` (código 0). Com algo faltando, diz o quê e sai com código 1;
com uma linha `OCR_*` inválida no `.env`, código 2.

| Mensagem | O que fazer |
|---|---|
| `Tesseract não encontrado no PATH` | informe `TESSERACT_CMD` no `.env` |
| `TESSERACT_CMD=... não é o executável do Tesseract` | o caminho tem de terminar em `tesseract.exe` |
| `falta o idioma por` | rode o instalador de novo marcando Portuguese, ou use uma pasta de idiomas sua (abaixo) |
| `Idiomas instalados: (nenhum)` | a pasta `tessdata` mostrada está vazia (instalação sem idiomas) ou uma `TESSDATA_PREFIX` aponta para outro lugar; use uma pasta de idiomas sua (abaixo) |
| `OCR_TESSDATA=... não existe` | crie a pasta e copie o `por.traineddata` para ela |
| `OCR_IDIOMA=... é inválido` | só o nome do idioma: `por`, ou `por+eng` |

**Pasta de idiomas sem administrador.** Gravar em `C:\Program Files\Tesseract-OCR\tessdata` exige administrador. Em
vez disso, baixe o `por.traineddata` do repositório oficial (`tesseract-ocr/tessdata`, no GitHub) para uma pasta do
projeto e informe-a no `.env`:

```powershell
New-Item -ItemType Directory -Force dados\tessdata | Out-Null
Invoke-WebRequest https://github.com/tesseract-ocr/tessdata/raw/main/por.traineddata -OutFile dados\tessdata\por.traineddata
Get-Item dados\tessdata\por.traineddata | Select-Object Name, Length   # alguns MB; com poucos KB, veio uma página de erro
```

No `.env`: `OCR_TESSDATA=dados/tessdata`. Só o `por` é necessário (o OCR não usa o `osd`). O `--verificar-ocr` mostra o
SHA-256 do arquivo usado; ele também vai para a chave do cache do OCR, então trocar o arquivo refaz as leituras.

**Modelo mais preciso:** o `por.traineddata` do repositório `tesseract-ocr/tessdata_best` (mesmo comando acima, trocando
`tessdata` por `tessdata_best` no endereço e na pasta) foi o que mais ajudou nas digitalizações ruins: `OCR_TESSDATA=dados/tessdata_best`.

**Período de digitalização ruim:** `OCR_PERIODO_RUIM=2018-2020` (padrão; faixas separadas por vírgula, ou `nenhum`).
Nesses anos da publicação o OCR erra algarismos com confiança alta e não decide sozinho: sem diferença, duplicata; com
número diferente lido com confiança, `conferir duplicata`; só ruído, "já existe; não comparado" (como sem OCR). O
`--conferir` sempre mostra as diferenças, em qualquer ano.

**Releitura dos números (em teste):** `OCR_RELEITURA=sim` relê o número que diverge do caderno com confiança alta: o
recorte do número é lido de novo pelo RapidOCR, outro motor de OCR (pacote `rapidocr`, instalado pelo
`requirements.txt`, com o modelo dentro do pacote: não baixa nada). Se ele dá o número do caderno, a diferença é tida
como erro do OCR; senão, nada muda. Até 16/12/2026 o recorte era relido também pelo Tesseract, e só a unanimidade
contava; a medição de 2020 mostrou que o Tesseract repetia o erro da base (ver o [plano do OCR](plano_ocr.md)).
Padrão: `nao`. Medida em 2020 em 17/12/2026 (nenhum par do controle virou duplicata; duplicatas no mesmo número de 14
para 20): pode ser ligada. Para medir de novo, veja a linha `EFEITO DA RELEITURA`:

```powershell
python -m ferramentas.medir_ocr dados\historico\2020 --releitura      # com a releitura
python -m ferramentas.medir_ocr dados\historico\2020 --motor rapidocr  # a página lida pelo RapidOCR
```

O `--verificar-ocr` mostra se o RapidOCR está instalado e lê a página de teste com ele.

O OCR roda só na máquina: nenhum texto vai para serviço externo, e não há rede envolvida depois da instalação. O
`onnxruntime`, que roda o modelo do RapidOCR, traz um envio de eventos de uso para a Microsoft
(`mobile.events.data.microsoft.com`); o projeto o desliga (`ORT_DISABLE_TELEMETRY=1`) antes de carregar o modelo. Para
garantia extra, o endereço pode ser bloqueado no firewall.

## Ferramentas (fora do pipeline)

```bash
python -m ferramentas.regressao_separador main      # a separação dos decretos mudou em relação ao commit main?
python -m ferramentas.regressao_separador main --detalhes  # e o que mudou, decreto a decreto
python -m ferramentas.regressao_separador main --especie Edital  # o mesmo para os editais
python -m ferramentas.medir_criterio dados/cadernos  # quantos decretos, por ano, reprovam no critério da cascata
python -m ferramentas.medir_criterio dados/cadernos --especie Edital  # o mesmo para os editais
python -m ferramentas.lote_historico --de 2020-03 --ate 2020-12 [--executar]  # vários meses do lote histórico
python -m ferramentas.lote_historico --de 2020-03 --ate 2020-12 --so-baixar   # só o download (ou --so-processar)
python -m ferramentas.lote_historico --automatico      # download automático: os próximos meses da fila
python -m ferramentas.rotina_diaria [--situacao]  # a rotina diária, ligada por ROTINA_DIARIA_ATIVA (ver acima)
python -m ferramentas.medir_ocr dados/historico/2020 --json medicao.json  # como a comparação com a base por OCR decide
python -m ferramentas.acervo_sdoe --mes 1999-11 --listar           # dias e cadernos do acervo digitalizado
python -m ferramentas.acervo_sdoe --mes 1999-11 --dia 30 --ocr     # baixa o Poder Executivo do dia e faz o OCR
python -m ferramentas.conferir_acervo [1999-11 ...]                # confere pelo terminal os números a revisar
```

- `regressao_separador` extrai um commit antigo e compara, caderno a caderno, os decretos separados. Sai com código 1 se
  algum diferir.
- `medir_criterio` só lê. Procura PDFs nas pastas (e subpastas) dadas, aplica o critério de aprovação da leitura em
  cascata a cada decreto e mostra, por ano do caderno, em que nível cada decreto foi lido (nível 1 é a leitura
  atual; 2, o fecho de até 2010; 3, a leitura por coluna; "nenhum", reprovado em todos), para todos os decretos e para
  os da DBF (o da DBF em "nenhum" vai para revisão manual), e por que a leitura atual reprovou os "nenhum" (`fecho antigo`, `sem fecho`,
  `fecho repetido`, `sem abertura`, `outro cabeçalho`, `expediente`, `DBF sem tipo`), com alguns exemplos. `--json
  ARQUIVO` grava tudo; `--exemplos N` muda quantos exemplos aparecem por ano. Sai com código 1 se algum caderno não
  puder ser lido. Critério e motivos: [`funcionamento.md`](funcionamento.md#cadernos-antigos-ano-limite).
- `medir_ocr` só lê e não baixa nada. Usa o Tesseract e a base do `.env` (ou `--base`). Para cada decreto da DBF dos
  cadernos cujo arquivo na base é imagem ou tem texto ilegível, lê a base por OCR e conta as **diferenças não
  explicadas pelo OCR** (`pipeline/comparacao_ocr.py`, a regra da comparação: duplicata só com 0). Como controle,
  compara cada decreto com a base de outro número: mostra quantas diferenças há no mesmo número e no controle, avisa se
  algum par do controle ficaria como duplicata, mostra a regra do período ruim nos dois grupos e lista os pares de
  mesmo número com alguma diferença, para conferir à mão se é OCR ou texto diferente. `--releitura` e `--motor
  rapidocr`: ver "Releitura dos números" acima. `--max-pares N` para antes; `--json ARQUIVO` grava tudo. O OCR fica no
  cache, então rodar de novo é rápido. Leva alguns segundos por página lida. Não apague os cadernos de 2010 e 2020
  antes de rodar: são o material da medição.
- `acervo_sdoe` (experimental, decisão de 10/12/2026; o `lote_historico` o chama sozinho nos meses antes de 2004, com
  OCR e em `dados\historico`) baixa do acervo digitalizado da CEPE (`acervo.sdoe.com.br`) as
  páginas de um caderno (padrão: Poder Executivo; `--caderno` muda) dos meses sem PDF no site (até 2003). Sem `--dia`,
  faz todos os dias que o acervo tem no mês, que podem não ser todos os do mês (novembro de 1999 tem 18). Cada página
  é um JPEG de cerca de 140 dpi, gravado em `dados/acervo_sdoe/AAAA-MM/AAAAMMDD_PoderExecutivo/` (`--saida` muda);
  página já baixada não é baixada de novo, e há uma pausa entre páginas (`--pausa`, padrão 2 s). Com `--ocr`, gera
  `AAAAMMDD_PoderExecutivo.pdf` (a imagem com o texto do Tesseract por cima, pesquisável) e o `.txt`, mostra os
  números dos títulos de decreto achados e confere os CNPJs e CACEPEs dos decretos (abaixo). Usa o proxy, o SSL e o
  Tesseract do `.env`. Desde 14/12/2026 o OCR roda depois do download (antes, juntos: um timeout do OCR parava o
  download do mês); o download anota em `dias_do_acervo.json` cada dia com todas as páginas, e o OCR só lê a pasta.
  Cada caderno termina antes do caderno seguinte do dia. O caderno digitalizado fora de ordem (o seguinte começa numa
  página antes da dele: o Poder Executivo de 26/07/2001 está nas páginas 1755 a 1766, depois do fim do mês, e o de
  27/07/2001 nas 1551 a 1578) tem o fim achado pela posição na pasta do dia, com uns 7 pedidos a mais (decisão de
  23/12/2026; antes, a página final vinha antes da primeira e a rodada caía sem avisar). Se ele não abre a pasta, o
  dia é pulado com um aviso, para conferir no site.
  Cada dia usa um só formulário do visualizador (as páginas depois da primeira saem com um pedido a menos). Rodar de
  novo reaproveita o OCR do dia e só lê os dias que faltam. O PDF
  do dia leva o JPEG original de cada página com o texto por cima: uns 25 MB por dia de 32 páginas (antes, com a
  imagem ampliada embutida, eram uns 130 MB). Dia feito com a versão anterior é refeito uma vez (falta a conferência).
  **Conferência dos números (decisão de 10/12/2026):** nas páginas com título de decreto e na seguinte, cada linha com
  CNPJ ou CACEPE é recortada e relida 6 vezes (ampliações e tratamentos diferentes), e cada número é decidido pelo
  dígito verificador: `confere` (o OCR da página leu certo), `corrigido` (só uma das leituras passa no verificador; a
  linha diz o que o OCR da página tinha lido) ou `revisar` (nenhuma passa, ou passam duas diferentes, ou o CACEPE —
  que tem um só dígito verificador — passa numa leitura só). O decreto cujo texto chega ao pé da página também vai
  para `revisar`: o carimbo de autenticação da CEPE (2005) foi impresso por cima das últimas linhas. Tudo fica no
  `conferencia.csv` da pasta (abre no Excel; filtre a coluna `situacao`); o que ficou em `revisar` se confere pelo
  terminal (`conferir_acervo`, abaixo), não no CSV. Em 30/11/1999, os 10 números dos decretos
  do PRODEPE saíram certos (8 confere e 2 corrigidos, conferidos na imagem) e 1 decreto foi para revisar pelo carimbo.
  **Não grava nada na base e não serve ao lote.** O texto corrido sai quase todo certo (a imagem é ampliada 2x antes
  do OCR), mas os outros números (códigos NBM, quantidades) continuam saindo com dígitos trocados e não têm
  verificador: confira-os na imagem antes de levar qualquer coisa para a base. O layout desses anos (jornal em
  colunas, capa com notícias) também não passa pelo separador do lote.

### Conferência dos números do OCR do acervo (`conferir_acervo`)

Os CNPJs, CACEPEs, pés de decreto sob o carimbo e páginas sem OCR que ficaram em `revisar` no `conferencia.csv` se
conferem pelo terminal, um por um (decisão de 21/12/2026), e **não editando o CSV**: ele é refeito a partir dos
`.conferencia.json` dos dias sempre que o OCR do mês roda (também no `--so-processar` do lote histórico), e o que se
digitava nele se perdia.

```powershell
python -m ferramentas.conferir_acervo                    # todos os meses do acervo com algo a revisar, em ordem
python -m ferramentas.conferir_acervo 1999-11 1999-12    # só estes meses (de dados\historico)
python -m ferramentas.conferir_acervo 1999-11 --rever    # mostra também o que já foi revisado (para corrigir)
python -m ferramentas.conferir_acervo 1999-11 --sem-imagem  # não abre as imagens, só mostra o caminho
python -m ferramentas.conferir_acervo 1999-01 --incluir-fora-da-dbf  # também os itens de decretos fora da DBF
```

**Só o que pode ser da DBF vai para a conferência** (decisão de 22/12/2026). O decreto mais antigo da base da DBF é o
23.239, de 07/05/2001, do PRODEPE (Lei 11.675, de 11/10/1999). Para cada decreto do dia, a ferramenta lê no `.txt` o
cabeçalho (do título ao `DECRETA:`) e procura um programa da DBF: os mesmos padrões do lote e, com os erros do OCR, o
número da lei ou do decreto do PRODEPE (11.675, 21.959) com um algarismo trocado ("11.G75") ou a sigla com uma letra
trocada ("PR0DEPE"). O item `revisar` de um decreto que não cita nenhum vira `fora da DBF`: sai da conferência, mas
continua no `conferencia.csv` (com a nota do motivo) e aparece com `--incluir-fora-da-dbf`. Na dúvida, o item continua
em `revisar`: quando o `DECRETA` não é achado (o texto embaralhado entre colunas, por exemplo) ou quando o programa
só aparece no corpo do decreto. Errar para o lado de "é da DBF" só manda o item para a conferência; o contrário
esconderia um decreto da DBF, por isso a busca é tolerante. Os programas de antes da Lei 11.675 (o Fundo Cresce
Pernambuco, Lei 10.649/1991, e a primeira fase do PRODEPE, Lei 11.288/1995) eram de financiamento, geridos pelo BANDEPE
e depois pela PERPART, e não estão na base da DBF: o decreto que só cita essas leis fica fora. O que cita a sigla
PRODEPE, mesmo da fase de 1995, vai para a conferência. O escopo sai do `.txt` do dia ao montar o CSV e a fila: os meses já lidos não precisam de
OCR de novo, e as decisões já tomadas continuam valendo.

A imagem da página vem da lista dos dias baixados (`dias_do_acervo.json`); sem ela (meses baixados antes de 14/12/2026) ou com o dia fora dela, a ferramenta procura o `pNNNN.jpg` direto na pasta do dia. Se nem assim achar, avisa qual arquivo falta e mostra o item sem a imagem.

Para cada item, a ferramenta mostra o dia, a página (e a página no PDF do dia), o decreto, por que ficou para revisar e
as leituras do OCR, dizendo quais passam no dígito verificador, e **abre o recorte da imagem com a linha marcada em
vermelho**, ampliado, no visualizador de imagens do Windows. Nos dias lidos antes de 21/12/2026, a posição da linha não
estava guardada: a linha é procurada no texto do PDF do dia e, não achando, abre a página inteira. Respostas:

| Item | Resposta | O que grava |
|---|---|---|
| CNPJ ou CACEPE | `a` | a sugestão (a leitura que passa no dígito verificador) |
| | `1`, `2`... | uma das leituras listadas |
| | o número, como está na imagem (com ou sem pontos) | o número; se não passar no dígito verificador, pergunta se está impresso assim (erro de impressão) e anota isso na nota |
| | `i` | ilegível na imagem |
| Pé sob o carimbo, página sem OCR | `o` | conferido na imagem, nada se perdeu (pede uma nota opcional) |
| | `i` | ilegível (pede uma nota opcional: o que dá para ler, por exemplo) |
| Qualquer um | Enter | pula: o item continua em `revisar` para a próxima vez |
| | `v` / `g` | abre o recorte de novo / a página inteira |
| | `d` | desfaz a decisão anterior (do mesmo mês) e volta a ela |
| | `s` | sai (Ctrl+C também: nada do que já foi decidido se perde) |

- **O que já foi anotado na planilha do ano** (`revisao_AAAA.csv`, da antiga `revisao_do_acervo`, removida em
  23/12/2026: `valor_correto` e `observacao`) vem sozinho, sem perguntar de novo: vira decisão, com a nota
  `anotado em revisao_AAAA.csv` (e `não passa no dígito verificador`, se for o caso); só com `observacao`, o conferido
  fica `ver nota`. A planilha não é alterada e pode ser apagada depois de a conferência trazer as respostas dela.
- Cada decisão é gravada **na hora** em `conferencia_manual.json`, na pasta do mês. No fim de cada mês, o
  `conferencia.csv` é refeito com elas: o item decidido fica com a situação `revisado` e as colunas `conferido` (o
  número, `ilegível` ou `conferido na imagem`) e `nota`, e o resumo do lote histórico passa a contá-lo como revisado,
  não como a revisar. O OCR do mês rodando de novo não desfaz nada.
- A decisão vale para o item com as mesmas leituras do OCR. Se o dia for lido de novo e o OCR sair diferente, o item
  volta para `revisar`: a decisão antiga era sobre outra leitura.
- Com o `conferencia.csv` aberto no Excel, o Windows não deixa refazê-lo: a ferramenta avisa, as decisões continuam no
  `conferencia_manual.json` e entram no CSV na próxima vez (feche o Excel e rode de novo, ou espere o próximo OCR do
  mês).
- **CSV editado à mão** (as correções coladas no Excel, de antes desta ferramenta): antes de refazê-lo, a ferramenta e
  o OCR do mês o guardam como `conferencia_editado_AAAAMMDD-HHMMSS.csv`, ao lado, e avisam. Passe o que estava nele
  para a conferência pelo terminal. O CSV refeito só pelo OCR ou pela ferramenta não gera cópia.
- `conferencia_manual.json` ilegível (editado à mão): a ferramenta para antes de perguntar (código 2) e não o
  sobrescreve; o OCR do mês segue, com um aviso, e o CSV sai sem as decisões até o arquivo ser corrigido.
- Só lê as imagens e o PDF do mês e grava só o `conferencia_manual.json`, o `conferencia.csv` e os recortes, numa
  pasta temporária apagada no fim. Não usa a rede e não grava nada na base.
