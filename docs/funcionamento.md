# Funcionamento, decisões e limitações

Como cada parte funciona por dentro, por que foi feita assim e o que ainda não trata. Decisões tomadas pelo responsável
pelo projeto aparecem com a data.

## Escopo

- O **pipeline** (etapas 1b a 5) trata **decretos**, **editais** e as **erratas** deles (o edital entrou em 30/11/2026,
  a errata em 01/12/2026; ver "Nova espécie" e "Errata"). A portaria é só reconhecida pelo catálogo: não entra (decisão
  da DBF de 27/11/2026).
- Edital: só os da DBF/DBM que citam programa (o mesmo escopo do catálogo), gravados como `Edital 035-2026.pdf`. O
  edital da DBF/DBM que tira o efeito de outro edital entra mesmo sem citar programa (ver "Cancelamento de edital e
  despacho").
- Dentro dos decretos, só interessam os de **programas de benefício fiscal da DBF** (`regras/programas.py`). Crédito
  suplementar, utilidade pública e outros assuntos são ignorados.
- Cada decreto que a DBF não tem ganha o próprio PDF; os decretos não são agrupados como no Diário.

### Programas da DBF

Um decreto é da DBF se a ementa ou os considerandos (do início até o `DECRETA:`) citam um programa da lista
`PROGRAMAS_DBF`: PRODEPE, PROIND, PEAP, PRODINPE, PRODEAUTO e outros.

- Cada programa é reconhecido pela sigla, pelo nome oficial, pela lei ou decreto de origem e pelo anexo do RICMS-PE. O
  "Anexo 33" só vale com o Decreto nº 44.650 ou o RICMS ao lado.
- Termos genéricos soltos ("setor automotivo", "indústria naval") não marcam programa.
- Programa citado só no corpo: o decreto fica fora do escopo, mas o log traz um `[AVISO]` para conferir.
- Os programas ainda não decididos (COOPERA, fios, tecidos e confecções, monofásica, Inovar-PE e FEEF) já têm padrão em
  `PROGRAMAS_OPCIONAIS`; para incluí-los, mova-os para `PROGRAMAS_DBF`.
- Para o credenciamento por edital vale `PROGRAMAS_DE_CREDENCIAMENTO`: os programas da DBF mais a Lei de Incentivo ao
  Esporte (Lei nº 15.706/2015). Ela fica fora de `PROGRAMAS_DBF` para não mudar o escopo dos decretos.

## Captura (etapa 1)

- Só o caderno completo do dia é baixado, não os arquivos por órgão: os decretos sempre estão no caderno, e assim nenhum
  chega duas vezes.
- Uso, problemas de rede e limitações (endereços, 403, download truncado): [`uso.md`](uso.md#etapa-1-baixar-os-cadernos---baixar).

### Limpeza dos cadernos

O caderno processado por completo pode ser apagado (`pipeline/limpeza.py`; uso em
[`uso.md`](uso.md#limpeza-dos-cadernos---limpar-cadernos)). O `--separar --gravar` anota no manifesto da pasta que o
caderno foi processado, com os decretos da DBF dele; a limpeza confere essa anotação contra as pastas do pipeline e o
registro de publicações, sem reler o caderno. Decisões (09/11/2026, implementadas em 13/11/2026): a limpeza é por mês
encerrado; o comando exige uma simulação com a mesma lista; o lote histórico, com `--executar`, apaga no fim de cada
mês; o caderno com algo em erros, em leitura tesseract ou em conferir duplicata sem decisão fica guardado. *Decisão de
24/11/2026:* também fica o caderno com decreto da DBF cuja base é imagem ou ilegível e não foi comparada, para ser
reprocessado com o OCR da base sem baixar de novo (o manifesto anota `BASE EM IMAGEM`; no manifesto anterior, a limpeza
confere na base). A cascata relê
o caderno nos níveis 2 e 3, por isso a limpeza só vem depois do lote.

## Separação dos decretos (etapa 1b)

O caderno é separado pelo **texto**, não por páginas, porque as páginas do Diário têm colunas e os decretos começam e
terminam no meio delas.

- Cada decreto vai do cabeçalho `DECRETO Nº ...` (em maiúsculas, no início da linha) até as assinaturas que seguem o
  fecho, ou até o fim do anexo, se houver.
- Citações a outros decretos no corpo do texto nunca são confundidas com cabeçalho.
- Cabeçalhos e rodapés de página do Diário são removidos (nas 4 primeiras linhas de cada página: "Recife, 26 de junho de
  2026", "Ano CX Ć NÀ 114 - 9", "Diário Oficial do Estado de Pernambuco..."; desde 09/11/2026 também as variantes do dia
  1º e da edição Extra, "Recife, 1À de outubro de 2026" e "CX Ć NÀ 31 3", e as dos anos antigos, com dia da semana,
  travessão, sem o "Ano" ou com o título na mesma linha), e as ligaduras (`ﬁ cam`) são convertidas (`ficam`). Com isso,
  o texto do decreto 60929 extraído do caderno de 26/06/2026 é idêntico ao do PDF avulso da DBF.
- O **expediente do Diário** (o quadro com governador(a), vice, secretários, preços e endereço da CEPE, impresso uma vez
  por caderno) é removido pela posição: o quadro é localizado pelas linhas típicas dele (`MARCAS_DO_EXPEDIENTE`; pelo
  menos 4 tipos, entre eles o nome da CEPE e o par "GOVERNADOR(A)"/"VICE-GOVERNADOR(A)"), e toda linha da página que
  cai no retângulo dos blocos dessas linhas sai do texto. O "GOVERNADOR(A)" só conta seguido de "VICE-GOVERNADOR(A)"
  (sozinho, pode ser a assinatura de outro ato), e o quadro cresce para baixo com os blocos de cargo ("SECRETÁRIO DE
  DEFESA SOCIAL") alinhados à lista de secretários, que às vezes desce além da última marca. Antes, quando ele dividia a página com um decreto, entrava no
  meio do texto (ex.: Decreto 57.317/2024, da DBF). Nos cadernos de referência de 2026, isso só muda os decretos 61.563
  e 61.566, fora da DBF. *Decisão de 09/11/2026.*
  Nos cadernos de 2009 o quadro é diferente: o nome da CEPE vem em caixa mista (a marca não diferencia maiúsculas), a
  lista de secretários tem blocos de cargo **ao lado** do quadro (o quadro cresce também para os lados, com blocos de até
  40 pt de altura que começam dentro da altura dele e encostam nele) e o título "Governo do Estado" fica numa linha
  isolada, que sai quando a linha vizinha dela foi removida. Isso liberou os decretos 32.991, 33.024 e 33.046 (fev/2009).
  Nos 311 cadernos medidos, a única outra mudança é a saída dessa linha "Governo do Estado" solta no fim de ~36 decretos
  de 2010 e 2011 (mesmo nível, mesmo tipo); em 36.207, 36.405 e 36.446 (2011) o anexo do decreto, antes cortado, passa a
  entrar no texto. *Decisão de 09/12/2026.*
- Cada decreto leva a **data de publicação**, que é a data do caderno tirada do nome do arquivo (`AAAAMMDD_...`), e o
  nome do caderno. Com `--gravar`, os dois vão nos metadados do PDF de pendentes (campo Keywords) e acompanham o decreto
  até a etapa 5. O `manifesto.json` não é usado para isso.
- **Página sem texto:** a página digitalizada e, desde 17/11/2026, a página com **texto ilegível** (a fonte não converte
  os caracteres para Unicode e eles saem como códigos de controle) geram o aviso "páginas digitalizadas ou com texto
  ilegível [...]: atos nelas não foram vistos (precisam de OCR)", no `--separar` e no catálogo, e o caderno não é
  apagado pela limpeza. Antes, os atos da página ilegível sumiam sem aviso. O texto da página continua no texto do
  caderno, como antes. Nos cadernos baixados (2010, 2020, 2021 e 2026), as 31 páginas ilegíveis, lidas por OCR, eram
  balanços de empresas, sem decreto. *Decisão de 17/11/2026.*
- Como o recorte de página não serve, o PDF de cada decreto é gerado de novo a partir do texto, em Liberation Sans, só
  com título e linhas. Antes de ser guardado, ele é relido, e o texto e o número precisam bater, senão nada é gravado.
  Esse PDF é intermediário; o layout da DBF vem na etapa 4.

**Limitação, decreto republicado com anexo:** o `(REPUBLICADO POR HAVER SAÍDO COM INCORREÇÃO NO ORIGINAL)` vem depois das
assinaturas e antes do `ANEXO I`. O separador encerra o ato nas assinaturas (o marcador não é assinatura) e deixa os
anexos de fora. No Decreto 61.055 (caderno de 15/07/2026), o texto separado tem 1.670 caracteres e o ato inteiro, 14.787.
Não foi alterado, para a comparação com a base não regredir; o catálogo marca o decreto como republicado. *Decisão de
04/11/2026: fica assim, sem os anexos.*

## Lote (etapas 2 a 5)

### Etapa 2: identificação

| Situação do PDF | Destino |
|---|---|
| Não abre, vazio, sem páginas ou com senha | `dados/erros` |
| Digitalizado (total ou parcialmente) | `dados/leitura tesseract`, com o nome original |
| Errata de decreto ou de edital | gera o arquivo da errata (ver "Errata") |
| Começa por Lei, Portaria, outra errata... | descartado |
| Sem cabeçalho reconhecível, ou com cabeçalhos de mais de um ato | `dados/erros` (revisão manual) |
| Decreto ou edital | segue para a etapa 3 |

- O cabeçalho `DECRETO Nº ...` precisa estar no início do texto e em maiúsculas, para não confundir o ato com decretos
  citados.
- PDF com mais de um ato, ou sem cabeçalho reconhecível, nunca é descartado: vai para revisão manual.
- O **tipo** do decreto é lido só pelo **início** da ementa, porque "prorrogação" aparece também na ementa da revogação e
  no corpo da renovação. Tipos: concessão, alteração, alteração da norma do programa, prorrogação, renovação, segunda
  prorrogação/renovação, transferência, migração, revogação, terceirização e PROIND. Decreto de tipo não reconhecido vai para
  `dados/erros`.
- **Página digitalizada:** menos de 20 caracteres (sem espaços) e uma imagem cobrindo 10% ou mais da área. O brasão da
  CEPE cobre cerca de 3% e não dispara; o Decreto 35945, que é uma imagem, cobre 29%. PDF sem nenhum texto extraível
  também vai para OCR.

**Limitações:**

- O OCR só lê o PDF da base em imagem ou ilegível, na comparação com o caderno (ver "Republicação"). Os PDFs de imagem
  da pasta de pendentes continuam só separados em `leitura tesseract`, e as páginas digitalizadas dos cadernos ainda
  não são lidas (fase 3 do [plano do OCR](plano_ocr.md), a fazer).
- PDF com cabeçalho em texto (20 caracteres ou mais) e corpo em imagem não é detectado como digitalizado: é lido como
  texto, não casa com nenhum cabeçalho e vai para `dados/erros`.

### Etapa 3: duplicidade e republicação

- PDF **com** data de publicação (veio de `--separar --gravar` com caderno datado): vale a regra de republicação (seção
  [Republicação](#republicação)). Uma republicação nunca é descartada só por ter o número de um arquivo da base.
- PDF **sem** data (posto à mão em pendentes): regra antiga. O nome `Decreto {numero}.pdf` (número sem separador de
  milhar) é comparado com a pasta da DBF; se já existir, o PDF é descartado. Um PDF repetido no mesmo lote vai para
  revisão manual.
- A base é tratada como pasta plana (sem subpastas). Maiúsculas e minúsculas não diferenciam nomes, porque a base fica
  no Windows.

**Edital de mesmo número em outra série (decisão de 03/12/2026, `pipeline/serie.py`).** Em 2011 a DBM numerava à parte
cada série de editais: credenciamento do PEAP, renovação e revogação do credenciamento do PEAP e PRODEAUTO (e, até 2012, PRODEAUTO
e PEAP ainda se cruzam). A base resolve a colisão com a série no nome, só quando ela acontece ("Edital 016-2011
PEAP.pdf" e "Edital 016-2011 PRODEAUTO.pdf"; o "Edital 041-2011.pdf", único, sem sufixo). O pipeline segue a mesma
regra, sem renomear nada da base:

- a série é a sigla do programa, mais o tipo do título quando não é credenciamento: `PEAP`, `PEAP Renovacao`,
  `PRODEAUTO`, `PEAP Revogacao` ("EDITAL DE REVOGAÇÃO DBM Nº 001/2011 - CREDENCIAMENTO ..."). Todos os editais da DBF de 2011 e 2012 dos cadernos baixados têm série
  reconhecida;
- os arquivos da base com o mesmo nome padrão dizem a série pelo nome ou, sem sufixo, pelo texto (o PDF é lido; por
  isso a comparação e a gravação ficam um pouco mais lentas nos editais com número repetido);
- se o arquivo sem sufixo é da mesma série, ele é este edital: o nome continua o padrão e a regra de republicação não
  olha os arquivos das outras séries;
- se a base tem o número em outra série, ou já tem este edital com o sufixo, o nome ganha a série: a renovação 041/2011
  fica "Edital 041-2011 PEAP Renovacao.pdf", com o aviso "a base tem o mesmo número em outra série (...)". A série entra
  na chave do ato no registro de publicações ("2011 PEAP Renovacao"), nas republicações e no nome em pendentes;
- dois editais do mesmo número no mesmo lote, nenhum na base: o primeiro gravado fica com o nome padrão e o segundo,
  com a série (também na simulação). No caderno, os dois vão para pendentes com a série no nome intermediário
  ("... p15 PRODEAUTO.pdf");
- errata (decisão de 04/12/2026): sem colisão, o nome de sempre ("Edital 041-2011 Errata.pdf", "... Errata 2.pdf").
  Com o número em mais de uma série, TODA errata leva a série do edital que corrige, também a do edital sem sufixo:
  "Edital 016-2011 PEAP Errata.pdf", "Edital 016-2011 PEAP Errata 2.pdf", "Edital 016-2011 PRODEAUTO Errata.pdf".
  O edital é o da série que a errata cita no título ou o único cujo texto traz o trecho do "onde se lê" ou o CACEPE
  dela. A errata que a base já tem, com qualquer desses nomes (também sem a série), é descartada como duplicata;
- errata antiga sem a série no nome numa colisão ("Edital 016-2011 Errata.pdf", gravada antes da colisão ou à mão):
  é a única exceção ao "nada da base é renomeado". Quando o lote grava uma errata do número, ou o edital que cria a
  colisão, ela é renomeada para o nome com a série do edital que corrige (achado pelo texto dela, como o de uma
  errata nova), na ordem dos nomes antigos e depois das que já têm a série; o registro acompanha. Assim a segunda
  errata do PEAP sai "PEAP Errata 2" e a primeira vira "PEAP Errata". Na simulação, só aparece no log ("renomeado
  na DBF: ..."). Se não der para saber de qual edital é uma errata antiga, a errata nova vai para revisão manual
  (renomeie a antiga à mão com a série);
- revisão manual: colisão com a série deste edital não reconhecida, colisão com um arquivo sem sufixo sem texto legível
  (imagem) e errata de um número que a base tem em mais de uma série quando nada nela aponta um edital só. Um arquivo
  da base com sufixo que não é série conhecida é tratado como sem sufixo: lido pelo texto e, em imagem, revisão manual
  (escolha da DBF, 07/12/2026); a mensagem pede para renomeá-lo à mão com a série. Além dos programas, o nome reconhece
  as séries de editais da DBM fora deles (`SERIES_FORA_DOS_PROGRAMAS`): "Maquinas Pesadas", o credenciamento de
  máquinas pesadas de 2011 (Decreto nº 33.719/2009), que a base guarda como "Edital 001-2011 Máquinas Pesadas.pdf". No
  `--separar --gravar` o edital fica como `REVISÃO MANUAL (...; não gravado)` e o `lote_historico` para no mês.

**Limitações:**

- A checagem de pastas sobrepostas compara caminhos já resolvidos, sem diferenciar maiúsculas. A mesma pasta acessada por
  dois caminhos de natureza diferente (por exemplo, `G:` e um caminho de rede UNC) não é detectada.

### Etapa 4: normalização

Cada decreto inédito é recriado em `dados/normalizados/` (com o nome final, que numa republicação tem sufixo) com o
layout dos decretos da DBF:

- fonte de 12 pontos, Liberation Serif (mesmas medidas da Times New Roman, que é proprietária e não pode ser
  versionada);
- texto justificado, sem negrito, itálico, sublinhado ou link;
- título e assinaturas centralizados, ementa no bloco da metade direita;
- recuo na primeira linha de artigos, incisos, alíneas e do fecho; trechos citados de decretos de alteração recuados dos
  dois lados; uma linha em branco entre parágrafos;
- sem logomarca e sem assinaturas. Os seis modelos têm o mesmo layout, então há um gerador só, para qualquer tipo.

O texto chega em linhas fixas, sem marca de parágrafo, e a estrutura é recuperada: uma linha abre parágrafo novo se
começa como dispositivo (`Art. 1º`, `I -`, `a)`, `1.1.`, `Parágrafo único`), considerando ou `DECRETA:` e a linha
anterior terminou uma frase. Essas regras ficam na `Especie` (`inicios_com_recuo` e `inicios_sem_recuo`). Nos seis
modelos, a divisão em parágrafos é idêntica à do Word.

- O PDF gerado é relido: texto, número e tipo precisam bater, senão ele é descartado e o original vai para `dados/erros`
  com o motivo (por exemplo, um caractere que a fonte não tem).
- O `--simular` também gera e confere o PDF, numa pasta temporária, sem gravar nada.
- Pontos de atenção viram `[AVISO]` no log: ementa não encontrada, fecho ausente, citação sem aspas de fechamento, anexo.
- Um PDF normalizado que sobrou de uma execução anterior é substituído: é cópia derivada, não a base.

**Limitação:** a estrutura é inferida do texto. Um erro de inferência (parágrafo não separado, ou separado a mais) só muda
o espaço em branco, nunca o texto, que é conferido. Atos com anexo mantêm as linhas do anexo como estão, sem reorganizar
tabelas.

### Etapa 5: gravação na base

O PDF normalizado vai para a pasta da DBF como `Decreto {numero}.pdf`:

1. O programa confirma que o PDF se identifica como o decreto esperado e que o nome ainda não existe na base (alguém pode
   ter salvado o mesmo decreto depois da etapa 3).
2. Copia para um `.part` na própria pasta da DBF e compara o SHA-256 do que foi gravado com o do PDF gerado.
3. Só então dá o nome final. No Windows, o renomear recusa um nome que já existe, então um decreto da base nunca é
   sobrescrito. O arquivo final é relido.
4. O original de `dados/pendentes` e a cópia de `dados/normalizados` só são apagados depois dessa conferência.

- Numa republicação, o nome final pode ter sufixo (`Decreto N (republicação).pdf`), e a conferência do passo 1 compara
  o número lido do texto com o nome sem sufixo. Se for preciso renomear arquivos da base antes (publicação mais
  antiga que a gravada), as renomeações vêm antes do passo 2 e são desfeitas se qualquer passo falhar.
- Se alguém salvou o mesmo decreto durante o lote, o original é descartado como duplicado (PDF sem data). Com data, o
  PDF fica em pendentes para o próximo lote, porque o nome tomado não prova que é a mesma publicação.
- Se o conteúdo gravado não conferir, o arquivo sai da base e o original vai para `dados/erros`.
- O `.part` é o único arquivo temporário na pasta sincronizada com o Drive e só existe durante a cópia.
- Falhas de acesso e o que fazer: [`uso.md`](uso.md#lote-etapas-2-a-5).

## Errata

Desde 01/12/2026 a errata de decreto e a de edital entram no pipeline (`leitura/separador.py`, `pipeline/errata.py`,
`normalizador.gerar_pdf_da_errata`). A errata não tem número próprio: a chave dela é o ato que ela corrige (espécie,
número e ano), lido do começo do texto pela mesma regra do catálogo.

**Separação.** `separar_caderno` devolve as erratas em `ResultadoSeparacao.erratas`, cada uma com o ato referido, a
página e a coluna da página em que começa (a posição da primeira linha dela, nas faixas de coluna dos blocos de
texto). A errata de edital vai até o cargo de quem assina; a de decreto, que não tem assinatura, até antes do título da
seção seguinte. O cabeçalho do ato corrigido repetido no começo da errata (`ERRATA` / `EDITAL DBF Nº 016/2020`) não
vira um ato a mais. Errata de portaria e de outras espécies fica só no catálogo.

**Escopo (`--separar --gravar`).** A errata vai para `pendentes` se o ato referido é da DBF: o órgão que ela traz não é
de fora do escopo da espécie (`No EDITAL DPC Nº ...` fica fora) e há ao menos um sinal (o original está na base, o ato
está no escopo nos cadernos lidos na mesma rodada, ou a errata cita programa da espécie). A errata de edital que não traz
o órgão junto do número precisa ainda de um sinal da DBF no próprio texto (DBM/DBF, "Diretoria de Benefícios Fiscais",
um programa ou um CACEPE; decisão de 07/12/2026): sem ele, fica fora mesmo que a base tenha um edital de mesmo número
("PROCESSO Nº 034/2011 – EDITAL DE SELEÇÃO Nº 003/2011", 11/11/2011). Nos 308 cadernos baixados (2010 a 2022), as 25
erratas de edital sem órgão eram todas de outros órgãos. O número de um processo, licitação, concorrência, pregão,
tomada de preços, convite, contrato ou leilão entre "Edital" e o "nº" não é o do edital ("ERRATA DE EDITAL / PROCESSO
LICITATÓRIO Nº 016/2011", CEHAB). A linha do log traz a página,
a coluna e o motivo: `Decreto 58509 Errata.pdf | p. 10, coluna 2 | errata de Decreto 58509.pdf | ERRATA (gravada em
pendentes: Decreto 58509.pdf está na base)`. No manifesto a errata é anotada como espécie `Decreto Errata`.

**Arquivo na base (lote).** Decisões de 30/11/2026, pelos exemplos da base (`tests/amostras`):

| Errata de | Arquivo | Conteúdo |
|---|---|---|
| edital | `Edital 064-2025 Errata.pdf` | só a errata, no layout do edital: `ERRATA` em negrito, o texto (`Onde se lê`, `Leia-se` em parágrafos próprios), data, nome em negrito e cargo |
| decreto | `Decreto 58509 Errata.pdf` | o decreto da base inteiro, com `(Vide errata no final do texto.)` abaixo do título e, no fim, `ERRATA`, `(Publicada no Diário Oficial de 14 de maio de 2025, pág. 10, coluna 2.)` e o texto da errata em parágrafos; título e `ERRATA` em negrito, como no exemplo |

- O decreto original continua na base; o arquivo da errata é novo. A página é a do caderno (a impressa no topo dela);
  a coluna é obrigatória.
- O lote processa os PDFs em ordem de publicação: o decreto publicado antes é gravado antes da errata dele.
- No registro de publicações a errata é a espécie `Decreto Errata` / `Edital Errata`, com o número e o ano do ato.
- O arquivo `Decreto N Errata.pdf` não é uma publicação do número: fica fora da família na regra de republicação.
- Com os exemplos da base, os arquivos gerados para o Decreto 58.509 (decreto de 30/04/2025 e errata de 14/05/2025) e
  para o Edital 064/2025 (errata de 29/07/2025) dão texto idêntico ao da base.

**Segunda errata do mesmo ato (decisão de 01/12/2026):** `Decreto 58509 Errata 2.pdf`, `Errata 3` e assim por diante
(`Edital 064-2025 Errata 2.pdf` no edital). Cada arquivo traz só a sua errata (no decreto, com o decreto da base). O
lote compara a errata com cada arquivo de errata do ato na base: se um deles já traz o texto dela, é a mesma errata e
ela é descartada como duplicata; senão, ganha a ordem seguinte à maior que existe. No `--separar`, "já existe na DBF"
só quando uma errata da base traz o mesmo texto.

**Original em imagem (decisão de 09/12/2026):** quando o decreto da base é imagem (escaneado, sem texto para
reescrever, como o Decreto 32.020/2008, corrigido nas erratas de 19 e 21/02/2009), o arquivo da errata copia as páginas
do PDF da base e acrescenta depois delas as páginas da errata (`ERRATA`, a nota da publicação e o texto), sem a nota
`(Vide errata no final do texto.)`, que não dá para escrever na imagem. Para comparar com a errata seguinte e na
conferência da gravação, um arquivo de errata que começa por páginas-imagem e termina em páginas de texto é lido pelas
páginas de texto. Na simulação, a errata "gravada" fica na memória do lote: a seguinte do mesmo ato é comparada com ela
(antes, ia para revisão porque o arquivo não existia).

**Revisão manual (pasta `erros`):** o original da errata de decreto não está na base ou está corrompido; a coluna não foi achada; um arquivo de errata do ato na base não tem texto legível (não dá para saber se é a
mesma errata); a errata não traz o ano do edital.

## Republicação

Um decreto pode sair mais de uma vez com o mesmo número ("republicado por haver saído com incorreção", ou repetido na
Extra). *Decisões de 06/11/2026:*

| Situação | Resultado |
|---|---|
| Número que a base não tem | `Decreto N.pdf` |
| Publicação mais nova de um número já gravado, texto diferente | `Decreto N (republicação).pdf`; a próxima, `Decreto N (republicação 2).pdf`, e assim por diante |
| Publicação mais antiga que a já gravada | os arquivos da base são renomeados um passo adiante e a que chega fica com `Decreto N.pdf` |
| Texto idêntico ao de uma publicação já gravada (qualquer data) | duplicata: não grava, só anota no registro |
| Mesmo dia, edição normal e Extra | a normal conta como a mais antiga; no mesmo caderno, vale a página |
| Arquivo da base sem registro, texto idêntico (critério de `comparacao.py`) | duplicata |
| Arquivo da base sem registro, texto diferente | PDF normalizado em `dados/conferir duplicata/Decreto N (conferir duplicata).pdf`; nada muda na base |
| Arquivo da base sem registro, digitalizado ou com texto ilegível, **com o OCR ativo** | o PDF da base é lido por OCR (`pipeline/comparacao_ocr.py`): sem nenhuma diferença que o OCR não explique, é duplicata e o registro anota `duplicata (base lida por OCR)`; com qualquer diferença, ou com o OCR de confiança média abaixo de 80, vai para conferência (as diferenças aparecem no `--conferir`). Nunca grava nem renomeia na base por causa do OCR. *Decisão de 23/11/2026 (fase 5 do [plano do OCR](plano_ocr.md))* |
| Arquivo da base sem registro, digitalizado (imagem, sem texto para comparar), **sem OCR** (OCR desligado, Tesseract ausente, OCR sem texto aproveitável ou PDF com mais de 10 páginas) | conta como já existente e o registro anota `base é imagem (não comparado)`; vai para conferência só com sinal de republicação: a marca "(REPUBLICADO ...)" no caderno, outro texto do mesmo número no mesmo lote ou no registro. *Decisão de 10/11/2026* |
| A mesma publicação (data, caderno e página) já no registro | ignorada: rodar o lote de novo não muda nada |

- **Duas passagens no lote.** A primeira lê a data de publicação de cada PDF de pendentes e ordena o lote; a segunda
  decide o nome (`pipeline/republicacao.py`) antes de gerar e gravar.
- **Texto idêntico** = mesmo hash do texto normalizado (`pipeline/publicacao.py`), que usa os mesmos elementos da
  comparação: espaços, quebras de linha, ligaduras e aspas curvas não contam.
- **Arquivo "do número" na base** inclui nomes fora do padrão que começam pelo nome padrão (`Decreto 61055 (1).pdf`,
  `Decreto 61055-A.pdf`, mas não `Decreto 610551.pdf`). Como não constam do registro, caem na conferência manual.
- **Nomes parametrizáveis:** os sufixos ficam na `Especie` (`sufixo_republicacao`, `sufixo_republicacao_n`,
  `sufixo_conferir`).

### Registro de publicações

`dados/registro_publicacoes.json` (fora do Git; `REGISTRO_PUBLICACOES` no `.env`) guarda, para cada publicação que passou
pela etapa 3 com data: espécie, número, data de publicação, caderno, página, hash do texto, nome do arquivo e situação
(`gravado`, `duplicata`, `conferir duplicata` ou `base é imagem (não comparado)`). O `--conferir` acrescenta a decisão
(`decisao`, `decidido_em`): "mantida a base", ou "substituída pelo Diário", que passa a publicação a `gravado`. É com ele que o lote sabe a data de cada arquivo da base.

- Escrita atômica (arquivo `.tmp`, gravação forçada no disco e troca de nome): uma queda no meio deixa o registro
  anterior.
- Registro ilegível interrompe o programa sem tocar em nada, até alguém restaurar ou apagar o arquivo.
- Antes de renomear ou gravar na base, a operação é anotada no registro (`operacao_em_andamento`). Na próxima execução,
  o programa compara os arquivos da base com cada passo da operação: se tudo foi feito, conclui o registro; se parou no
  meio, desfaz as renomeações; se nada confere, pede conferência manual.

**Limitações:**

- Um texto idêntico mais antigo que chega depois de um mais novo é descartado, e o arquivo gravado fica com a data da
  publicação mais nova.
- Texto cortado ou com o expediente do Diário misturado (seção seguinte) muda o hash e pode gerar uma republicação ou um
  "conferir" falso.
- O registro é local: duas máquinas rodando lotes teriam registros diferentes.
- Duplicata idêntica ao arquivo da base, barrada já no `--separar --gravar`, não entra no registro (só as descartadas
  pelo lote entram).
- O mesmo número duas vezes na mesma página de um caderno colide em pendentes.

## Cadernos antigos (ano-limite)

Sondagem de 06/11/2026: amostra do S3 (Executivo e Extra), duas janelas de 10 dias úteis por ano, de 2010 a 2025. O
pipeline lê corretamente os cadernos de **2020 em diante**; de julho a novembro de 2019 a amostra também saiu limpa, mas
é pequena. Desde 11/11/2026 a leitura em cascata (abaixo) recupera a maior parte dos decretos de 2010 a 2019, mas o lote
histórico continua começando em 2020.

| Período | Problema | Na amostra |
|---|---|---|
| 2012 a jun/2019 | **Ordem das colunas:** o PyMuPDF entrega o texto fora da ordem de leitura; um decreto é cortado no meio e o final cai no bloco do vizinho | 10% a 20% dos decretos; 2 a 5 da DBF por ano (ex.: Decreto 47.225, 22/03/2019); recuperados pelo nível 3 da cascata desde 11/11/2026 |
| até 2010 (mudou entre set/2010 e mar/2012) | **Fecho antigo** `PALÁCIO DO CAMPO DAS PRINCESAS, em 18 de março de 2010.`, sem "Independência do Brasil." | todos os decretos de 2010; recuperados pelo nível 2 desde 11/11/2026 |
| 2010 | **Ementas antigas:** "Introduz modificações no Decreto ..., que concede incentivo do PRODEPE" e "Dispõe sobre a fruição de estímulo ... PRODEPE" | 4 de 36 decretos da DBF sem tipo; reconhecidas desde 11/11/2026 |
| 2010 (base da DBF) | **PDF da base com texto ilegível:** o texto é selecionável, mas a fonte não tem conversão para Unicode e sai como códigos de controle (`\x01`, `\x02`...); a comparação dava ~1% de similaridade | Decretos 34529, 34530, 34532 e 34534; desde 12/11/2026 o leitor trata a página como digitalizada (`FRACAO_MAX_ILEGIVEL`, em `leitura/reader.py`) e o relatório mostra "PDF da base é imagem ou ilegível" |
| todos os anos, até 2026 | **Expediente do Diário** (lista de secretários, preços, endereço da CEPE) entrava no texto do decreto da mesma página | resolvido em 09/11/2026 (ver "Separação"); sobram 6 casos em 2014, 2018 e 2019, junto com o problema das colunas |
| 2012, 2019 e 2025 | Abertura de quem substitui o titular: **"A VICE GOVERNADORA, NO EXERCÍCIO DO CARGO..."**, **"O PRESIDENTE DA ASSEMBLÉIA LEGISLATIVA ..., NO EXERCÍCIO DO CARGO DE GOVERNADOR"** | aceita desde 09/11/2026 |

Os buracos na numeração das amostras não são do separador: os números que faltam não aparecem em nenhum caderno
baixado, o que bate com Extras ausentes do S3.

*Decisões de 06/11/2026:* "Introduz modificações no Decreto ..., que concede incentivo" conta como **alteração**, e
"Dispõe sobre a fruição de estímulo" (Decreto 34.733/2010, que no artigo 1º concede o estímulo) como **concessão**.
Aplicadas em 11/11/2026 (`TIPOS_DECRETO`, em `regras_atos.py`). "Introduz modificações" sem "que concede incentivo
(ou estímulo)" adiante continua sem tipo: é a alteração de decreto normativo.

*Decisão de 17/11/2026:* o cabeçalho da página ("4 / Diário Oficial do Estado de Pernambuco - Poder Executivo / Recife, 4
de setembro de 2010") também sai quando o PDF o guarda no meio do texto da página, e não no topo (`_cabecalho_no_meio`,
em `leitura/separador.py`). Fora das primeiras linhas, só sai o conjunto: o título do Diário e a data do topo em linhas
vizinhas, mais o número da página ao lado, se houver; uma linha sozinha (uma citação do Diário Oficial, uma data) fica.
Casos que motivaram: 8 decretos de setembro a dezembro de 2010 (35.553, 35.691, 35.790...), com o cabeçalho no meio do
texto. Medição em 3.948 decretos de 609 cadernos: 417 decretos mudam (66 da DBF; 376 de 2010, 3 de 2020, nenhum da DBF
em 2020 ou depois), quase todos só perdendo as linhas do cabeçalho; 6, fora da DBF, passam a levar o anexo do próprio
decreto, que o cabeçalho no meio cortava. Nenhum decreto muda de nível na cascata, e os 86 decretos de referência de
2026 saem idênticos.

*Decisão de 16/11/2026:* os códigos de controle 0x80 a 0x9F que a fonte do PDF entrega no lugar de um caractere da
codificação do Windows (cp1252) são convertidos na limpeza do texto (`limpar_ligaduras`, em `regras_atos.py`): 0x80 vira
"€", 0x93/0x94 viram aspas etc. Caso que motivou: o Decreto 35.237/2010, "vinho tinto, acima de 8 € a garrafa", com o €
gravado como 0x80 e sem desenho na fonte (o Diário mostra um espaço); o PDF gerado não conseguia reproduzir o código e o
`--separar --gravar` falhava. Em 609 cadernos (2010 a 2026), é o único decreto com um desses códigos.

*Decisões de 03/12/2026:* "Reduz" também é verbo de norma, e "concedidos a estabelecimentos" (genérico) não conta como
incentivo concedido a uma empresa: o Decreto 37.653/2011 ("Reduz o prazo de utilização dos incentivos fiscais do PRODEPE
concedidos a estabelecimentos importadores de pescado") passa a ser **alteração de norma** e não para mais o lote por
`DBF sem tipo`. E o decreto de alteração de norma que a base não tem **não vai para pendentes**: a base guarda só atos
de empresa (nenhum dos decretos de norma de 2010 está nela). O `--separar --gravar` mostra `NORMA SEM EMPRESA (a base não
guarda decreto de norma de programa; não gravado)`, com o aviso "decreto de norma do programa, sem empresa: não gravado;
confira se a base deveria tê-lo", e o `lote_historico` mostra a contagem no resumo do mês, sem parar. Se a base já tiver
o número, o decreto segue o caminho normal (comparação com a base).

*Decisões de 13/11/2026:* "Introduz modificações nos Decretos ..., que dispõem sobre incentivos do PRODEPE concedidos
à empresa" (35.947/2010) é **alteração**. A **alteração de norma** passa a valer também, de forma geral, para a ementa
que altera, regulamenta ou dispõe sobre um programa sem nomear empresa nem incentivo concedido (`_NORMA_DE_PROGRAMA`, em
`regras_atos.py`): 34.560, 34.566, 35.092, 35.691 e 36.043, de 2010, nenhum deles na base. Medição em 3.868 decretos
de 604 cadernos: só esses 7 decretos da DBF (6 números) mudaram de tipo e nenhum decreto mudou de escopo; 28 decretos fora
da DBF (PJES, PETE etc.) ganharam o tipo, que para eles só aparece no catálogo. Com isso, 2010 inteiro (S3, 214
cadernos do Executivo) fica com 246 decretos da DBF, nenhum reprovado.

*Decisões de 09/12/2026 (decretos de 2009):* "Estabelece ..." sobre um programa sem empresa também é **alteração de
norma** (`_NORMA_DE_PROGRAMA` aceita Regulamenta, Reduz, Estabelece, Dispõe): 32.994 ("Estabelece termo final..."). A
**concessão** reconhece "fruição do estímulo" (32.997) e a **alteração** reconhece "que dispõe sobre a fruição" (32.999).

*Decisão de 12/11/2026:* o decreto que cita o programa só nos considerandos (não na ementa) e cuja ementa não tem
tipo reconhecido fica **fora do escopo da DBF**, com o aviso "cita um programa da DBF só nos considerandos e a ementa
não tem tipo reconhecido; tratado como fora do escopo, confira" (`criterio.da_dbf`). Caso que motivou: o Decreto
34.519/2010, que altera o decreto do parcelamento de débitos do ICMS e não está na base. Nos 454 cadernos medidos, foi o
único a mudar. Não vale para o texto com cabeçalho de outro ato (misturado): esse continua reprovando.

*Decisões de 09/11/2026:* a abertura de quem substitui o titular é aceita (`ABERTURA_DO_CORPO_DECRETO`, em
`regras_atos.py`). Um bloco de outra espécie que começa como decreto ("DECRETO Nº 30.257, DE 12 DE MARÇO DE 2007, BAIXOU
AS SEGUINTES PORTARIAS:") vai para revisão manual. O decreto reprovado em todos os níveis da cascata vai para revisão
manual.

### Leitura em cascata

Cada decreto passa por um **critério de aprovação** (`leitura/criterio.py`); se reprovar, é relido no nível seguinte
(`leitura/cascata.py`), até algum aprovar. O decreto aprovado no nível 1 sai exatamente como o separador o entrega,
salvo quando tem um trecho de outro ato no meio (abaixo).

Critério (um decreto só passa se cumprir tudo):

- o fecho da espécie aparece exatamente uma vez. Sem ele, o motivo é `fecho antigo` se houver o fecho de até 2010
  (`Especie.fechos_anteriores`), senão `sem fecho`; duas ou mais vezes, `fecho repetido`;
- a abertura do corpo vem nos primeiros 1.800 caracteres;
- não há outro cabeçalho da espécie no início de uma linha do texto (`outro cabeçalho`);
- o fim do cabeçalho ("DECRETA:" ou "DECRETA.") aparece no máximo uma vez; duas ou mais, `corpo de outro ato` (o
  texto levou o corpo de outro ato no lugar do próprio: Decreto 37.174/2011, com o final do 37.176). Se for de programa
  da DBF, aparece pelo menos uma vez; sem ele, `sem DECRETA` (o texto juntou o começo do decreto ao final de outro:
  Decretos 37.491 e 37.496/2011);
- não sobra trecho do expediente do Diário (`expediente`: linhas inteiras em maiúsculas do quadro, como "COMPANHIA
  EDITORA DE PERNAMBUCO" ou "SECRETÁRIOS DE ESTADO"; "Secretários de Estado" no corpo do ato não conta);
- se for de programa da DBF, o tipo é reconhecido (`DBF sem tipo`).

| Nível | Leitura | Situação |
|---|---|---|
| 1 | leitura atual do separador | implementado (etapa B) |
| 2 | ordem do PDF, aceitando o fecho de até 2010 como fim do decreto e no critério | implementado |
| 3 | leitura por coluna (`separador.linhas_por_coluna`), com os dois fechos aceitos | implementado |
| — | nenhum aprovou | o decreto fica com `nivel_de_leitura=None`, os motivos em `reprovacao` e o aviso "reprovado no critério de leitura (...) em todos os níveis; revisão manual" |

O decreto recuperado nos níveis 2 ou 3 sai com o texto desse nível e o aviso "lido no nível N (...): a leitura atual
reprovou (...); confira o texto". O reprovado em todos os níveis **não** vai para pendentes: o `--separar --gravar`
mostra `REVISÃO MANUAL (reprovado no critério de leitura: ...; não gravado)`, e o `lote_historico` para no mês.

Os níveis 2 e 3 releem o caderno inteiro (uma vez por caderno, com cache) e separam de novo só a espécie do decreto
reprovado; o ato de mesmo número mais perto da página original é o escolhido e, na mesma página, o de início mais
parecido (03/12/2026: em 2011 cada série de editais da DBM tinha numeração própria, e o caderno de 14/06/2011 traz na
página 15 um edital de renovação do PEAP e um de credenciamento do PRODEAUTO, ambos 007/2011).

**Leituras divergentes (03/12/2026).** O decreto da DBF aprovado no nível 1 ou 2 também é comparado com a leitura por
coluna. Se a leitura por coluna também passar no critério e as duas tiverem menos de 95% de palavras iguais
(`similaridade_entre_leituras`), uma delas misturou o texto com o de outro ato, e o critério não tem como saber qual: o
ato vai para revisão manual com o motivo `leituras divergentes`. Casos que motivaram: os Decretos 37.359, 37.487 e
37.489/2011 e os editais de novembro de 2011, aprovados com o texto de outro ato. Na medição (setembro a dezembro de
2011 e a amostra de 2010 a 2026), todos os casos inspecionados tinham de fato a leitura aprovada errada; de janeiro a
agosto de 2011, mais dois: 36.810 (a leitura do nível 2 levou os incisos "Coordenador Técnico, símbolo CAS-1" de outro
decreto) e 37.015 (a leitura do nível 2 perdeu cerca de 1.400 palavras do anexo).

**A base decide (07/12/2026).** Se a base já tem o decreto com leituras divergentes, as duas leituras são comparadas com
o arquivo da base. Se só uma tiver 95% ou mais de semelhança com ele (o mesmo limite do `lote_historico`), vale essa
leitura: o decreto segue como aprovado ("já existe na DBF"), com um aviso que diz qual leitura valeu e a semelhança de
cada uma. Se nenhuma conferir (ou as duas), continua a revisão manual, e o aviso traz as duas semelhanças.

**Regra da numeração (09/12/2026).** Antes da base, na própria leitura (`leitura/cascata.py`): vale sozinha a única das
duas leituras cujos artigos vêm em sequência (1, 2, 3... sem pular nem repetir) e que tem pelo menos 90% das palavras
dentro da outra leitura, na mesma ordem: é a versão limpa contida na versão misturada. Caso que motivou: o Decreto
37.625/2011, inédito, em que a leitura normal emendou os artigos 9 a 18 de um decreto sobre estagiários aos artigos 1 a 3
e perdeu os 4 e 5; a leitura por coluna (artigos 1 a 5) está certa. Nos 16 casos de leituras divergentes dos cadernos
medidos, a regra decide só o 37.625 e o 36.810 (os dois pela leitura por coluna, conferidos à mão); nos outros 14 as duas
leituras têm a numeração em sequência ou nenhuma tem, ou a limpa não está contida na outra (41.062 e 45.629 a 45.633,
de 71% a 86%; no 45.633 as duas leituras estão erradas), e eles seguem para a base decidir ou para a revisão manual.

**Leitura por coluna (nível 3):** em cada página, um bloco de texto mais largo que 60% da página (título, quadro largo)
divide a página em trechos; dentro de cada trecho, as colunas são as faixas horizontais ocupadas pelos blocos, e os
blocos são lidos coluna a coluna, de cima para baixo. O expediente e o topo da página saem como no nível 1.

**Trecho de outro ato no meio do decreto (13/11/2026).** O PDF pode guardar fora de ordem um bloco de outro ato (tabela,
anexo, aviso da Casa Civil) que cai no meio de um decreto com fecho e abertura certos, e o critério não vê. Caso que
motivou: o Decreto 35.173/2010, que parou o lote histórico em junho de 2010 com 89,62% de similaridade com a base: a
"PLANILHA DE CÁLCULO ANALÍTICO" de outro ato, no alto da coluna da esquerda da página 8, é guardada por último na página
e entrava entre as páginas 8 e 9 do decreto. Por isso, o decreto da DBF aprovado no nível 1 ou 2 é comparado com a
leitura por coluna (`trecho_intruso`): se a única diferença relevante for um bloco contínuo de 30 ou mais palavras que
só existe no texto aprovado (até 5 outras palavras diferentes), e a leitura por coluna passar no critério, sai a leitura
por coluna (nível 3). O bloco pode estar no lugar de umas poucas palavras da leitura por coluna, que entram na conta das
5 (16/11/2026: no Decreto 35.503/2010, o aviso da Casa Civil entra nos considerandos e, na leitura por coluna, no lugar
dele fica só o número da página). Pedaços separados por até 2 palavras que coincidem por acaso com o decreto contam como
um bloco só (17/11/2026: no Decreto 35.629/2010, o "5" de "5.811.272,00", na tabela "ANEXO II – EXCESSO DE ARRECADAÇÃO" de
outro ato, coincidia com um "5" do decreto e partia a tabela em dois pedaços, de 20 e 54 palavras). A leitura por coluna sai com o aviso "trecho de outro ato removido (N palavras, lido por coluna): "..."; confira o texto".

Medição em 3.949 decretos de 609 cadernos (2010 a 2026): 11 decretos da DBF mudam, todos com um trecho de outro ato de
verdade: 34.529, 35.066 e 35.503 (avisos da Casa Civil), 35.173, 35.629 (tabela de receitas de outro ato), 36.043 (anexo de outro decreto), 37.981 (incisos de outra
empresa), 41.559 e 47.221 (trechos dos decretos vizinhos 41.561 e 47.224), 47.192 e 48.719/2020 (aviso da Casa Civil
sobre o ponto facultativo). Uma regra pela ordem geométrica do PDF (a página "volta para trás") foi descartada: o salto
acontece em quase metade dos decretos de 2010 e em vários de 2020 a 2025, quase sempre sem estragar o texto.

`python -m ferramentas.medir_criterio` aplica o critério e os níveis e mostra, por ano, quantos decretos foram
recuperados e quantos ficam reprovados. Medição de 11/11/2026 nas amostras da sondagem e nos cadernos de 2026, com os
três níveis:

| Ano | Decretos | Recuperados (nível 2 ou 3) | Reprovados em todos | Da DBF reprovados |
|---|---|---|---|---|
| 2020 a 2026 | 1.202 | 2 (61396 e 61398, Extra de 2026, colunas fora de ordem) | 0 | 0 |
| 2019 | 263 | 14 | 2 (sem abertura 1, expediente 1) | 0 |
| 2014 a 2018 | 408 | 63 | 10 (sem fecho 8, expediente 4, sem abertura 2) | 1 (41105, 2014) |
| 2012 | 104 | 14 | 8 (sem fecho) | 0 |
| 2010 | 145 | 144 | 1 (30257, o "BAIXOU AS SEGUINTES PORTARIAS") | 0 |

Na medição anterior (09/11/2026, só o nível 1) eram 23 decretos da DBF reprovados de 2012 a 2019 e todos os 36 de 2010.
A leitura por coluna sozinha embaralha ementas e muda o texto dos anos bons, por isso só entra como nível de
recuperação; a regressão do separador (nível 1) segue idêntica.

### Modelos e evidência dos tipos

- O modelo de cada tipo é o decreto indicado em `regras/especies.py`: concessão 60929, alteração 60951, prorrogação
  60950, renovação 60945, transferência 60505 e terceirização 60233. Segunda prorrogação/renovação usa o modelo da
  prorrogação/renovação.
- Alteração da norma do programa ("Introduz modificações no Decreto nº 21.959", "Modifica o Decreto nº 44.650",
  "Modifica o Decreto nº 44.766", o regulamento do PROIND, incluído em 11/11/2026; desde 13/11/2026, também qualquer
  ementa que altera, regulamenta ou dispõe sobre um programa sem nomear empresa),
  revogação e PROIND ainda não têm modelo.
- Cada tipo e cada programa tem o campo `evidencia`: `amostra` (ato real da DBF em mãos), `publicado` (ato real publicado
  na Alepe ou na SEFAZ) ou `presumido` (deduzido da legislação, a confirmar). O padrão da ementa de segunda
  prorrogação/renovação é presumido: não há amostra real.

## Catálogo

Reconhece decretos, editais, portarias, despachos (presumidos), erratas e republicações no texto dos cadernos. As RegEx ficam em
`regras/regras_atos.py`, a fonte única das regras de reconhecimento: `especies.py`, `separador.py`, `programas.py` e
`pipeline/errata.py` importam dele. A tabela de exemplos (entrada -> resultado esperado) fica em
`tests/test_regras_atos.py`.

*Decisão de 11/11/2026:* não há mais envio de arquivos à CEPE. O `regras_atos.py` deixou de ser mantido só com a
biblioteca padrão para poder ir sozinho a terceiros.

**Dívida técnica:** o separador (pipeline) e o `identificar` do `regras_atos.py` (catálogo) reconhecem o decreto cada um
do seu jeito. Eram dois porque o `regras_atos.py` precisava rodar sozinho; hoje poderiam ser unificados, mas o separador
acaba de ser validado contra a base e a mudança fica para depois das etapas da leitura em cascata.

### Colunas

- `data_de_publicacao`: do **nome** do caderno (`AAAAMMDD_...`).
- `data_do_ato`: do cabeçalho. O edital da DBF não a traz no cabeçalho; ela vem da linha `Recife, 21 de outubro de
  2026.` do fecho.
- Errata: `numero`, `ano` e `orgao` são os do **ato referido** (a errata não tem número próprio; o órgão só quando a
  errata traz a sigla antes do "nº", como em `Edital DPC nº 014/2020`), e `tipo` é o destino (`decreto`, `edital`,
  `portaria` ou `outro`). A errata que repete o cabeçalho do ato corrigido (`ERRATA` / `EDITAL DBF Nº 016/2020` /
  `Onde se lê: ...`) é uma linha só: o cabeçalho repetido não vira um edital a mais.
- `republicacao`: `sim` (o `(REPUBLICADO ...)` vem logo depois das assinaturas, ou em título acima do edital),
  `provavel` ou `nao`. Rodapé de republicação de outra espécie (instrução normativa, lista de atos do Governador) não se
  liga a nenhum ato e sai como linha `Republicação` a conferir.
- `situacao`: `no_escopo`, `fora_do_escopo` ou `a_confirmar`, seguida do motivo.

### Escopo no catálogo

| Espécie | No escopo quando |
|---|---|
| Decreto | cita programa da DBF no cabeçalho |
| Edital | órgão `DBF` ou `DBM` **e** programa reconhecido no texto (a situação traz o programa, ex.: `no_escopo: órgão DBF; PRODEAUTO`) **ou** o edital tira o efeito de outro edital (`no_escopo: órgão DBF; tira o efeito do Edital DBF 142/2022`); DBF sem nenhum dos dois fica `a_confirmar` |
| Despacho | o mesmo do edital (presumido: não há despacho da DBF nos cadernos) |
| Portaria | órgão `SF` **e** programa da DBF citado no texto; SF que só designa ou dispensa servidor fica `fora_do_escopo` |
| Errata | o ato referido é da DBF (ver abaixo) |

- **Errata segue o ato referido.** Se a errata traz o órgão do ato e ele é de fora do escopo da espécie (edital que não é
  `DBF`/`DBM`, portaria que não é `SF`), ela fica `fora_do_escopo`: o mesmo número pode existir na DBF (o `Edital DBF
  014/2020` e o `Edital DPC 014/2020` saíram no mesmo mês). Senão, entra no escopo se o ato estiver na base (`Decreto 58509.pdf`, `Edital 064-2025.pdf`;
  só com `--com-base`), se estiver no escopo nos cadernos lidos na mesma execução ou se a própria errata citar programa
  da DBF. Sem nenhum desses sinais, fica `a_confirmar`, nunca `fora`, porque o original pode faltar na base. Portaria não
  tem arquivo na base. Se `Decreto 58509 Errata.pdf` já existir, a situação avisa. Errata de ato não identificado também
  fica `a_confirmar`.
- **Órgão sem sigla no cabeçalho:** vale o título em maiúsculas logo acima (até 8 linhas; `SECRETARIA DE
  ADMINISTRAÇÃO`), e ele vale também para os atos seguintes do mesmo bloco, com a marca "lido do título da seção". Sem
  título, o ato fica `a_confirmar`.
- **Nome de arquivo do edital:** `Edital {numero}-{ano}.pdf`, como na base (`Edital 064-2025.pdf`). O da portaria
  continua provisório, porque não há portaria na base.

**Decisões:**

- *03/11/2026:* edital SEFAZ = órgão `DBF` (`DBM` é aceito como outro nome da DBF; em setembro de 2010 a DBM, "Diretoria
  de Benefícios Fiscais e Relações com os Municípios", publicou 10 editais de credenciamento do PEAP); portaria
  SEFAZ = órgão `SF` pela sigla do cabeçalho, e só se citar programa da DBF (a SF 76 é só a designação do Gestor de
  Telemática). A DPC não faz parte da demanda.
- *04/11/2026:* edital da DBF só entra se citar programa (PRODEAUTO, Lei de Incentivo ao Esporte etc.); o título da seção
  vale para os atos seguintes do mesmo bloco; o `EDITAL DE NÃO CONCORRÊNCIA` (publicação particular do PRODEPE) não
  entra; a errata segue o ato referido, com os lotes rodados em ordem cronológica; o CSV continua com `;` e BOM.

**Limitações:**

- O órgão lido do título é uma pista de baixa confiança. Quando o título está longe, o rótulo do órgão pode sair errado,
  mas o escopo não muda, porque um ato que cita programa da DBF nunca sai como fora.
- Cabeçalhos sem número (`EDITAL DE CONVOCAÇÃO`, `PORTARIA SEE/SEGP DE 20 DE OUTUBRO...`) saem com aviso.
- Cabeçalho de edital quebrado em até 3 linhas, comum em 2010 (`EDITAL DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE
  PORTUÁRIA` / `DBM Nº 054/2010`), é lido quando tudo antes do número está em maiúsculas, a primeira linha traz o título
  e o número não é de processo (`PROCESSO SEI Nº ...`). A sigla colada no "Nº" depois do tipo é o órgão (`EDITAL DE
  ADITAMENTO DBM Nº 001/2010`). Sigla é 2 a 5 letras sem acento, fora preposições e tributos (`ICMS`, `IPVA`, `ICD`):
  `FUNASE` não é lida, e a errata de portaria da FUNASE continua `a_confirmar`.
- O pipeline usa a mesma regra (`Especie.cabecalhos_em_linhas` do `EDITAL`), no separador e no identificador.
- Uma citação em maiúsculas que quebra de linha (`... designada, por meio da` + `PORTARIA Nº 2224/2026, de ...`) é
  sinalizada, não descartada.
- O tipo da portaria é o primeiro verbo operativo; os verbos não vistos nos cadernos saem sem tipo.

## Cancelamento de edital e despacho

*Pedido de 21/12/2026:* reconhecer o despacho da DBF que tira o efeito de um edital ("DESPACHO DBF Nº X" / "torna sem
efeito o Edital Nº Y").

**O que os cadernos mostram.** Nos cadernos do Poder Executivo (e da Extra) de 2010 a 2026, cerca de 4.200 baixados do
endereço da captura, não há nenhum cabeçalho `DESPACHO DBF` ou `DESPACHO DBM`. Os despachos publicados são de outros
órgãos: pessoal (`DESPACHO DA DIRETORIA DE RECURSOS HUMANOS`, sem número), PAF-ECF, TATE, consultas (`DESPACHO N°
01/2026. PROCESSO N° ... CONSULENTE: ...`) e crédito de exportação. A DBF tira o efeito de um edital **por outro
edital**:

| Caderno | Cabeçalho | Texto |
|---|---|---|
| 26/11/2011 | `EDITAL DE REVOGAÇÃO DBM Nº 001/2011 - CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA` | "ficam revogados o edital de credenciamento nº 105/2011 [...] e o despacho autorizativo nº 343/2011" |
| 19/07/2012 | `EDITAL DE CANCELAMENTO DBM Nº 001/2012` | "fica cancelado o edital do PROINFRA nº ..." |
| 06/06/2014 | `EDITAL DBF Nº 068/2014` / `CANCELAMENTO DE EDITAL DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA` | |
| 17/10/2014 | `EDITAL DBF Nº 130/2014` / `CANCELAMENTO` | "resolve manter o credenciamento [...] e cancelar o Edital DBF nº 128/2014" |
| 07/08/2015 | `EDITAL DBF Nº 075/2015` / `REVOGAÇÃO DO CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA` | |
| 08/02/2022 | `EDITAL DBF Nº 026/2022` / `CANCELAMENTO` | "resolve CANCELAR o Edital DBF nº 034/2021" |
| 23/08/2022 | `EDITAL DBF 148/2022` / `CANCELAMENTO DE EDITAL` | "torna sem efeito o Edital DBF nº 142/2022 publicado no Diário Oficial [...]" (também 161/2022, 005/2023 e 158/2023) |
| 29/08/2024 | `EDITAL DBF Nº 249/2024` / `CANCELAMENTO DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA` | "resolve CANCELAR o Edital DBF nº 244/2024" |

Até aqui esses editais saíam **sem tipo**: os que não citam programa (148/2022, 026/2022, 001/2012...) ficavam fora do
escopo e nunca chegavam à base; os que citam (068/2014, 130/2014, 249/2024) iam para revisão manual com `DBF sem tipo`.

**Edital (pipeline e catálogo).**

- Tipos novos, pelo título: `CANCELAMENTO` (`CANCELAMENTO`, `CANCELAMENTO DE EDITAL`, `CANCELAMENTO DE CREDENCIAMENTO
  ...`, `EDITAL DE CANCELAMENTO DBM`) e `REVOGACAO` (`REVOGAÇÃO DO CREDENCIAMENTO ...`, `EDITAL DE REVOGAÇÃO DBM`).
- O edital anulado é lido da primeira frase (`regras_atos.ANULACAO_DE_EDITAL`, até 1.200 caracteres depois do
  cabeçalho): "torna sem efeito", "cancela(r)", "revoga(r)", "fica(m) cancelado(s)/revogado(s)" seguido, na mesma frase,
  de "Edital ... nº N/AAAA". O substantivo não conta ("considerando o cancelamento do Edital DBF nº 034/2021", no
  credenciamento que o substitui). Fica em `Achado.ato_referido` (`Edital DBF 142/2022`).
- **Escopo:** o edital de órgão `DBF`/`DBM` que tira o efeito de outro edital entra no escopo mesmo sem citar programa
  (`Especie.entra_sem_programa`, usado por `programas.em_escopo`). Ele é gravado como qualquer edital (`Edital
  148-2022.pdf`). O edital anulado continua na base: o arquivo novo é o do cancelamento.
- O edital da "lista negativa" do PEAP ("Fica revogado, a partir da data de publicação deste edital, o Edital DBF nº
  066") já entrava pelo programa e continua sem tipo (revisão manual): a revogação ali é da lista anterior.

**Despacho (presumido, só no catálogo).** A espécie `DESPACHO` (`regras/especies.py`) segue o formato do edital da DBF:
cabeçalho `DESPACHO DBF Nº 004/2026`, órgãos `DBF`/`DBM`, tipo pelo primeiro verbo operativo (`TORNA_SEM_EFEITO`,
`CANCELAMENTO`, `REVOGACAO`, todos presumidos) e o mesmo escopo do edital. Fica **fora de `ESPECIES_ATIVAS`**: o
separador não o grava em pendentes e a base não o guarda (`arquivada_na_base=False`), até a DBF dizer se ele vai para a
base e com que nome (`Despacho 004-2026.pdf` é só uma proposta). No catálogo:

- só conta o cabeçalho **com número**: os despachos de pessoal sem número são centenas por ano e encheriam a lista de
  atos a conferir;
- os despachos numerados de outros órgãos (`DESPACHO HOMOLOGATÓRIO Nº 38, ...`, `DESPACHO CREDITO EXPORTAÇÃO Nº
  001/2026`) saem como linhas `Despacho` fora do escopo ou a confirmar, como as portarias de outros órgãos;
- `DESPACHO` já encerrava o trecho do ato anterior (`MARCADOR_DE_ATO`), e `DESPACHO / DATA.` (cabeçalho de tabela)
  continua não sendo ato.

## Nova espécie

Para tratar uma espécie nova, defina uma `Especie` em `regras/especies.py` e inclua-a em `ESPECIES_ATIVAS`; as demais
etapas não precisam ser reescritas.

- A `Especie` reúne o que muda de um ato para outro: cabeçalho com o número, padrão do nome do arquivo, tipos, fecho,
  cargo de quem assina, frase que abre o corpo depois da ementa, ponto onde termina o cabeçalho (no decreto, o
  `DECRETA:`), lista de programas do escopo e inícios de parágrafo do PDF normalizado.
- Os campos opcionais podem ficar vazios: sem fecho, o separador não o procura; sem lista de programas, todo ato da
  espécie entra no escopo.
- As RegEx de cabeçalho e tipos ficam em `regras/regras_atos.py`, não em `especies.py`.
- **Ano no nome.** Se `padrao_arquivo` tem `{ano}` (`Edital {numero}-{ano}.pdf`), o ano lido do cabeçalho faz parte da
  identidade do ato: entra no nome do arquivo, na chave do registro de publicações, na comparação com a base e na
  limpeza dos cadernos. O ato cujo cabeçalho não traz o ano vai para revisão manual (`SEM_ANO` no lote; `REVISÃO
  MANUAL` no `--separar`). Na espécie sem `{ano}` (o decreto), o ano não entra em nada: o registro continua com
  `"ano": null` e nada muda para os decretos já gravados.
- **Órgão e escopo.** `orgao_do_cabecalho` lê o órgão do cabeçalho (edital: `DBF`; portaria: `SF`). Com
  `orgaos_do_escopo`, só entra no escopo o ato do órgão certo **e** que cite um programa da espécie, o mesmo critério
  do catálogo. Sem órgão no cabeçalho (`EDITAL Nº 43/2026`), o ato fica fora e o `--separar` avisa para conferir: o
  título da seção, que o catálogo usa, não vale como prova para gravar na base.
- **Cabeçalho em linhas.** `cabecalhos_em_linhas` acrescenta os cabeçalhos quebrados que `cabecalho` não pega (o edital
  de 2010: `EDITAL DE CREDENCIAMENTO ...` / `DBM Nº 054/2010`).
- **Arquivo na base.** `arquivada_na_base=False` diz que a base não guarda a espécie (a portaria): a errata dela não
  procura o original na base.
- `ESPECIES_ATIVAS` é lida na hora de cada chamada (separador, identificador, cascata), não no import: ativar uma
  espécie é mudar só essa tupla.
- `ESPECIES_ATIVAS = (DECRETO, EDITAL)` desde 30/11/2026. `PORTARIA` está definida (cabeçalho, órgão, tipo,
  `orgaos_do_escopo`, programas), mas não entra (decisão da DBF de 27/11/2026). `DESPACHO` (21/12/2026) também está
  definido e não entra: é presumido (ver "Cancelamento de edital e despacho").
- **Escopo sem programa.** `entra_sem_programa` recebe o texto do ato e diz se ele entra no escopo mesmo sem citar
  programa (edital e despacho que tiram o efeito de outro edital: `regras_atos.anula_edital`).
- **Edital (fase 3, 27/11/2026).** Decisões da DBF: o edital entra no pipeline; a portaria não entra. O que já está
  pronto, medido nos 48 editais da DBF/DBM dos cadernos de 2010, 2019, 2020, 2025 e 2026 (todos terminam no cargo,
  passam no critério e têm tipo, menos o 016/2020, que é uma errata com o cabeçalho do edital):
  - fecho `Recife, <data>.` e assinante (nome em caixa mista logo acima de `Diretor`/`DIRETOR`/`Diretor em
    exercício`); o cargo encerra o edital (`assinaturas_depois_do_cargo=False`), porque o que vem depois é o título da
    seção seguinte;
  - tipo pelo título do cabeçalho (`titulo_do_cabecalho`: `EDITAL DE CREDENCIAMENTO ...` / `DBM Nº 01/2010`) e os
    tipos `RENOVACAO` e `PRORROGACAO` (o Diário às vezes traz `RENOVAÇÂO`);
  - nome com o número em 3 dígitos, como na base: `DBM Nº 01/2010` -> `Edital 001-2010.pdf`. Arquivo da base com
    sufixo (`Edital 001-2010 Peap.pdf`) conta como da família do número;
  - comparação com a base sem a moldura (`comparacao.sem_moldura_da_base`): o PDF do SDOE (editais de 2025 em diante)
    traz o cabeçalho do Diário e a página `PROTOCOLO DE ASSINATURAS`; o Word de 2010 abre com `SECRETARIA DA FAZENDA`.
    Com os exemplos da base, os editais 035/2026 (SDOE), 001/2010 (Word) e 080/2019 (imagem, pelo OCR) dão idênticos.
- **Layout do edital normalizado (30/11/2026: manter o formato da base).** A base guarda, desde 2025, o PDF que o
  SDOE emite para o ato. O normalizador reproduz só a parte textual dele (`Especie.layout = "edital"`, medido no
  Edital 035/2026): Carta, Liberation Sans 9,5 com 11,8 pt entre linhas, margens laterais de 20 pt, sem linha em
  branco entre parágrafos; título em negrito e centralizado, linha a linha; corpo justificado, sem recuo; data, nome
  (em negrito) e cargo centralizados. **Não** reproduz o brasão, o cabeçalho da edição, o selo "CERTIFICADO
  DIGITALMENTE" nem a página de protocolo com o código de verificação: o PDF gerado não é o do SDOE e não pode
  parecer certificado.
  - Parágrafo: a linha continua o parágrafo quando a anterior está cheia (80% da maior linha do ato). Para isso,
    no edital, o PDF intermediário de `pendentes` mantém cada linha do Diário numa linha só (a fonte encolhe se não
    couber). No decreto o intermediário não muda: manter as linhas mudaria o PDF normalizado de 16 dos 60 decretos
    da DBF medidos.
  - Tabela (decisão de 30/11/2026): fica como vem do Diário, uma célula por linha.
  - Medido nos 47 editais da DBF/DBM no escopo dos cadernos de 2010, 2019, 2020, 2025 e 2026: todos exportados,
    identificados e normalizados; os de 2026 e de 2010 dão idênticos ao arquivo da base.
- **Ativado em 30/11/2026.** Nos 5 cadernos de referência, o `--separar --gravar` separa 30 editais e grava em pendentes
  os 14 da DBF (os mesmos que o catálogo dá no escopo); o lote os grava como `Edital 017-2026.pdf`, `Edital
  063-2026.pdf`... com o ano no registro de publicações. Os decretos não mudam (separação, critério e PDF normalizado).
  As ferramentas `regressao_separador` e `medir_criterio` medem uma espécie por vez (`--especie`, padrão Decreto).
- `tests/test_especie_generica.py` usa espécies fictícias (uma delas com ano no nome e escopo por órgão) para garantir
  que nenhuma etapa dependa de regra de decreto.

## Amostras de teste

Os PDFs de `tests/amostras/` são decretos já publicados pela CEPE (publicidade confirmada pelo responsável pelo projeto),
por isso podem ficar no repositório. Não adicione ali PDFs que não sejam públicos. Antes de incluir uma amostra nova,
confira as propriedades do PDF: arquivos antigos da CEPE (Word 2010) podem trazer o nome do autor nos metadados.
