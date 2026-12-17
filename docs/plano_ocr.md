# Plano: leitura por OCR (Tesseract) dos cadernos da CEPE e da base da DBF

Situação: **em implementação**. Fases 0, 1, 2 e 5, melhoria do OCR, período ruim e releitura no `main`. Escrito em
16/11/2026; atualizado em 14/12/2026.

As seções a partir de "Objetivo e escopo" são o plano original (16/11/2026). Onde a implementação mudou (a medida que
decide a duplicata, os limites de confiança, as variáveis do `.env`), valem as seções datadas logo abaixo da tabela.

| Fase | Situação |
|---|---|
| 0 — ambiente e levantamento | pronta e rodada na máquina da DBF (17/11/2026); resultado abaixo |
| 1 — `leitura/ocr.py`, configuração e cache | pronta |
| 2 — calibração | pronta e rodada (19 e 23/11/2026): confiança 90/95; duplicata só com 0 diferenças não explicadas |
| 5 — base em imagem | implementada (23/11/2026) e testada na máquina da DBF (03/12/2026) |
| Melhoria do OCR (24 a 27/11/2026) | `tessdata_best` recomendado; `OCR_PRE_PROCESSAMENTO` (não ajudou nas digitalizações reais; saiu em 14/12/2026); regra do período ruim (`OCR_PERIODO_RUIM`, 2018-2020) |
| Releitura dos números (11/12/2026) | implementada, desligada (`OCR_RELEITURA=nao`); medições em 2020 (14 e 16/12/2026): a unanimidade quase nunca se forma, o RapidOCR acerta 43 de 46; desde 16/12/2026 só o RapidOCR relê; efeito medido em 17/12/2026: nenhum par do controle vira duplicata, liberada para ligar |
| 3 — OCR das páginas dos cadernos | a fazer; o levantamento não achou decreto nas páginas ilegíveis |
| 4 — pendentes e registro dos atos lidos por OCR | a fazer (depende da fase 3) |
| 6 — piloto e documentação | a fazer |
| Editais e erratas (ativos desde os PRs 37 e 39) | a base em imagem do edital já passa pelo OCR; a errata com a base em imagem vai para revisão manual (sem OCR) |

*Decisão de 16/11/2026:* as fases são feitas e testadas nesta branch, um commit por fase; o merge na `main` só acontece
depois de todas testadas (não há merge só do plano).

## Levantamento (fase 0), 17/11/2026

Cadernos baixados na máquina da DBF (`dados/historico` e `dados/cadernos`; os já apagados pela limpeza não entram):

| ano | cadernos | páginas | cadernos com página sem texto | digitalizadas | texto ilegível |
|---|---|---|---|---|---|
| 2010 | 346 | 6.746 | 1 | 0 | 1 |
| 2020 | 491 | 7.598 | 10 | 0 | 30 |
| 2021 | 35 | 372 | 0 | 0 | 0 |
| 2026 | 53 | 786 | 0 | 0 | 0 |

Base da DBF: 9.163 PDFs, dos quais 6.331 com texto, 2.152 digitalizados e 680 com texto ilegível (31% sem texto).

Conclusões:

- Nos cadernos, **nenhuma página é digitalizada**: o OCR atua nas páginas com **texto ilegível** (fonte sem conversão
  para Unicode). A página é desenhada normalmente, então a renderização + OCR funciona do mesmo jeito.
- **Lacuna atual:** o separador só avisa das páginas digitalizadas. Os atos das páginas ilegíveis somem sem aviso, e
  a limpeza (que confere só as digitalizadas) pode apagar esses cadernos. Ver a questão em aberto 4.
- Com `--ocr`, as 31 páginas foram lidas com confiança de 86 a 95 (800 a 3.100 palavras cada): são balanços e
  publicações de empresas (CHESF, COMPESA, JCPM), sem cabeçalho de decreto e longe dos decretos do caderno. **Nos
  cadernos baixados, o OCR dos cadernos (fase 3) não recupera nenhum decreto.**
- O volume que importa está na base. Por faixa de número, os PDFs sem texto ficam onde os cadernos processados
  caem: de 29.000 a 45.999 (≈2010 a 2018), 30 a 70 com texto ilegível por milhar; de 45.000 a 49.999 (≈2018 a 2020),
  23 a 145 em imagem por milhar. Abaixo de 29.000 (antes de 2010) quase tudo é imagem, mas esses números não
  aparecem nos cadernos. É aqui que hoje o decreto do caderno vira "já existe; não comparado" (fase 5).
- *Decisão de 17/11/2026 (questão 4):* a página com texto ilegível passou a contar como página sem texto no separador
  (aviso no `--separar` e no catálogo; a limpeza guarda o caderno).

## Calibração (fase 2), primeira rodada, 17/11/2026

Rodada curta (`medir_ocr`, 10 páginas por ano e 20 pares da base, cadernos de 2010 e 2020, 300 dpi):

- **Páginas de texto:** acerto de palavras 96,7% (2010) e 98,4% (2020); de números, 93,8% e 97,7%. Palavras com
  confiança 95 ou mais erram 0,5%; de 90 a 95, 2,2%; de 85 a 90, 9,5%; abaixo de 85, de 21% a 60%. Sugestões:
  `OCR_CONFIANCA_CRITICA = 90` e `OCR_CONFIANCA_MEDIA = 95`, as mesmas da amostra de 2026.
- **Base:** 18 dos 20 pares de mesmo número com similaridade de 95% ou mais; o controle de números diferentes chegou
  a 89,8%. Os 2 pares abaixo (Decretos 34732 e 34746, de 2010) não eram outro texto: **o PDF da base de 2010 é um
  recorte da página do Diário**, com o cabeçalho da página ("Diário Oficial do Estado de Pernambuco - Poder
  Executivo, Recife, 19 de março de 2010") e o fim do decreto vizinho. A similaridade pune esse texto a mais. Por
  isso a ferramenta passou a medir também a **cobertura** (quanto do decreto do caderno está na base, ignorando o que
  sobra nela). Falta a rodada completa para escolher a medida e o limiar da fase 5.

## Calibração completa, 19/11/2026

`medir_ocr` com 20 páginas por ano e todos os decretos da DBF dos cadernos de 2010 e 2020 com a base em imagem ou
ilegível (117 pares; Tesseract 5.5.3, `por` de `tesseract-ocr/tessdata`):

- **Confiança (fechado):** palavras com confiança 95 ou mais erram 0,5%; de 90 a 95, 2,9%; de 85 a 90, 10,3%; abaixo,
  de 22% a 62%. Acerto de palavras 98,8% (2010) e 98,3% (2020); de números, 96,9% e 96,2%.
  **`OCR_CONFIANCA_CRITICA = 90` e `OCR_CONFIANCA_MEDIA = 95`**, agora os padrões em `config.py`. A
  `OCR_CONFIANCA_MEDIA` e a `OCR_GRAVAR_NA_BASE` saíram em 15/12/2026: só as fases 3, 4 e 6 (a fazer) as usariam;
  voltam com elas.
- **Similaridade e cobertura não servem para decidir duplicata:** o mesmo decreto ficou de 61% a 99% (as
  digitalizações de 2020 têm confiança de 83 a 91 e muito ruído: "estímulo" -> "estimulo", "PRODEPE" -> "PRODEFE",
  "IV" -> "[ V", "65ª" -> "65º", "48.565" -> "48,565", "o" -> "6") e decretos diferentes do mesmo modelo de texto
  chegaram a 93,7% de similaridade e 95,4% de cobertura (os decretos vizinhos de um caderno diferem só em número,
  data, empresa e CNPJ). Com o limiar acima do controle, quase nenhum par de mesmo número seria duplicata.
- **Nova medida: diferenças que o OCR não explica** (`pipeline/comparacao_ocr.py`, que a fase 5 vai usar). Compara
  palavra a palavra; letras trocadas (com as confusões típicas do OCR) e números lidos com confiança abaixo de 90 são
  ruído; número diferente lido com confiança, outra palavra, ou texto do caderno faltando na base são diferenças de
  verdade; o que sobra na base é ignorado. Regra proposta: **duplicata só com 0 diferenças não explicadas**; com
  qualquer uma, conferir. Nas amostras de 2026, o mesmo decreto deu 0 e o controle 11 ou mais. Falta rodar nos 117
  pares.

## Diferenças não explicadas, 23/11/2026

Nos 117 pares: o controle (números diferentes) teve **6 ou mais** diferenças não explicadas em todos os 117 (o mais
parecido, 49680 x base do 49681, difere no número, na empresa e no produto); o mesmo número, 56 com 0, 20 com 1, 5
com 2, 15 de 3 a 5 e 21 com 6 ou mais. O que sobrava no mesmo número:

- uma letra trocada em palavra curta ("NBM" -> "NEM", o mais comum; "a" -> "2", "V" -> "W", "do" -> "de"): passou a
  ser ruído do OCR (distância de edição 1, só com letras do lado do caderno);
- número lido com confiança e diferente ("193" -> "199", "21.959" -> "21.859", "28.800" -> "28.600"): continua
  diferença de verdade, porque é o que muda numa republicação;
- lixo no texto do caderno ("2.00.3.00.4", "Governo do Estado 2.00.3.00") e texto do caderno faltando na base ("Art.
  1º" em alterações de 2010, assinaturas no 48743): continuam conferir.

*Decisão de 23/11/2026:* duplicata só com **0** diferenças não explicadas (sem tolerância de 1 ou 2: uma republicação
costuma mudar um único número). Com a regra de uma letra, na segunda rodada: 67 de 117 pares de mesmo número sem
diferença; o controle, 5 ou mais em todos os 117.

**Fase 5, como ficou:** `comparacao.comparar_com_base(texto, pdf, cfg)` lê por OCR o PDF da base em imagem ou com
texto ilegível (até 10 páginas) e aplica `comparacao_ocr.comparar_com_ocr`. Idêntico só com 0 diferenças não
explicadas e confiança média do OCR de 80 ou mais (abaixo disso, o 34732/2010 com 71, o OCR não decide). OCR com
menos de 20 palavras conta como não lido (`base é imagem`, como antes). O registro anota `duplicata (base lida por
OCR)`. Lote, `--separar --gravar`/`--comparar` e `--conferir` usam a mesma comparação; o leitor de OCR é criado uma vez
por execução, e uma configuração inválida do OCR dá erro no início.

## Melhoria do OCR para as digitalizações de 2018 a 2020, 24/11/2026

No lote de jan./fev. de 2020 com o OCR, só 1 de 26 decretos com a base em imagem virou duplicata; 25 foram para
conferir. As digitalizações de 2020 (confiança de 82 a 92) trocam algarismos com confiança alta ("2019" -> "2018",
"11.675" -> "11.575", "28.800" -> "28.600"). A 400 dpi não melhorou (5 de 49 pares de 2020 sem diferença). Enquanto
isso, o lote roda com `OCR_ATIVO=nao`.

Tratamento da imagem antes do OCR (`OCR_PRE_PROCESSAMENTO`, em `leitura/ocr.py`): `binarizar` (contraste esticado e
limiar de Otsu) e `limpar` (filtro de mediana 3x3, depois o mesmo). Teste com 6 decretos de amostra degradados para
imitar uma digitalização ruim (150 dpi, desfoque, fundo acinzentado, pontinhos): diferenças não explicadas, somadas,
83 sem tratamento, 63 com `binarizar` e **12 com `limpar`**; confiança média de 69-81 para 83-94. Outra alavanca, sem
código: o modelo `por.traineddata` do repositório `tesseract-ocr/tessdata_best` (mais preciso e mais lento), apontado
por `OCR_TESSDATA`.

Medição nas digitalizações reais de 2020 (`medir_ocr`, 49 pares do mesmo número e 49 de controle),
25-26/11/2026:

| Combinação | Sem diferença | Até 1 diferença | Controle: mínimo de diferenças |
|---|---|---|---|
| 300 dpi, sem tratamento (referência) | 1 | 3 | 3 |
| 400 dpi | 5 | 16 | 7 |
| 300 dpi, `binarizar` | 0 | 0 | 4 |
| **300 dpi, `tessdata_best`** | **8** | **23** | 5 |
| 400 dpi, `tessdata_best` | 5 | 18 | 7 |
| 300 dpi, `limpar` | não medido (a rodada usou o código antigo) | | |

- O tratamento da imagem ajuda nas degradações artificiais, mas não nas digitalizações reais, que já são quase preto e
  branco: `binarizar` piora; `limpar` binariza no fim e não deve ser melhor. A opção `OCR_PRE_PROCESSAMENTO` e o
  `limpar` saíram em 14/12/2026; o `binarizar` ficou só para os recortes da releitura (`leitura/releitura.py`).
- O melhor é o `tessdata_best` a 300 dpi; somar os 400 dpi não ajuda.
- Mesmo assim, só 8 de 49 (16%) viram duplicata; os outros iriam para conferir. O controle continua seguro: nenhum par
  de números diferentes ficou com menos de 3 diferenças, e o mais parecido mostra o número lido com confiança
  ("49.681" x "49.684").
- Em 2010 (texto mais limpo), 67 de 117 pares ficam sem diferença com o modelo padrão.

Conclusão: as digitalizações de 2018 a 2020 não dão para o OCR decidir sozinho. Decisão de 26/11/2026 (pergunta 6,
saída c): nesses anos vale a regra do período ruim (`comparacao_ocr.decidir_em_periodo_ruim`): sem diferença,
duplicata; número diferente lido com confiança, conferir; só ruído, "não comparado", como hoje.

Medição da regra na mesma amostra de 2020 (`tessdata_best`, 300 dpi), 27/11/2026:

| Pares | Duplicata | Conferir | Não comparado |
|---|---|---|---|
| mesmo número (49) | 8 | 25 | 16 |
| números diferentes (49, controle) | 0 | 48 | 1 |

- Comparada com o OCR sem a regra (8 duplicatas e 41 para conferir), a regra deixa 16 decretos sem comparar, como
  hoje sem OCR, e manda 25 para conferir.
- O controle mostra o que ela pega: 48 de 49 decretos diferentes vão para conferir; só 1 passaria sem comparação,
  como passaria hoje.
- Ligada em 27/11/2026: `OCR_PERIODO_RUIM` (padrão 2018-2020, pelo ano da publicação), em
  `comparacao.comparar_por_ocr`. Vale no lote e no `--separar --gravar`/`--comparar`; o `--conferir` mostra sempre as
  diferenças. A confiança média abaixo de 80 nunca dá duplicata (fica "não comparado", salvo número lido com confiança).
- 2018 e 2019 não foram medidos; entram pelo levantamento (digitalizações do mesmo período).
- Teste na máquina da DBF (03/12/2026, `--separar --comparar`, `tessdata_best`): 2010-12, 13 decretos com a base em
  imagem, 8 duplicatas pelo OCR e 5 para conferir; 2020-01, 28 decretos, 2 duplicatas, 20 para conferir e 6 não
  comparados (só ruído). O resumo da comparação mostra o "não comparado" do período ruim numa linha própria.

## Releitura dos números, 11/12/2026

Com o período ruim, 2018 a 2020 ainda mandam uns 20 decretos por mês para conferir: o Tesseract lê a página e troca
algarismos com confiança alta. Das alternativas estudadas (outros motores, treinar o Tesseract, recuperar o texto
ilegível, APIs na nuvem), a DBF escolheu começar pelas duas que não mudam o resto do pipeline:

1. **Releitura dirigida** (`leitura/releitura.py`): quando o número do caderno e o da base divergem com confiança
   alta, o recorte do número (a caixa que o OCR deu, com margem) é redesenhado do PDF e lido de novo pelo Tesseract em
   variantes (`VARIANTES_DO_TESSERACT`), numa linha só. Escolhidas com 48 números de decretos de amostra
   digitalizados (acertos do recorte): 400 dpi 47/48 (com e sem a lista de algarismos), 300 dpi binarizado 47/48,
   300 dpi sem tratamento 44/48, 600 dpi 44/48 (ampliar além da resolução da imagem piora). O RapidOCR acertou os 48.
2. **RapidOCR como segundo motor** (`leitura/rapido.py`; pacote `rapidocr` com o `onnxruntime`, licença Apache-2.0):
   os modelos PP-OCR do PaddleOCR. O multilíngue (com português) vem dentro do pacote: nada é baixado. Entra como mais
   um voto na releitura e, na medição, lendo a página inteira (`medir_ocr --motor rapidocr`).

Decisões de 11/12/2026:

- **Unanimidade:** a diferença só é explicada se TODAS as releituras (as do Tesseract e a do RapidOCR) derem o número
  do caderno, comparando só os algarismos. Releituras que discordam não mudam nada: o número continua lido com
  confiança (no período ruim, vai para conferir). No teste de 11/12/2026, o Tesseract a 600 dpi leu "60.980" num
  "60.930" limpo; se a discordância rebaixasse o número, um decreto diferente passaria como "não comparado".
- **Dependência obrigatória:** `rapidocr` e `onnxruntime` no `requirements.txt`. O `--verificar-ocr` lê a página de
  teste com ele.
- **Desligada até medir:** `OCR_RELEITURA=nao`. Medir nos 49 pares de 2020 (`medir_ocr --releitura`,
  sem baixar nada) e só ligar se o controle continuar sem nenhum par de números diferentes como duplicata.
- **Motor inteiro só na medição:** `medir_ocr --motor rapidocr` compara o RapidOCR com o Tesseract nos mesmos pares; a
  confiança dele está em outra escala (os limites 90/95 e 80 valem para o Tesseract). Trocar o motor do lote seria
  outra decisão.
- **Telemetria:** o `onnxruntime` traz um envio de eventos de uso para a Microsoft (`mobile.events.data.microsoft.com`).
  Nos testes de 11/12/2026 houve tentativas de conexão (bloqueadas pelo proxy) e os eventos ficaram numa fila local
  (`~/.cache/Microsoft/DeveloperTools/.onnxruntime/onnxruntime.db`, no Linux) para envio posterior. Os eventos trazem dados
  da máquina e do processo (sistema operacional, versão), não texto nem imagem. Só `disable_telemetry_events()` não
  bastou: o projeto define `ORT_DISABLE_TELEMETRY=1` antes do primeiro import do onnxruntime
  (`leitura/rapido.py:desligar_telemetria`). Teste de controle: sem a variável, a fila foi criada numa única leitura;
  com ela, nada foi gravado nem enviado. No Windows o onnxruntime usa o rastreamento do próprio Windows (ETW), que também
  é desligado pela chamada; se a regra de rede for estrita, vale bloquear o endereço no firewall do DBF também.

**Primeira medição na máquina da DBF, 14/12/2026** (`medir_ocr dados\historico\2020 --releitura`, 58 pares;
anotado na época como feita com o modelo padrão, `dados\tessdata`; a de 16/12/2026, com o `tessdata_best` conferido pelo
SHA-256, deu exatamente os mesmos números, então esta provavelmente já usava o `tessdata_best`):

| | relidos | conferem com o caderno | confirmam a base | divergentes |
|---|---|---|---|---|
| mesmo número | 46 | 3 | 0 | 43 |
| controle (números diferentes) | 279 | 2 | 123 | 154 |

- Nenhum par do controle virou duplicata; regra do período ruim: mesmo número 14/25/19 (duplicata/conferir/não comparado),
  controle 0/55/3.
- A unanimidade dos 4 leitores quase nunca se forma no mesmo número: a releitura, como está, pouco ajuda. Os erros
  típicos são 9/8, 3/8, 2019/2018, 198º/193º.
- A medição passou a mostrar o que cada releitura leu (na lista de diferenças) e quantas vezes cada leitor dá o número do
  caderno e o da base (`cada releitura, ...`), para escolher outra regra (por exemplo, a maioria ou um leitor só) com
  base nos dados. No controle, "conferem com o caderno" pode ser legítimo (o mesmo "1999" da Lei 11.675 nos dois decretos).
- Ao lado: o cabeçalho das páginas da base ("Diário Oficial do Estado de Pernambuco Poder Executivo Recife ...") entra no
  meio do texto e vira diferença (Decretos 49358, 49361, 49359, 49798, 48556).

**Segunda medição, 16/12/2026** (mesmos 58 pares de 2020; `tessdata_best`, SHA-256 `711de9db…adb04`, o do repositório
`tesseract-ocr/tessdata_best`). Os totais repetem os de 14/12; o novo é o que cada leitor deu (o número do caderno / o
que o OCR da página leu na base):

| Leitor | mesmo número (46 relidos) | controle (279 relidos) |
|---|---|---|
| Tesseract 400 | 12 / 13 | 5 / 195 |
| Tesseract 300 binarizado | 4 / 5 | 5 / 152 |
| Tesseract 400 sem lista | 12 / 14 | 6 / 196 |
| **RapidOCR** | **43 / 6** | **19 / 255** |
| maioria dos 4 | 11 | 6 |

- O RapidOCR acerta quase sempre (43 de 46) e, no controle, confirma o número da base em 255 de 279: não "corrige" um
  número que é de fato outro. As 19 vezes em que dá o caderno no controle podem ser legítimas (o mesmo "1999" lido "1909").
- As variantes do Tesseract repetem o erro da base quase tanto quanto acertam; são elas que impedem a unanimidade.

*Decisão de 16/12/2026:* a releitura passa a ser só pelo RapidOCR: se ele dá o número do caderno, a diferença é explicada;
se dá o número da base ou um terceiro, nada muda. As variantes do Tesseract saem da releitura. O `medir_ocr --releitura`
mostra o efeito (`EFEITO DA RELEITURA`: duplicatas e regra do período ruim, sem e com a releitura, no mesmo número e no
controle). `OCR_RELEITURA` continua `nao` até essa medição ser rodada na máquina da DBF; só liga se nenhum par do
controle virar duplicata. Pela lista de diferenças de 16/12, a releitura resolveria uns 6 pares de mesmo número (de 14
para uns 20 duplicatas de 58); o resto do que vai para conferir não é número (cabeçalho da página da base no meio do
texto, algarismo romano lido como letras, assinaturas que faltam na base).

**Terceira medição, 17/12/2026** (os mesmos 58 pares de 2020, `medir_ocr --releitura`, só o RapidOCR):

| | sem a releitura | com a releitura |
|---|---|---|
| mesmo número: duplicata (0 diferenças não explicadas) | 14 | **20** |
| mesmo número, período ruim (duplicata / conferir / não comparado) | 14 / 26 / 18 | 20 / **3** / 35 |
| controle: duplicata | 0 | **0** |
| controle, período ruim (duplicata / conferir / não comparado) | 0 / 55 / 3 | 0 / 54 / 4 |

- A releitura é segura pelo critério combinado: nenhum par de números diferentes virou duplicata. Releitura no mesmo número:
  43 conferem com o caderno, 1 confirma a base, 2 divergentes; no controle, 19 / 252 / 8.
- No período ruim, o mesmo número quase deixa de ir para conferir (de 26 para 3): os que sobram só com ruído viram "não
  comparado", como sem OCR. O custo: 1 par do controle a mais (de 3 para 4) passaria como "não comparado".
- *Liberada para ligar* (`OCR_RELEITURA=sim` no `.env`); a regra só com o RapidOCR está no `main` desde o PR 63.
- O que ainda vai para conferir no mesmo número não é número relido: cabeçalho da página da base no meio do texto
  (48514, 49358, 49359, 49361, 49798), algarismo romano lido como letras (III -> "IM"/"MM", IV -> "NM"/"y", V -> "wW"),
  assinaturas e trechos que faltam na base, "vir"/"ur" e "art"/"ad". Com até 1 diferença, seriam 42 de 58.

## Objetivo e escopo

Hoje o projeto só **detecta** texto que falta e não o lê:

| Onde | O que acontece hoje | Com este plano |
|---|---|---|
| Páginas digitalizadas dentro do caderno | o separador avisa "páginas digitalizadas [...]: atos nelas não foram vistos" e o caderno nunca é apagado | as páginas são lidas por OCR e os atos delas passam por uma **cascata de OCR** própria; o aprovado segue o pipeline normal |
| PDF da base da DBF em imagem ou ilegível | `BASE_IMAGEM`: conta como já existente, sem comparar | o PDF da base é lido por OCR **só em memória** e comparado com o texto do caderno; similaridade alta = duplicata, abaixo vai para `conferir duplicata` |
| PDFs avulsos em `dados/leitura tesseract` | ficam parados para revisão manual | **fora do escopo** (decisão de 16/11/2026); continua como está |

Fora do escopo: OCR na nuvem (nenhum texto sai da máquina), análise semântica, mudar o layout do PDF normalizado.

## Decisões já tomadas (16/11/2026)

1. Escopo: páginas digitalizadas dos cadernos e PDFs em imagem da base da DBF.
2. Biblioteca: **pytesseract + PyMuPDF**. O PyMuPDF (já usado) renderiza a página; o pytesseract chama o Tesseract
   e devolve texto e confiança por palavra (`image_to_data`).
3. Ambiente: Windows, com o Tesseract provavelmente já instalado (a fase 0 confere).
4. Destino do ato lido por OCR: **segue o pipeline normal** (normalizado e gravado na base), desde que passe em todas as
   travas abaixo. Quem falha em qualquer trava vai para revisão manual.
5. Travas: cascata própria do OCR; confiança mínima; número conferido em duas leituras; marca "lido por OCR" no registro
   e no log; **lote piloto** em simulação antes de liberar a gravação automática.
6. Base em imagem: similaridade alta conta como duplicata; abaixo, `conferir duplicata`. O OCR **nunca** renomeia nem
   altera arquivo da base.
7. Amostras: ainda não se sabe em que anos há páginas digitalizadas; a fase 0 faz esse levantamento.

## Arquitetura

```
leitura/ocr.py           NOVO  renderiza a página (PyMuPDF), chama o Tesseract, devolve texto + confiança;
                               cache em disco; nenhuma regra de domínio
leitura/cascata_ocr.py   NOVO  níveis O1..O3 e as travas do OCR (usa criterio.py)
leitura/separador.py     muda  _montar_texto recebe um "leitor de página digitalizada" opcional
leitura/cascata.py       muda  ato com página de OCR passa pela cascata de OCR, não pelos níveis 2 e 3
pipeline/comparacao.py   muda  comparar_com_base faz OCR do PDF da base em imagem (opcional)
pipeline/republicacao.py muda  identico_ao_da_base passa a distinguir "igual por OCR"
pipeline/publicacao.py   muda  metadados do PDF de pendentes levam a origem da leitura (ocr, confiança, versão)
pipeline/registro.py     muda  campo "leitura" na entrada; VERSAO 2, lendo também a 1
pipeline/limpeza.py      muda  caderno com páginas digitalizadas pode ser apagado se todas foram lidas e resolvidas
config.py                muda  variáveis OCR_*, pasta do cache na checagem de pastas sobrepostas
cli.py                   muda  --verificar-ocr
ferramentas/levantar_digitalizadas.py  NOVO  fase 0 (removida em 14/12/2026, depois de rodada)
ferramentas/medir_ocr.py               NOVO  calibração dos limiares (hoje: só a medição dos pares com a base)
```

O OCR é **opcional em tempo de execução**: sem Tesseract (ou com `OCR_ATIVO=nao`), o pipeline se comporta exatamente
como hoje. Isso mantém o CI e quem não tem o Tesseract funcionando, e permite desligar o OCR se algo der errado.

### `leitura/ocr.py`

- `ler_pagina(pagina, ajustes) -> PaginaOcr(texto, palavras[(texto, confiança, caixa)], confianca_media, versao)`.
- Renderização: `pagina.get_pixmap(dpi=OCR_DPI, colorspace=GRAY)`; imagem entregue ao pytesseract sem passar por
  arquivo do projeto.
- Tesseract: idioma `por`, `--oem 1` (LSTM), `--psm` conforme o nível da cascata (padrão 3: o 1 exigiria também o
  `osd.traineddata`). *Decisão de 17/11/2026:* `OCR_TESSDATA` permite usar uma pasta de idiomas fora da instalação,
  porque gravar em Program Files exige administrador. Versão do Tesseract e do `por.traineddata`
  lidas uma vez (`get_tesseract_version`) e guardadas em cada resultado.
- **Cache** em `dados/cache ocr/`: um JSON por (SHA-256 do PDF, página, nível, DPI, versão do Tesseract). O OCR de um
  caderno de 2010 leva segundos por página e a cascata relê o caderno; sem cache, o lote histórico ficaria lento. Gravação
  atômica (`.tmp` + `os.replace`, como o registro). Cache ilegível é apagado e refeito (é derivado, não é fonte de verdade).
- Erros do Tesseract (`TesseractNotFoundError`, `TesseractError`, timeout) viram `ErroOcr` com mensagem clara; a página
  fica como "digitalizada, não lida", igual a hoje.

### Integração com o separador (cadernos)

`_montar_texto` hoje pula a página digitalizada. Com o OCR, o texto dela entra **no lugar da página**, preservando
`inicios` (o início de cada página no texto). Assim um decreto que começa numa página de texto e termina numa página
digitalizada é separado inteiro, e a página do ato continua certa.

`AtoSeparado` ganha `paginas_ocr: tuple[int, ...]` e `confianca_ocr: float | None`. O separador continua sem regra do
OCR: só recebe o texto pronto.

### Cascata de OCR

O ato com qualquer página lida por OCR não passa pelos níveis 2 e 3 de hoje (eles releem o texto do PDF, que naquela
página não existe). Passa por níveis próprios, cada um uma nova leitura OCR da(s) página(s) do ato:

| Nível | Leitura | Para quê |
|---|---|---|
| O1 | 300 dpi, `--psm 3` (segmentação automática; detecta colunas) | caso comum |
| O2 | 400 dpi, pré-processamento: tons de cinza, binarização (Otsu), correção de inclinação | digitalização ruim ou torta |
| O3 | página cortada em colunas (faixas verticais em branco), cada coluna com `--psm 4`, em ordem | colunas misturadas pelo O1 |

Em cada nível o ato precisa passar no **critério de hoje** (`criterio.motivos_de_reprovacao`, aceitando os fechos
anteriores) **e** nas travas do OCR:

1. **Confiança:** média das palavras do ato ≥ `OCR_CONFIANCA_MEDIA` e nenhuma palavra do cabeçalho, da data e dos números
   citados na ementa abaixo de `OCR_CONFIANCA_CRITICA`. Valores iniciais propostos 85 e 70; definitivos na fase 2.
2. **Número confere 2x:** o número e a data do cabeçalho têm de sair iguais em duas leituras independentes (o nível que
   aprovou e o seguinte, ou O2 quando aprovou no O3), e serem plausíveis: data do ato ≤ data do caderno e número dentro
   da faixa dos decretos vizinhos do mesmo caderno (lidos por texto). Ver a questão em aberto 1.
3. **Caracteres suspeitos:** sem confusões típicas no número (`O`/`0`, `l`/`1`, `S`/`5`) e sem caracteres fora do
   alfabeto do Diário.

Aprovado: segue com `nivel_de_leitura = "O1"`/`"O2"`/`"O3"` e um aviso "lido por OCR (nível X, confiança Y); confira o
texto". Reprovado em todos: revisão manual, como hoje, com os motivos.

### Lote, registro e piloto

- `--separar --gravar` grava o ato aprovado em pendentes como hoje; os metadados do PDF (`publicacao.py`) ganham
  `"leitura": {"origem": "ocr", "nivel": ..., "confianca": ..., "tesseract": ...}`.
- O lote lê esses metadados e grava a mesma informação no registro (`Entrada.leitura`) e no `logs/pipeline.log`. Assim dá
  para listar e refazer tudo o que foi lido por OCR.
- **Piloto:** `OCR_GRAVAR_NA_BASE=nao` (padrão). Com `nao`, o ato lido por OCR que seria gravado vai para `dados/erros`
  com o motivo "lido por OCR; gravação automática desligada (piloto)". O `lote_historico` também para no mês que tiver
  ato de OCR. Depois do piloto conferido à mão, a variável vira `sim`.
- Relatório (`--separar`): coluna/indicação "OCR" e a confiança de cada ato.

### Base da DBF em imagem

- `comparar_com_base`: se a leitura do PDF da base der `IMAGEM` e o OCR estiver ativo, faz OCR (nível O1; O2 se a
  confiança for baixa) e compara com `comparar_textos`. O resultado ganha `por_ocr=True`.
- `planejar` (republicação), para arquivo da base sem registro:
  - OCR com similaridade ≥ `OCR_SIMILARIDADE_DUPLICATA` → **duplicata** (situação `duplicata`, `leitura: ocr da base`);
  - OCR abaixo do limiar → **conferir duplicata** (nunca grava nem renomeia por causa do OCR);
  - OCR falhou → regra de hoje (`BASE_IMAGEM`).
- O limiar não pode ser 100%: o OCR erra letras. Começa em 0,95 e é calibrado na fase 2 com os pares
  (texto do caderno, OCR do PDF da base) dos decretos de 2010 (34529, 34530, 34532, 34534).
- O `--conferir` mostra as diferenças também para a base lida por OCR.

### Limpeza dos cadernos

A condição 3 ("não tem página digitalizada") passa a ser: toda página digitalizada foi lida por OCR **e** nenhum ato
dela ficou em revisão manual. O manifesto anota as páginas lidas por OCR e a versão do Tesseract.

## Segurança

- **Base da DBF só leitura:** o OCR da base abre o PDF para leitura, faz tudo em memória e grava o cache **fora** da
  `PASTA_DBF`. `validar_configuracao` passa a incluir `PASTA_CACHE_OCR` na checagem de pastas iguais ou aninhadas.
- **Execução do Tesseract:** o pytesseract chama o binário por `subprocess` com lista de argumentos (sem shell). O
  caminho vem de `TESSERACT_CMD` no `.env`; o programa confere que é um arquivo existente chamado `tesseract`/
  `tesseract.exe`, e nunca monta argumentos com texto vindo do PDF.
- **Limites contra PDF malicioso ou defeituoso:** DPI máximo (600), número máximo de páginas de OCR por caderno, tamanho
  máximo da imagem (`Image.MAX_IMAGE_PIXELS` do Pillow mantido), `timeout` por página no pytesseract.
- **Arquivos temporários:** o pytesseract usa o diretório temporário do sistema; não deixa nada no projeto. Nada de dado
  da base é gravado em temporário compartilhado além do que o próprio Tesseract faz.
- **Dependências:** `pytesseract` e `Pillow` com versão fixada em `requirements.txt` (o Dependabot já cobre). O
  `por.traineddata` vem do repositório oficial `tesseract-ocr/tessdata_best` (ou `tessdata`), e o `--verificar-ocr`
  mostra o SHA-256 dele para conferência.
- **Logs:** registram número, página, nível e confiança; não o texto inteiro do ato.
- **Integridade:** a regra atual continua — o original só é descartado depois de gravado, conferido por SHA-256 e relido.

## Rede

O OCR é **todo local**: não há chamada de rede nova no pipeline. A rede só entra na instalação:

- `pip install` do `pytesseract` e do `Pillow`, pelo mesmo caminho de hoje (proxy em `docs/uso.md`);
- se o idioma português não estiver instalado, baixar o `por.traineddata` uma vez (pelo navegador ou com o proxy da
  rede), conferir o SHA-256 e copiar para a pasta `tessdata`.

Nenhum serviço de OCR externo: os textos da base da DBF não saem da máquina.

## Configuração (`.env.example`)

```
OCR_ATIVO=auto                  # auto: liga se achar o Tesseract; sim: exige; nao: desliga
TESSERACT_CMD=                  # ex.: C:\Program Files\Tesseract-OCR\tesseract.exe (em branco: procura no PATH)
OCR_IDIOMA=por
OCR_TESSDATA=                   # pasta com o por.traineddata, se não der para gravar na do Tesseract (sem admin)
OCR_DPI=300
OCR_CONFIANCA_MEDIA=85          # provisórios; definidos na fase 2
OCR_CONFIANCA_CRITICA=70
OCR_SIMILARIDADE_DUPLICATA=0.95
OCR_GRAVAR_NA_BASE=nao          # piloto: só vira "sim" depois da fase 6
PASTA_CACHE_OCR=dados/cache ocr
```

## Fases

Cada fase é um commit na branch `claude/plano-ocr-tesseract`, com testes e docs atualizados; a branch inteira vai
para a `main` num PR só, depois de testada.

### Fase 0 — ambiente e levantamento

- `python main.py --verificar-ocr`: acha o Tesseract, mostra versão, idiomas disponíveis (exige `por`), SHA-256 do
  `por.traineddata` e faz OCR de uma página de teste embutida. Sai com código ≠ 0 se faltar algo.
- `ferramentas/levantar_digitalizadas.py PASTA [--base]`: conta, por ano, cadernos e páginas digitalizadas (usando
  `_pagina_digitalizada`) e PDFs da base em imagem ou ilegíveis; lista os candidatos a amostra. Removida em
  14/12/2026: o levantamento foi rodado em 17/11/2026 e o resultado está acima; está no histórico do git.
- **Entrega:** a tabela por ano entra em `funcionamento.md` e define se o OCR vale para todos os anos ou só para alguns.

### Fase 1 — `leitura/ocr.py`, configuração e cache

- Módulo, `ErroOcr`, cache, variáveis `OCR_*`, validação de `TESSERACT_CMD` e da pasta do cache.
- Testes unitários com o pytesseract **simulado** (monkeypatch), rodando sem Tesseract: chaves do cache, cache ilegível,
  timeout, Tesseract ausente com `OCR_ATIVO=auto` (desliga) e `sim` (erro).

### Fase 2 — calibração (`ferramentas/medir_ocr.py`)

- Gabarito sem trabalho manual: as páginas de **texto** dos cadernos já têm o texto certo. A ferramenta renderiza essas
  páginas, faz OCR e compara com o texto extraído, por ano, medindo acerto por palavra, acerto nos números e a relação
  entre confiança e erro. Isso define `OCR_CONFIANCA_MEDIA`, `OCR_CONFIANCA_CRITICA` e qual nível resolve o quê.
- Com as amostras da fase 0 (base em imagem), mede a similaridade de pares que são o mesmo decreto e de pares diferentes
  para escolher `OCR_SIMILARIDADE_DUPLICATA` com margem.
- **Como ficou:** rodada em 19 e 23/11/2026 (resultado acima). A similaridade não separou o mesmo decreto de outro do
  mesmo modelo e deu lugar às diferenças não explicadas; `OCR_SIMILARIDADE_DUPLICATA` saiu. Em 14/12/2026 o `medir_ocr`
  perdeu a calibração com páginas de texto (já usada) e as medidas de similaridade e cobertura: ficou só a medição dos
  pares caderno x base, com a releitura.

### Fase 3 — cadernos: separador e cascata de OCR

- `_montar_texto` com o leitor de página digitalizada; `AtoSeparado.paginas_ocr`; `leitura/cascata_ocr.py` com os níveis
  e as travas; avisos e relatório.
- Testes: caderno sintético (página de texto + página em imagem gerada a partir de um decreto real em `tests/amostras`)
  com o OCR simulado; ato atravessando a fronteira texto/imagem; cada trava reprovando sozinha.

### Fase 4 — pendentes, lote e registro

- Metadados de leitura no PDF de pendentes; `Entrada.leitura`; registro `VERSAO = 2` lendo a 1 sem perder nada;
  `OCR_GRAVAR_NA_BASE`; parada do `lote_historico`.
- Testes: registro v1 lido pela versão nova; ato de OCR com a gravação desligada vai para erros com o motivo.

### Fase 5 — base em imagem

- `comparar_com_base` com OCR; `planejar` com "igual por OCR"; `--conferir` mostrando as diferenças.
- Testes: PDF da base em imagem gerado a partir de amostra, acima e abaixo do limiar; garantia de que nada é renomeado
  nem gravado por causa do OCR da base.

### Fase 6 — limpeza, docs e piloto

- Limpeza, `README.md`, `uso.md`, `funcionamento.md`, `roteiro_de_testes.md`.
- **Piloto:** um mês com páginas digitalizadas (escolhido na fase 0), com `--simular` e `OCR_GRAVAR_NA_BASE=nao`;
  conferir cada ato lido por OCR contra a imagem. Só depois mudar para `sim` e anotar a decisão em `funcionamento.md`.

## Testes e CI

- Testes com OCR simulado rodam sempre (sem Tesseract).
- Testes com o Tesseract real ficam marcados `@pytest.mark.ocr` e são pulados quando o binário não existe.
- CI: um passo instala `tesseract-ocr tesseract-ocr-por` (apt) no job do Ubuntu e roda os testes `ocr`. O resultado do
  OCR muda com a versão do Tesseract, então esses testes conferem **campos** (número, data, tipo, fecho) e similaridade
  mínima, não o texto exato.
- Amostras novas (página digitalizada real, PDF da base em imagem) em `tests/amostras_ocr/`, só documentos já
  publicados, como as amostras atuais.

## Riscos

| Risco | Mitigação |
|---|---|
| Número ou data errados gravados na base | travas de confiança, número conferido em duas leituras, plausibilidade, piloto, marca no registro para refazer |
| Lentidão no lote histórico | cache por SHA-256, OCR só das páginas digitalizadas e só da base em imagem |
| Resultado diferente entre Windows e CI | versão do Tesseract no cache e no registro; testes por campos, não por texto exato |
| OCR da base dá "diferente" para o mesmo decreto | vai para `conferir duplicata` (decisão humana), nunca grava sozinho |
| Tesseract ausente ou quebrado | `OCR_ATIVO=auto` volta ao comportamento atual; `--verificar-ocr` |

## Questões em aberto

1. **Segunda fonte do número.** O plano usa duas leituras OCR independentes + plausibilidade pelos vizinhos do caderno.
   Se o Diário tiver um sumário/índice em texto com os números dos decretos, ele seria uma fonte melhor; confirmar na
   fase 0.
2. **Anos cobertos.** Depende do levantamento: se as páginas digitalizadas forem todas de antes de 2010, o OCR também
   depende da cascata antiga (fecho, colunas) e o piloto deve ser num desses anos.
3. **Onde fica o reprovado no piloto:** o plano usa `dados/erros`. Uma pasta própria (`dados/conferir ocr`) deixaria a
   revisão mais fácil, ao custo de mais uma pasta na limpeza e na validação.
4. ~~Páginas ilegíveis no separador~~: feito em 17/11/2026 (ver o levantamento).
5. **Ordem das fases:** com o levantamento, a fase 5 (base em imagem) traz o ganho real e a fase 3 (cadernos) quase
   nenhum nos cadernos baixados. Proposta: fazer a 5 antes da 3.
6. ~~**OCR da base nas digitalizações ruins (2018 a 2020).**~~ Decidido em 26/11/2026: saída (c), ligada em 27/11/2026. Com o melhor ajuste (`tessdata_best`, 300 dpi), só 16% dos
   decretos de 2020 com a base em imagem viram duplicata. Saídas: (a) OCR só nos períodos em que funciona (2010 e
   anteriores), e nos outros a base em imagem continua como "já existe; não comparado"; (b) OCR em tudo, com cerca de
   25 decretos por mês em `--conferir` nesses anos; (c) nesses anos, o OCR só manda para conferir quando acha um
   número diferente lido com confiança, e o resto continua como "já existe; não comparado".
