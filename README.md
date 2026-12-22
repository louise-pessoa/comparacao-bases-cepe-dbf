# Comparação de bases de Atos Normativos da CEPE e da DBF

Sincroniza a base local de atos dos programas de estímulos fiscais da Diretoria de Benefícios Fiscais (DBF) com os atos
publicados pela CEPE no Diário Oficial de Pernambuco:

- baixa os cadernos do Diário e separa os decretos, os editais e as erratas deles;
- descarta o que a DBF já tem e reconhece republicações (o mesmo número publicado de novo, em outra data);
- recria cada decreto e edital inédito em um PDF limpo e linear, mais fácil de ler por IA ("Normalização na Fonte"),
  e a errata como `Decreto N Errata.pdf` / `Edital NNN-AAAA Errata.pdf`, no formato da base;
- cataloga, só para leitura, decretos, editais, portarias, despachos (presumidos), erratas e republicações;
- reconhece o edital da DBF que tira o efeito de outro (cancelamento ou revogação) e o grava mesmo sem citar
  programa: a DBF não publica despacho para isso ([detalhes](docs/funcionamento.md#cancelamento-de-edital-e-despacho)).

Análise semântica dos atos **não** faz parte do projeto.

## Etapas

| # | Etapa | Situação |
|---|-------|----------|
| 1 | Captura dos cadernos da CEPE | implementada |
| 1b | Separação dos decretos e editais do caderno e gravação dos inéditos em `dados/pendentes` | implementada |
| 2 | Identificação (PyMuPDF + RegEx) | implementada |
| 3 | Validação de duplicidade e republicação contra a base da DBF | implementada |
| 4 | Normalização: PDF limpo com o layout da base (decreto: o da DBF; edital: o texto do SDOE) (fpdf2) | implementada |
| 5 | Gravação na pasta da DBF | implementada |
| – | Catálogo dos atos (CSV, só leitura) | implementada; a portaria só é reconhecida, fora do pipeline |

O original só é descartado depois de o resultado ser gravado e conferido na base.

Republicação: a publicação mais antiga de um número fica com `Decreto N.pdf`; as seguintes, com `Decreto N
(republicação).pdf`, `(republicação 2)` e assim por diante. A data de cada arquivo gravado fica em
`dados/registro_publicacoes.json`. Detalhes em [`docs/funcionamento.md`](docs/funcionamento.md#republicação).

Anos antigos: o pipeline lê corretamente os cadernos de **2020 em diante**. De 2010 a 2019, a leitura em cascata relê
o decreto com o fecho antigo ou coluna a coluna e marca o que recuperou; o que nenhuma leitura aprova vai para revisão
manual ([`docs/funcionamento.md`](docs/funcionamento.md#cadernos-antigos-ano-limite)).

## Instalação

Python 3.11 ou mais novo.

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env                 # Windows: copy .env.example .env
```

No `.env`, informe `PASTA_DBF` (a pasta da base oficial da DBF). Proxy, certificado e WSL2: veja [`docs/uso.md`](docs/uso.md).

Opcional: `pip install -e .` (sempre em modo editável, na pasta do repositório) dá o comando `dbf-cepe`, que é o mesmo que
`python main.py`.

## Uso

```bash
python main.py --baixar --de 2026-10-01 --ate 2026-10-20   # etapa 1: baixa os cadernos para dados/cadernos
python main.py --separar dados/cadernos                     # etapa 1b: lista os decretos e editais e se a DBF já os tem (só lê)
python main.py --separar dados/cadernos --comparar          # compara o texto com o PDF da base (só lê)
python main.py --separar dados/cadernos --gravar            # grava os inéditos e as republicações em dados/pendentes
python main.py --simular                                     # lote (etapas 2 a 5): mostra o que faria
python main.py                                               # lote de verdade: grava na base da DBF
python main.py --conferir [--simular]                       # revisa a pasta "conferir duplicata" pelo terminal
python main.py --limpar-cadernos PASTA [--mes AAAA-MM] [--simular]  # apaga os cadernos já processados
python main.py --catalogar dados/cadernos [--com-base]      # CSV de todos os atos (só lê)
python main.py --verificar-ocr                               # o Tesseract (OCR) está pronto? (só lê)
```

Rode sempre `--simular` antes do lote: o descarte de PDFs é definitivo. Rode os lotes em **ordem cronológica** (dos
cadernos mais antigos para os mais novos). O registro de cada decisão fica em
`logs/pipeline.log`, com os mesmos blocos do terminal ([como ler a saída](docs/uso.md#como-ler-a-saída)). Opções,
mensagens e casos de erro de cada modo: [`docs/uso.md`](docs/uso.md).

### Lote histórico (meses anteriores a 2026)

Um mês por vez, em ordem cronológica, cada mês na própria pasta. A fonte sai da data (o S3 de 2004 a 05/2026, o site
atual depois; antes de 2004, o acervo digitalizado, só pelo `ferramentas.lote_historico`). Exemplo, fevereiro de 2020
(PowerShell):

```powershell
$mes = "2020-02"; $de = "2020-02-01"; $ate = "2020-02-29"
$pasta = "dados\historico\$($mes.Substring(0,4))\$mes"   # um ano por pasta: dados\historico\2020\2020-02
$env:PASTA_CADERNOS = $pasta                                 # baixa na pasta do mês, não em dados\cadernos
python main.py --baixar --de $de --ate $ate
Remove-Item Env:PASTA_CADERNOS
python main.py --separar $pasta --comparar                   # lista e compara com a base (só lê)
python main.py --separar $pasta --gravar
python main.py --simular
python main.py
python main.py --conferir                                    # decide os que foram para "conferir duplicata"
python main.py --limpar-cadernos $pasta --simular            # o que pode ser apagado do mês
python main.py --limpar-cadernos $pasta                      # apaga a mesma lista
```

Para vários meses de uma vez: baixa todos os meses e depois processa, parando o processamento no primeiro sinal de
problema (o download dos outros meses não para):

```powershell
python -m ferramentas.lote_historico --de 2020-03 --ate 2020-12              # só simula
python -m ferramentas.lote_historico --de 2020-03 --ate 2020-12 --executar   # grava na base e apaga os cadernos processados
python -m ferramentas.lote_historico --de 2026-12 --ate 2026-12 --so-baixar  # só baixa (ex.: o download diário)
python -m ferramentas.lote_historico --de 2026-12 --ate 2026-12 --so-processar --executar  # só processa o já baixado
python -m ferramentas.lote_historico --automatico   # baixa os próximos meses do histórico (para o agendador)
```

O download do histórico roda sozinho, de manhã e à noite, pelo Agendador de Tarefas do Windows: cada rodada baixa
primeiro os meses que falharam antes (pendentes de download) e depois os 6 meses mais antigos que faltam (do acervo digitalizado, até 2003, no máximo 3, por causa do OCR), de 1999-01 até o mês anterior ao atual (com a rotina diária ligada, até o mês antes do
primeiro dela). O processamento continua manual, mês a mês, com `--so-processar`. Com um token do GitHub no `.env`,
cada rodada comenta numa issue quando começa e quando termina, e a falha chega como notificação no celular; se a
rodada nem rodar (PC desligado, tarefa desativada, token vencido), um workflow do GitHub que vigia a issue de hora em
hora avisa ([como configurar](docs/uso.md#notificação-no-github)).

```powershell
powershell -ExecutionPolicy Bypass -File ferramentas\agendar_download_historico.ps1  # agenda uma vez (07:30 e 19:30)
```

Detalhes: [`docs/uso.md`](docs/uso.md#download-automático-do-histórico---automatico).

Os meses de antes de 2004 vêm do acervo digitalizado e só têm OCR (nada vai para a base). Os CNPJs e CACEPEs que o
OCR não conseguiu confirmar se conferem pelo terminal, um por um, com o recorte da imagem aberto ao lado; as
decisões ficam guardadas e não se perdem quando o OCR roda de novo. O que já estiver anotado na planilha
`revisao_AAAA.csv` (da `revisao_do_acervo`) vem sozinho
([como usar](docs/uso.md#conferência-dos-números-do-ocr-do-acervo-conferir_acervo)):

```powershell
python -m ferramentas.conferir_acervo            # todos os meses com algo a revisar
python -m ferramentas.conferir_acervo 1999-11    # só um mês
```

Passo a passo, o que conferir em cada etapa e o ano-limite (2020): [`docs/uso.md`](docs/uso.md#lote-histórico).

### Rotina diária (automática)

Com o histórico em dia, o Agendador de Tarefas do Windows roda a rotina de terça a sábado às 22h. Ela baixa, separa e
grava na base os cadernos do dia, para no primeiro sinal de problema e mostra o resultado numa notificação e em
`logs\rotina_diaria.log`. A conferência continua manual (`--conferir`). Com o token do GitHub no `.env`, ela também
comenta numa issue `Rotina diária` quando começa e quando termina, e a parada ou o erro chega como notificação no
celular ([como configurar](docs/uso.md#notificação-no-github)).

Ela fica desligada até `ROTINA_DIARIA_ATIVA=sim` no `.env`. Quando o histórico estiver em dia, é só trocar o `nao` por
`sim`: ela começa sozinha no mês seguinte ao último que o `lote_historico --executar` concluiu.

```powershell
powershell -ExecutionPolicy Bypass -File ferramentas\agendar_rotina.ps1  # agenda uma vez (terça a sábado, 22h)
```

Detalhes: [`docs/uso.md`](docs/uso.md#rotina-diária-agendador-de-tarefas-do-windows).

## Testes

```bash
pytest
ruff check .
```

Parte dos testes usa decretos e trechos de cadernos reais, já publicados (`tests/amostras*`). Se faltar uma amostra, os
testes reprovam. O CI (GitHub Actions) roda o ruff e a suíte em Python 3.11 e 3.14 a cada push na `main` e a cada pull
request.

## Estrutura

```
main.py              atalho: python main.py ... roda a linha de comando sem instalar
src/dbf_cepe/        o pacote: cli, config, proxy, captura, catalogo
  regras/            RegEx dos atos (regras_atos.py, fonte única das regras), espécies e programas da DBF
  leitura/           leitura do PDF, separação dos atos do caderno e identificação
  pipeline/          duplicidade, normalização, gravação, comparação e os modos lote e relatório
  recursos/fontes/   fontes Liberation (SIL OFL)
ferramentas/         fora do pipeline: lote histórico, rotina diária, levantamento de exemplos e regressão do separador
docs/                documentação
tests/               testes automatizados
```

## Documentação

- [`docs/uso.md`](docs/uso.md): como rodar cada modo, o que ele mostra, e problemas de rede e de base.
- [`docs/funcionamento.md`](docs/funcionamento.md): como funciona por dentro, decisões e limitações.
- [`docs/roteiro_de_testes.md`](docs/roteiro_de_testes.md): o que conferir antes de aceitar uma mudança.
- [`docs/plano_ocr.md`](docs/plano_ocr.md): plano da leitura por OCR com o Tesseract; em implementação (a base em imagem já é lida por OCR; as páginas dos cadernos ainda não).

## Como ler o código

Cada módulo Python começa com quatro blocos: o que faz, em que etapa entra, o que
recebe e devolve, e quais decisões ou limites mantém. Funções e classes públicas
explicam somente argumentos não óbvios, retornos, exceções e efeitos em disco.
Assim, a corrente principal pode ser lida de fora para dentro:

1. [`main.py`](main.py) encaminha a CLI; [`src/dbf_cepe/cli.py`](src/dbf_cepe/cli.py)
   escolhe captura, separação, lote ou catálogo.
2. [`src/dbf_cepe/regras/especies.py`](src/dbf_cepe/regras/especies.py) e
   [`src/dbf_cepe/regras/programas.py`](src/dbf_cepe/regras/programas.py) concentram
   as regras de domínio, com evidência `amostra`, `publicado` ou `presumido`.
3. [`src/dbf_cepe/leitura/`](src/dbf_cepe/leitura/) separa, lê e identifica; a
   comparação e a duplicidade só confirmam o que já existe, sem análise semântica.
4. [`src/dbf_cepe/pipeline/normalizador.py`](src/dbf_cepe/pipeline/normalizador.py)
   reconstrói o PDF e [`src/dbf_cepe/pipeline/armazenamento.py`](src/dbf_cepe/pipeline/armazenamento.py)
   só apaga os temporários depois da cópia, SHA-256 e releitura confirmadas.

Os comentários de linha ficam reservados a decisões que não são evidentes no
código, como tolerâncias de layout, ligaduras do Diário e o motivo de
`SSL_ESTRITO=nao`. As ferramentas em [`ferramentas/`](ferramentas/) investigam ou
fazem regressão; não são etapas do pipeline. A suíte em [`tests/`](tests/) protege
as regras de negócio, os limites de segurança e as transições entre etapas.
