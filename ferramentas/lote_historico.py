"""Ferramenta auxiliar: roda o lote histórico de vários meses, baixando primeiro todos os meses
e depois processando um mês por vez, parando o processamento no primeiro sinal de problema.

Download e processamento são fases separadas: um problema no processamento (ou no download de
um mês) não impede o download dos outros meses. As fases também rodam sozinhas:
  --so-baixar     só baixa; segue para o próximo mês mesmo com falha (lista as falhas no fim);
  --so-processar  só processa os cadernos que já estão nas pastas dos meses (não usa a rede);
  --automatico    só baixa os próximos meses do histórico que ainda faltam, para o agendador do
                  Windows (ver "Download automático" abaixo e ferramentas/download_automatico.py).

Faz o mesmo que o passo a passo de docs/uso.md ("Lote histórico"):

    1. baixa os cadernos de todos os meses em dados/historico/AAAA/AAAA-MM. A fonte sai do mês,
       sem opção: os PDFs do S3 de 01/2004 a 05/2026, o site atual depois. Antes de 2004 não há
       PDF: o mês vem do acervo digitalizado (páginas escaneadas + OCR, ferramentas/acervo_sdoe.py).
       Nesta fase (também com --so-baixar), primeiro o download de todos os meses e depois o OCR
       dos meses do acervo, só com o que está na pasta: um erro do OCR não para o download e não
       é falha de download (fica "OCR pendente", refeito na rodada seguinte ou com --so-processar,
       sem baixar de novo). O mês do acervo fica só nisso, sem gravar nada na base: os passos 2 a
       6 não valem para ele;

e, para cada mês, em ordem cronológica:

    2. --separar --comparar (só lê);
    3. --separar --gravar (grava em dados/pendentes);
    4. lote simulado;
    5. lote de verdade (só com --executar);
    6. limpeza dos cadernos do mês (só com --executar): mostra no log a lista do que pode
       ser apagado e apaga em seguida (pipeline/limpeza.py). O caderno com alguma pendência
       (conferir duplicata sem decisão, PDF em erros...) fica, com o motivo no log.

O processamento para ANTES de gravar qualquer coisa do mês quando:
  - o download não trouxe nenhum caderno, ou houve falha / falta de conexão (com --so-processar:
    a pasta do mês não tem caderno);
  - o download indicou possível bloqueio do servidor (muitos dias com edição, de terça a sábado,
    respondendo só 403: ver captura.suspeita_de_bloqueio; no acervo, HTTP 403 ou 429) ou, no
    acervo, o site fora do ar (sem resposta ou com erro 5xx depois de todas as tentativas, em
    dois meses seguidos: num mês só, é falha comum desse mês);
  - algum decreto da DBF foi reprovado no critério da leitura em cascata (texto cortado ou
    misturado: revisão manual);
  - algum decreto da DBF que a base já tem ficou com similaridade abaixo de 95%;
  - algum decreto não pôde ser gravado em pendentes;
  - a simulação do lote mandaria algo para erros ou falharia ao gravar.

E não começa se `dados/pendentes` já tiver PDFs (sobra de uma rodada anterior); o download
roda assim mesmo.

O que vai para "conferir duplicata" NÃO para a sequência: é anotado no resumo, e a
conferência fica para o fim (`python main.py --conferir`).

Uso (da raiz do repositório, com o .env apontando para a base certa):
    python -m ferramentas.lote_historico --de 2020-03 --ate 2020-06              # só simula
    python -m ferramentas.lote_historico --de 2020-03 --ate 2020-06 --executar   # grava na base
    python -m ferramentas.lote_historico --de 2026-12 --ate 2026-12 --so-baixar  # só baixa
    python -m ferramentas.lote_historico --de 2026-12 --ate 2026-12 --so-processar [--executar]
    python -m ferramentas.lote_historico --reorganizar [--executar]  # AAAA-MM -> AAAA/AAAA-MM
    python -m ferramentas.lote_historico --automatico [--meses 6]   # os próximos meses da fila

Download automático (decisão de 11/12/2026): o agendador do Windows roda o --automatico de manhã e
à noite; cada rodada baixa os 6 meses mais antigos que ainda faltam (do acervo, antes de 2004, no
máximo 3: o OCR é demorado), de 1999-01 até o mês anterior
ao atual (com a rotina diária ligada, até o mês antes do primeiro dela), só os de 2004 em diante,
que não têm OCR (decisões de 30/12/2026: acabados eles, a fila para; do acervo, só os dias dos
atos citados, depois), com pausas entre os pedidos e entre os meses (ver download_automatico.py),
e anota o resultado em
dados/historico/download_automatico.json. Mês com falha no download (no automático ou num lote
manual) fica pendente de download: a rodada seguinte baixa primeiro os pendentes e depois os
meses novos de sempre (o pendente não ocupa a vaga de um mês novo). Depois de 3 falhas na rodada
automática, o mês sai da fila e fica no resumo, até um --so-baixar manual dele dar certo. O processamento
continua manual (--so-processar), um mês por vez, nos meses que o resumo dá como baixados.
Com NOTIFICACAO_GITHUB_* no .env, cada rodada comenta numa issue do GitHub quando começa e quando
termina (ferramentas/notificacao_github.py), para acompanhar de fora do PC.

Pastas: um ano por pasta e, dentro dela, um mês por pasta (dados/historico/2020/2020-03;
decisão de 17/11/2026, para o histórico de 1999 a 2026). A pasta do mês mantém o ano no nome
para ser reconhecível sozinha. Até 17/11/2026 os meses ficavam direto em dados/historico
(dados/historico/2020-03): o `--reorganizar` move essas pastas (sem --executar, só mostra), e o
lote não começa enquanto houver uma, para não baixar de novo um mês que já existe. Mover não
perde nada: o manifesto, a simulação da limpeza e o registro de publicações guardam o nome do
caderno, não o caminho.

Sem --executar, cada mês é baixado, separado e simulado, mas nada vai para a base,
`dados/pendentes` é esvaziado no fim do mês (os PDFs gerados ali só serviam à simulação)
e nenhum caderno é apagado. Se o mês parar depois do --gravar e antes do lote de verdade
(falha ao gravar em pendentes, simulação com problema), `dados/pendentes` também é
esvaziado, com ou sem --executar: nada daquilo foi para a base, e rodar o mês de novo
gera tudo outra vez. Se parar no lote de verdade, o que sobrou em pendentes fica. Com --executar e --manter-cadernos, também não se apaga nada.
Sai com código 0 se todos os meses terminaram, 1 se parou num mês (com --so-baixar e --automatico:
se algum mês teve falha no download), 2 em erro de uso. O --automatico sai com 0 também quando
outra rodada automática ainda está baixando (esta não faz nada) e quando a fila acabou.

Com --executar, cada mês já acabado que termina sem problema fica anotado em
dados/rotina_diaria.json (o mês seguinte a ele): é dali que a rotina diária começa
(ferramentas/rotina_diaria.py, ligada por ROTINA_DIARIA_ATIVA no .env). A anotação só avança.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
import traceback
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path

from dbf_cepe import captura, saida
from ferramentas import acervo_sdoe
from ferramentas import download_automatico as fila
from ferramentas import notificacao_github
from dbf_cepe.cli import _configurar_log, capturar
from dbf_cepe.config import Configuracao, ErroConfiguracao, carregar_configuracao, configuracao_para_avisar
from dbf_cepe.pipeline import limpeza as limpeza_dos_cadernos
from dbf_cepe.pipeline.lote import Destino, executar, listar_pdfs
from dbf_cepe.pipeline.duplicidade import PastaDbfIndisponivel, chave_nome
from dbf_cepe.pipeline.registro import GRAVADO, ErroRegistro, Registro
from dbf_cepe.pipeline.relatorio import ResumoRelatorio, relatorio_dos_cadernos

log = logging.getLogger("pipeline")

PASTA_HISTORICO = Path("dados/historico")
_MES_NO_FORMATO_ANTIGO = re.compile(r"^\d{4}-\d{2}$")
# A fonte de cada mês sai da data (decisão de 10/12/2026: quem roda não escolhe a fonte):
#   - antes de 2004: o acervo digitalizado (ferramentas/acervo_sdoe.py), o único
#     lugar com as edições antigas; páginas escaneadas, só baixadas e lidas por OCR;
#   - de 2004 a 05/2026: os PDFs do S3;
#   - depois: o site atual da CEPE (resumo diário).
# As datas de corte ficam em captura.py (PRIMEIRO_DIA_DO_S3, ULTIMO_DIA_DO_S3), as mesmas do --baixar.
FONTE_ACERVO = "acervo"
SIMILARIDADE_MINIMA = 0.95
# Dias com edição (terça a sábado) seguidos respondendo só 403 que interrompem o download
# do mês na hora (possível bloqueio do servidor), sem consultar os dias que faltam.
# 8 (decisão de 30/12/2026; antes, 5): o S3 não tem a semana do Carnaval de 2004 (21 a 27/02, 5
# dias com edição), e 28/02 está lá. Com 5, o download parava no último dia da lacuna, sem
# chegar ao dia que a desfaz (captura.lacunas), e a fila ficava presa em 2004-02.
PARAR_APOS_403_SEGUIDOS = 8


class ErroDeUso(Exception):
    pass


# ----------------------------------------------------------------------------
# Próximo mês da rotina diária: o primeiro ainda não encerrado
# ----------------------------------------------------------------------------

# Escrito aqui (cada mês já acabado que o --executar conclui sem problema) e pela rotina diária
# (ferramentas/rotina_diaria.py), que começa por ele quando ROTINA_DIARIA_ATIVA=sim.
ARQUIVO_PROXIMO_MES = Path("dados/rotina_diaria.json")


def mes_seguinte(inicio: date) -> date:
    return date(inicio.year + inicio.month // 12, inicio.month % 12 + 1, 1)


def ler_proximo_mes(caminho: Path | None = None) -> date | None:
    """O primeiro mês ainda não encerrado; None se nenhum mês foi anotado."""
    caminho = caminho or ARQUIVO_PROXIMO_MES
    if not caminho.exists():
        return None
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        return date.fromisoformat(dados["proximo_mes"] + "-01")
    except (OSError, ValueError, KeyError, TypeError) as erro:
        raise ErroDeUso(f"próximo mês da rotina ilegível em {caminho}: {erro}") from erro


def gravar_proximo_mes(proximo_mes: date, caminho: Path | None = None) -> None:
    """Grava de forma atômica (arquivo temporário e troca)."""
    caminho = caminho or ARQUIVO_PROXIMO_MES
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(".json.tmp")
    temporario.write_text(
        json.dumps({"proximo_mes": f"{proximo_mes:%Y-%m}", "atualizado_em": datetime.now().isoformat(timespec="seconds")},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporario, caminho)


def anotar_mes_concluido(inicio: date, caminho: Path | None = None) -> bool:
    """Depois de um mês já acabado gravado sem problema: o próximo mês passa a ser o seguinte a
    ele. Só avança: rodar de novo um mês antigo não faz a rotina voltar. Devolve se mudou."""
    seguinte = mes_seguinte(inicio)
    atual = ler_proximo_mes(caminho)
    if atual is not None and atual >= seguinte:
        return False
    gravar_proximo_mes(seguinte, caminho)
    return True


@dataclass
class Mes:
    inicio: date
    cadernos_baixados: int = 0
    resumo_separacao: ResumoRelatorio | None = None
    resumo_gravacao: ResumoRelatorio | None = None
    lote: Counter[Destino] = field(default_factory=Counter)
    limpeza: limpeza_dos_cadernos.ResultadoLimpeza | None = None
    baixado: bool = False  # o download rodou nesta execução (sem --so-processar)
    problema_no_download: str = ""  # vazio = download sem falha
    bloqueio: bool = False  # o download indicou possível bloqueio do servidor
    fora_do_ar: bool = False  # acervo: o site não respondeu, ou deu erro 5xx, em todas as tentativas
    nao_tentado: bool = False  # não baixado: um mês anterior da rodada parou o download (`interrompe`)
    parada: str = ""  # motivo da parada do processamento; vazio = mês concluído
    acervo: acervo_sdoe.ResultadoDoMes | None = None  # só nos meses do acervo digitalizado
    ocr_rodou: bool = False  # acervo: o OCR do mês rodou nesta execução
    problema_no_ocr: str = ""  # acervo: dias sem OCR (vazio = OCR completo); não é falha de download
    ate: date | None = None  # último dia a baixar (rotina diária: hoje); None = o fim do mês
    nota: str = ""  # observação que não para a sequência (rotina diária: mês ainda sem caderno)
    # Base nova (--rebaixar-apagados): baixa de novo os cadernos que a limpeza já apagou.
    rebaixar_apagados: bool = False

    @property
    def nome(self) -> str:
        return f"{self.inicio:%Y-%m}"

    @property
    def fim(self) -> date:
        proximo = (self.inicio.replace(day=28) + timedelta(days=4)).replace(day=1)
        return proximo - timedelta(days=1)

    @property
    def ultimo_dia(self) -> date:
        return min(self.ate, self.fim) if self.ate else self.fim

    @property
    def fonte(self) -> str:
        return captura.fonte_do_dia(self.inicio) or FONTE_ACERVO

    @property
    def interrompe(self) -> bool:
        """O problema é do site, não do mês: os meses seguintes não são baixados e este não conta
        como falha na fila (continua onde estava, novo ou pendente)."""
        return self.bloqueio or self.fora_do_ar


def meses(de: date, ate: date) -> list[date]:
    if ate < de:
        raise ErroDeUso("--ate é anterior a --de")
    lista, atual = [], de.replace(day=1)
    while atual <= ate:
        lista.append(atual)
        atual = (atual.replace(day=28) + timedelta(days=4)).replace(day=1)
    return lista


def _hoje() -> date:
    return date.today()


def _mes_iso(texto: str) -> date:
    try:
        return date.fromisoformat(texto + "-01")
    except ValueError:
        raise argparse.ArgumentTypeError(f"mês inválido: {texto!r} (use AAAA-MM)")


def motivos_de_parada_na_separacao(resumo: ResumoRelatorio, registrados: frozenset[str] = frozenset()) -> list[str]:
    """`registrados`: as chaves (`chave_nome`) dos arquivos da base que estão no registro de
    publicações. Com eles, o texto diferente não para o mês: o lote manda a publicação sem sinal de
    republicação para o --conferir (regra 6 de pipeline/republicacao.py, decisão de 29/12/2026)."""
    motivos = [f"decreto da DBF reprovado no critério de leitura: {r}" for r in resumo.reprovados_dbf]
    motivos += [f"edital da DBF com número repetido na base em outra série, a conferir: {r}"
                for r in resumo.series_a_conferir]
    for nome, comparado in resumo.comparacoes:
        # Base lida por OCR: a similaridade é com o texto cru do OCR (cai com o ruído: 87,56% no
        # Decreto 38015 de 2012, confiança média 88, com uma só diferença real). Ali quem decide
        # são as diferenças que o OCR não explica, e com alguma o decreto vai para conferir.
        if comparado.por_ocr or chave_nome(nome) in registrados:
            continue
        if comparado.lido and not comparado.identico and comparado.similaridade < SIMILARIDADE_MINIMA:
            motivos.append(f"{nome}: similaridade {comparado.similaridade:.2%} com o arquivo da base")
    return motivos


def motivos_de_parada_no_lote(simulacao: Counter[Destino]) -> list[str]:
    motivos = []
    for destino in (Destino.ENVIADO_ERROS, Destino.ENVIADO_OCR, Destino.FALHA_AO_GRAVAR):
        if simulacao[destino]:
            motivos.append(f"{simulacao[destino]} PDF(s) com destino \"{destino.value}\" na simulação")
    return motivos


def impedimento_para_processar(cfg: Configuracao) -> str:
    """Por que o processamento não pode começar (vazio = pode). Não impede o download."""
    if cfg.pasta_dbf is None:
        return "PASTA_DBF não está definida no .env"
    sobra = listar_pdfs(cfg.pasta_temp)
    if sobra:
        return (f"{cfg.pasta_temp} tem {len(sobra)} PDF(s) de uma rodada anterior; rode o lote "
                "(python main.py) ou esvazie a pasta antes")
    return ""


def _esvaziar_pendentes(cfg: Configuracao) -> None:
    """Apaga os PDFs que o --gravar deste mês pôs em pendentes e que não vão para a base
    (simulação, ou parada antes do lote de verdade). Ao rodar o mês de novo, eles são gerados
    outra vez; sem isto, a rodada seguinte recusaria começar ("PDFs de uma rodada anterior")."""
    for pdf in listar_pdfs(cfg.pasta_temp):
        pdf.unlink()


def pasta_do_mes(nome: str, historico: Path | None = None) -> Path:
    """dados/historico/AAAA/AAAA-MM."""
    return (historico or PASTA_HISTORICO) / nome[:4] / nome


def pastas_no_formato_antigo(historico: Path | None = None) -> list[Path]:
    """As pastas de mês direto em dados/historico (AAAA-MM), do formato anterior a 17/11/2026."""
    historico = historico or PASTA_HISTORICO
    if not historico.is_dir():
        return []
    return sorted(p for p in historico.iterdir() if p.is_dir() and _MES_NO_FORMATO_ANTIGO.match(p.name))


@dataclass
class Juncao:
    """O que fazer para levar uma pasta de mês solta (dados/historico/AAAA-MM) para dentro da
    pasta do ano. `conflitos` não vazio: nada é feito com esta pasta."""
    antiga: Path
    nova: Path
    mover_pasta: bool = False  # o destino não existe: a pasta inteira é movida
    mover: list[str] = field(default_factory=list)  # arquivos levados para o destino
    repetidos: list[str] = field(default_factory=list)  # idênticos no destino: a cópia solta é apagada
    descartar: list[str] = field(default_factory=list)  # a simulação da limpeza (é refeita)
    manifesto: dict | None = None  # manifesto combinado, se as duas pastas tinham manifesto
    entradas_combinadas: int = 0  # o mesmo caderno nos dois manifestos, combinado (`combinar_entradas`)
    conflitos: list[str] = field(default_factory=list)


def _sha256(arquivo: Path) -> str:
    import hashlib

    resumo = hashlib.sha256()
    with open(arquivo, "rb") as entrada:
        for bloco in iter(lambda: entrada.read(1 << 20), b""):
            resumo.update(bloco)
    return resumo.hexdigest()


# Campos que podem diferir entre as duas entradas do MESMO arquivo: o mês baixado duas vezes
# (data do download) e processado numa das pastas só (caso de 2010-09, 18/11/2026).
_CAMPOS_COMBINAVEIS = {"baixado_em", "processado_em", "processamento"}


def combinar_entradas(solta: dict, do_ano: dict) -> dict | None:
    """A entrada do mesmo caderno nos dois manifestos, combinada; None se não for seguro.
    Só combina o mesmo arquivo (sha256, tamanho e url iguais) com diferença apenas na data do
    download e no processamento: fica o processamento de quem o tem (os dois com processamento
    diferente: None) e a data do download mais antiga. Caderno marcado como apagado em uma das
    pastas (`apagado_em`) nunca é combinado."""
    if not solta.get("sha256") or any(solta.get(c) != do_ano.get(c) for c in ("sha256", "tamanho", "url")):
        return None
    diferentes = {c for c in solta.keys() | do_ano.keys() if solta.get(c) != do_ano.get(c)}
    if not diferentes <= _CAMPOS_COMBINAVEIS:
        return None
    com_processamento = [e for e in (solta, do_ano) if "processamento" in e]
    if len(com_processamento) == 2 and {"processamento", "processado_em"} & diferentes:
        return None
    base = dict(com_processamento[0] if com_processamento else do_ano)
    datas = [e["baixado_em"] for e in (solta, do_ano) if e.get("baixado_em")]
    if datas:
        base["baixado_em"] = min(datas)
    return base


def diferencas_do_manifesto(antigo: dict, atual: dict, diferentes: list[str]) -> list[str]:
    """Que campos diferem entre as entradas do mesmo caderno nos dois manifestos, quantas
    vezes, e o exemplo do primeiro. Serve para decidir a junção à mão: só `baixado_em`
    diferente, com o mesmo `sha256`, é o mesmo caderno baixado duas vezes."""
    campos: Counter[str] = Counter()
    mesmo_arquivo = 0
    for chave in diferentes:
        a, b = antigo[chave], atual[chave]
        campos.update(c for c in a.keys() | b.keys() if a.get(c) != b.get(c))
        mesmo_arquivo += bool(a.get("sha256")) and a.get("sha256") == b.get("sha256")
    linhas = [
        "  campos diferentes: " + ", ".join(f"{c} ({n})" for c, n in campos.most_common()),
        f"  mesmo sha256 (mesmo arquivo) nos dois: {mesmo_arquivo} de {len(diferentes)}",
    ]
    exemplo = diferentes[0]
    for campo in sorted(c for c in campos if c != "processamento"):
        a, b = antigo[exemplo].get(campo, "(ausente)"), atual[exemplo].get(campo, "(ausente)")
        if a != b:
            linhas.append(f"  {exemplo} | {campo}: pasta solta {a} | pasta do ano {b}")
    if "processamento" in campos:
        tem = [nome for nome, m in (("pasta solta", antigo[exemplo]), ("pasta do ano", atual[exemplo]))
               if "processamento" in m]
        linhas.append(f"  {exemplo} | processamento: só em {', '.join(tem) or 'nenhuma'}"
                      if len(tem) < 2 else f"  {exemplo} | processamento: diferente nas duas")
    return linhas


def planejar_juncao(antiga: Path, nova: Path) -> Juncao:
    """Como juntar `antiga` em `nova` sem sobrescrever nada (só lê)."""
    juncao = Juncao(antiga, nova)
    if not nova.exists():
        juncao.mover_pasta = True
        return juncao
    for item in sorted(antiga.iterdir()):
        destino = nova / item.name
        if item.is_dir():
            juncao.conflitos.append(f"{item.name}: subpasta (junte à mão)")
        elif item.name == captura.NOME_MANIFESTO:
            try:
                antigo, atual = captura.ler_manifesto(antiga), captura.ler_manifesto(nova)
            except captura.ErroCaptura as erro:
                juncao.conflitos.append(str(erro))
                continue
            diferentes = sorted(k for k in antigo.keys() & atual.keys() if antigo[k] != atual[k])
            combinadas = {k: c for k in diferentes if (c := combinar_entradas(antigo[k], atual[k])) is not None}
            diferentes = [k for k in diferentes if k not in combinadas]
            juncao.entradas_combinadas = len(combinadas)
            if diferentes:
                juncao.conflitos.append(
                    f"{captura.NOME_MANIFESTO}: {len(diferentes)} caderno(s) com dados diferentes nas duas pastas "
                    f"(ex.: {diferentes[0]})"
                )
                juncao.conflitos += diferencas_do_manifesto(antigo, atual, diferentes)
            else:
                juncao.manifesto = {**atual, **antigo, **combinadas}
        elif item.name == limpeza_dos_cadernos.NOME_SIMULACAO:
            juncao.descartar.append(item.name)
        elif not destino.exists():
            juncao.mover.append(item.name)
        elif _sha256(item) == _sha256(destino):
            juncao.repetidos.append(item.name)
        else:
            juncao.conflitos.append(f"{item.name}: existe nas duas pastas com conteúdo diferente")
    return juncao


def executar_juncao(juncao: Juncao) -> None:
    """Faz o planejado (só se não houver conflito). O manifesto é gravado antes de mover os
    arquivos, e a pasta solta só é removida se ficar vazia."""
    if juncao.conflitos:
        return
    if juncao.mover_pasta:
        juncao.nova.parent.mkdir(parents=True, exist_ok=True)
        juncao.antiga.rename(juncao.nova)
        return
    if juncao.manifesto is not None:
        captura.gravar_manifesto(juncao.nova, juncao.manifesto)
        (juncao.antiga / captura.NOME_MANIFESTO).unlink()
    for nome in juncao.mover:
        (juncao.antiga / nome).rename(juncao.nova / nome)
    for nome in juncao.repetidos + juncao.descartar:
        (juncao.antiga / nome).unlink()
    juncao.antiga.rmdir()


def reorganizar(historico: Path | None = None, mover: bool = False) -> list[Juncao]:
    """Leva cada dados/historico/AAAA-MM para dados/historico/AAAA/AAAA-MM: move a pasta, ou,
    se o destino já existe, junta as duas (ver `planejar_juncao`). Sem `mover`, só planeja.
    A pasta com conflito fica como está."""
    juncoes = [planejar_juncao(antiga, pasta_do_mes(antiga.name, historico)) for antiga in pastas_no_formato_antigo(historico)]
    if mover:
        for juncao in juncoes:
            executar_juncao(juncao)
    return juncoes


def descrever(juncao: Juncao, feito: bool) -> list[str]:
    verbo = "" if feito else " (simulação)"
    if juncao.conflitos:
        return [f"{juncao.antiga}: NÃO mexida, junte à mão:"] + [f"    {c}" for c in juncao.conflitos]
    if juncao.mover_pasta:
        return [f"{juncao.antiga} -> {juncao.nova}{verbo}"]
    partes = [f"{len(juncao.mover)} arquivo(s) movido(s)"]
    if juncao.repetidos:
        partes.append(f"{len(juncao.repetidos)} idêntico(s) já no destino (cópia solta apagada)")
    if juncao.manifesto is not None:
        partes.append(f"manifestos combinados ({len(juncao.manifesto)} cadernos)")
    if juncao.entradas_combinadas:
        partes.append(f"{juncao.entradas_combinadas} caderno(s) nos dois manifestos com o mesmo arquivo: mantido o "
                      "processamento e a data do primeiro download")
    if juncao.descartar:
        partes.append("simulação da limpeza descartada (rode o --limpar-cadernos --simular de novo)")
    return [f"{juncao.antiga} juntada a {juncao.nova}{verbo}: {'; '.join(partes)}"]


def baixar_mes(cfg: Configuracao, mes: Mes, exigir_cadernos: bool = True, devagar: bool = False) -> Mes:
    """Só o download do mês (até `mes.ultimo_dia`), na pasta do mês. Problema no download fica em
    `mes.problema_no_download` (vazio = ok); nunca depende do processamento. `exigir_cadernos=False`
    (rotina diária, mês em andamento): mês ainda sem caderno não é problema, só fica em `mes.nota`.
    `devagar` (rodada automática): os pedidos ao S3 ou ao site no ritmo de download_automatico.py."""
    pasta = pasta_do_mes(mes.nome)
    saida.linha_em_branco(log)
    log.info(saida.titulo(f"DOWNLOAD DO MÊS {mes.nome} (fonte {mes.fonte})", "="),
             extra={"estrutura": True, "chave": mes.nome})
    if mes.fonte == FONTE_ACERVO:
        return baixar_mes_do_acervo(cfg, mes, pasta)
    ritmo = (dict(pausa=fila.PAUSA_ENTRE_PEDIDOS, variacao_da_pausa=fila.VARIACAO_DA_PAUSA) if devagar else {})
    downloads = capturar(replace(cfg, pasta_cadernos=pasta), mes.inicio, mes.ultimo_dia, False, mes.fonte,
                         parar_apos_403_seguidos=PARAR_APOS_403_SEGUIDOS, rebaixar_apagados=mes.rebaixar_apagados,
                         **ritmo)
    mes.cadernos_baixados = downloads[captura.StatusDownload.BAIXADO] + downloads[captura.StatusDownload.JA_BAIXADO]
    if downloads.suspeita_de_bloqueio:
        mes.bloqueio = True
        mes.problema_no_download = (
            f"possível bloqueio do servidor: {downloads.suspeita_de_bloqueio}. Espere algumas horas "
            "(ou até amanhã) e rode de novo a partir deste mês; o manifesto não baixa o que já veio"
        )
    elif downloads[captura.StatusDownload.FALHA] or downloads[captura.StatusDownload.SEM_CONEXAO]:
        mes.problema_no_download = "download com falha ou sem conexão (rode de novo; o manifesto não baixa o que já veio)"
    elif not mes.cadernos_baixados:
        if exigir_cadernos:
            mes.problema_no_download = "nenhum caderno no mês: confira a rede, o proxy e a fonte"
        else:
            mes.nota = f"nenhum caderno de {mes.inicio:%d/%m} a {mes.ultimo_dia:%d/%m}"
    mes.baixado = True
    return mes


def arquivos_registrados(cfg: Configuracao) -> frozenset[str]:
    """As chaves dos arquivos que o registro de publicações dá como gravados na base."""
    registro = Registro.carregar(cfg.registro)  # ilegível: ErroRegistro, o lote para
    return frozenset(chave_nome(e.arquivo) for e in registro.entradas if e.situacao == GRAVADO and e.arquivo)


def cadernos_na_pasta(pasta: Path) -> int:
    return sum(1 for p in pasta.glob("*.pdf") if p.is_file()) if pasta.is_dir() else 0


def processar_mes(cfg: Configuracao, mes: Mes, executar_de_verdade: bool, limpar: bool = True,
                  permitir_pasta_vazia: bool = False) -> Mes:
    """Separação, gravação em pendentes, simulação, lote e limpeza do mês, com os cadernos que
    já estão na pasta do mês (não baixa nada). Para no primeiro sinal de problema.
    `permitir_pasta_vazia`: a base nova, ainda vazia (o registro também precisa estar vazio:
    `duplicidade.recusar_vazia_com_registro`)."""
    pasta = pasta_do_mes(mes.nome)
    saida.linha_em_branco(log)
    log.info(saida.titulo(f"MÊS {mes.nome} (fonte {mes.fonte})", "="), extra={"estrutura": True, "chave": mes.nome})
    if mes.fonte == FONTE_ACERVO:
        return processar_mes_do_acervo(cfg, mes)

    if mes.problema_no_download:
        mes.parada = mes.problema_no_download
        return mes
    if mes.baixado and not mes.cadernos_baixados:  # mês em andamento ainda sem caderno (rotina diária)
        return mes
    if not mes.baixado:
        mes.cadernos_baixados = cadernos_na_pasta(pasta)
        if not mes.cadernos_baixados:
            mes.parada = (f"nenhum caderno em {pasta}: baixe antes "
                          f"(python -m ferramentas.lote_historico --so-baixar --de {mes.nome} --ate {mes.nome})")
            return mes

    mes.resumo_separacao = relatorio_dos_cadernos(cfg, pasta, comparar=True, permitir_pasta_vazia=permitir_pasta_vazia)
    motivos = motivos_de_parada_na_separacao(mes.resumo_separacao, arquivos_registrados(cfg))
    if motivos:
        mes.parada = "; ".join(motivos)
        return mes

    mes.resumo_gravacao = relatorio_dos_cadernos(cfg, pasta, gravar=True, permitir_pasta_vazia=permitir_pasta_vazia)
    if mes.resumo_gravacao.falhas:
        mes.parada = f"{mes.resumo_gravacao.falhas} decreto(s) não puderam ser gravados em pendentes"
        _esvaziar_pendentes(cfg)
        return mes

    simulacao = executar(cfg, simular=True, permitir_pasta_vazia=permitir_pasta_vazia)
    motivos = motivos_de_parada_no_lote(simulacao)
    if motivos:
        mes.parada = "; ".join(motivos)
        _esvaziar_pendentes(cfg)
        return mes
    if executar_de_verdade:
        mes.lote = executar(cfg, permitir_pasta_vazia=permitir_pasta_vazia)
        if mes.lote[Destino.FALHA_AO_GRAVAR] or mes.lote[Destino.ENVIADO_ERROS]:
            mes.parada = "o lote de verdade teve falha ao gravar ou mandou PDF para erros"
        elif limpar:
            mes.limpeza = limpeza_dos_cadernos.limpar(cfg, pasta, mes.inicio, exigir_simulacao=False)
            if mes.limpeza.falhas:
                mes.parada = f"{len(mes.limpeza.falhas)} caderno(s) não puderam ser apagados"
    else:
        mes.lote = simulacao
        _esvaziar_pendentes(cfg)  # só serviam à simulação
    return mes


def baixar_mes_do_acervo(cfg: Configuracao, mes: Mes, pasta: Path) -> Mes:
    """Mês antes de 2004, na fase de download: baixa do acervo digitalizado as páginas do Poder
    Executivo de cada dia, em `pasta`. O OCR vem depois do download de todos os meses
    (`fazer_ocr_do_acervo`, decisão de 14/12/2026): um erro dele não para o download. Com erro no
    meio, `mes.acervo` fica com os dias e as páginas já baixados."""
    log.info("Mês sem PDF no site: páginas escaneadas do acervo digitalizado; o OCR vem depois do download "
             "dos meses. Nada deste mês vai para a base; os decretos achados são para conferir na imagem.")
    mes.baixado = True
    mes.acervo = acervo_sdoe.ResultadoDoMes()
    try:
        acervo_sdoe.baixar_mes(acervo_sdoe.abrir_acervo(cfg), mes.nome, pasta, registro=log, resultado=mes.acervo)
    except (acervo_sdoe.ErroAcervo, OSError) as erro:
        mes.problema_no_download = f"acervo digitalizado: {erro}"
        # Sem resposta, ou com erro 5xx, depois de todas as tentativas (já com pausas de minutos):
        # é o site, e os meses seguintes dariam o mesmo (16 e 17/12/2026: 503 o dia todo).
        mes.fora_do_ar = isinstance(erro, acervo_sdoe.ErroDeRede)
        mes.bloqueio = isinstance(erro, acervo_sdoe.PossivelBloqueio)
        return mes
    for aviso in mes.acervo.avisos:
        saida.aviso(log, "%s", aviso)
    if not mes.acervo.dias:
        mes.problema_no_download = "o acervo digitalizado não tem o Poder Executivo neste mês"
    return mes


def fazer_ocr_do_acervo(cfg: Configuracao, mes: Mes, prazo: datetime | None = None) -> Mes:
    """O OCR dos dias do mês do acervo que estão na pasta (não usa a rede): PDF pesquisável, .txt
    e conferência por dia e o conferencia.csv. Dia já feito é reaproveitado. Dia que não termina
    fica em `mes.problema_no_ocr` (OCR pendente), sem ser falha de download; também os que não
    começaram antes do `prazo` da rodada automática."""
    pasta = pasta_do_mes(mes.nome)
    if mes.acervo is None:
        mes.acervo = acervo_sdoe.ResultadoDoMes()
    avisos_antes = len(mes.acervo.avisos)
    mes.ocr_rodou = True
    try:
        acervo_sdoe.fazer_ocr_do_mes(pasta, cfg_ocr=cfg.ocr, registro=log, resultado=mes.acervo, prazo=prazo)
    except OSError as erro:
        mes.problema_no_ocr = f"OCR do acervo: {erro}"
        return mes
    for aviso in mes.acervo.avisos[avisos_antes:]:
        saida.aviso(log, "%s", aviso)
    pendentes = mes.acervo.ocr_pendente
    if pendentes:
        primeiro = next(iter(pendentes.items()))
        mes.problema_no_ocr = f"{len(pendentes)} dia(s) sem OCR ({primeiro[0]}: {primeiro[1]})"
    return mes


def _ocr_dos_meses_do_acervo(cfg: Configuracao, meses_do_acervo: list[Mes], prazo: datetime | None = None) -> None:
    """O OCR dos meses do acervo, depois do download de todos os meses (só lê as pastas)."""
    com_dias = [m for m in meses_do_acervo if acervo_sdoe.dias_baixados(pasta_do_mes(m.nome))]
    if not com_dias:
        return
    for mes in com_dias:
        saida.bloco(log, f"OCR DO ACERVO {mes.nome} (depois do download dos meses)", chave=mes.nome)
        fazer_ocr_do_acervo(cfg, mes, prazo)
        log.log(_nivel_do_download(mes), "%s", resumo_do_download(mes))


def processar_mes_do_acervo(cfg: Configuracao, mes: Mes) -> Mes:
    """O mês do acervo não tem processamento: o download e o OCR rodam na fase de download. Com
    --so-processar (sem download), faz o OCR que falta com o que está na pasta (sem rede)."""
    if mes.problema_no_download:
        mes.parada = mes.problema_no_download
        return mes
    if not mes.baixado:
        if not acervo_sdoe.dias_baixados(pasta_do_mes(mes.nome)):
            log.info("Mês do acervo digitalizado sem dias baixados na pasta (ou baixado antes de 14/12/2026, com o "
                     "OCR junto): nada a processar.")
            return mes
        fazer_ocr_do_acervo(cfg, mes)
    if mes.problema_no_ocr:
        mes.parada = f"OCR PENDENTE: {mes.problema_no_ocr}"
    return mes


def rodar_mes(
    cfg: Configuracao, mes: Mes, executar_de_verdade: bool, limpar: bool = True, exigir_cadernos: bool = True
) -> Mes:
    """Download e processamento de um mês, em sequência (`exigir_cadernos`: ver `baixar_mes`)."""
    return processar_mes(cfg, baixar_mes(cfg, mes, exigir_cadernos), executar_de_verdade, limpar)


def _resumo_do_acervo(mes: Mes) -> str:
    a = mes.acervo or acervo_sdoe.ResultadoDoMes()
    texto = f"{mes.nome}: acervo digitalizado, {len(a.dias)} dia(s), {a.paginas} página(s) ({a.baixadas} baixada(s) agora)"
    if not mes.ocr_rodou:
        return f"{texto}, OCR depois do download dos meses"
    texto += (f", {a.total_de_decretos} decreto(s) achados pelo OCR, CNPJ/CACEPE {a.conferidos} confere(m) e "
              f"{a.corrigidos} corrigido(s), {a.a_revisar} a revisar")
    if a.revisados:
        texto += f" ({a.revisados} já revisado(s) na imagem)"
    if a.fora_da_dbf:
        texto += f" ({a.fora_da_dbf} de decreto(s) fora da DBF, sem conferência)"
    if a.paginas_sem_ocr:
        texto += f" ({a.paginas_sem_ocr} página(s) sem OCR)"
    return f"{texto}, nada vai para a base"


def resumo_do_download(mes: Mes) -> str:
    if mes.problema_no_download:
        estado = f"FALHA NO DOWNLOAD: {mes.problema_no_download}"
    elif mes.problema_no_ocr:
        estado = f"baixado; OCR PENDENTE: {mes.problema_no_ocr}"
    else:
        estado = "ok"
    if mes.fonte == FONTE_ACERVO:
        return f"{_resumo_do_acervo(mes)} | {estado}"
    return f"{mes.nome}: {mes.cadernos_baixados} caderno(s) | {estado}"


def _nivel_do_download(mes: Mes) -> int:
    if mes.problema_no_download:
        return logging.ERROR
    return logging.WARNING if mes.problema_no_ocr else logging.INFO


def resumo_do_mes(mes: Mes, executado: bool = True) -> str:
    if mes.fonte == FONTE_ACERVO:
        if mes.acervo is None and not mes.parada:
            return f"{mes.nome}: acervo digitalizado, nada a processar (sem dias baixados na pasta) | ok"
        estado = f"PAROU: {mes.parada}" if mes.parada else "ok"
        return f"{_resumo_do_acervo(mes)} | {estado}"
    s = mes.resumo_gravacao or mes.resumo_separacao
    situacoes = s.situacoes if s else Counter()
    partes = [
        f"{mes.cadernos_baixados} caderno(s)",
        f"{s.atos if s else 0} decreto(s)",
        f"inéditos {situacoes['INÉDITO'] + situacoes['REPUBLICAÇÃO'] + situacoes['ANTERIOR À DA BASE']}",
        f"já existem {situacoes['já existe na DBF'] + situacoes['já registrado']}",
        f"conferir {situacoes['CONFERIR DUPLICATA']}",
        *([f"norma sem empresa (não gravada) {n}"] if (n := situacoes["NORMA SEM EMPRESA"]) else []),
        f"{'gravados na base' if executado else 'iriam para a base'} {mes.lote[Destino.CONCLUIDO]}",
    ]
    if mes.limpeza is not None:
        partes.append(f"cadernos apagados {len(mes.limpeza.apagados)}, guardados {len(mes.limpeza.mantidos)}")
    if mes.nota:
        partes.append(mes.nota)
    estado = f"PAROU: {mes.parada}" if mes.parada else "ok"
    return f"{mes.nome}: {', '.join(partes)} | {estado}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--de", type=_mes_iso, metavar="AAAA-MM", help="primeiro mês")
    parser.add_argument("--ate", type=_mes_iso, metavar="AAAA-MM", help="último mês, inclusive")
    parser.add_argument("--reorganizar", action="store_true",
                        help="move dados/historico/AAAA-MM para dados/historico/AAAA/AAAA-MM "
                        "(sem --executar, só mostra)")
    parser.add_argument("--executar", action="store_true",
                        help="grava na base da DBF (sem isto, cada mês só é baixado, separado e simulado)")
    parser.add_argument("--manter-cadernos", action="store_true",
                        help="com --executar: não apaga os cadernos processados no fim de cada mês")
    parser.add_argument("--permitir-pasta-vazia", action="store_true",
                        help="base nova: aceita a PASTA_DBF vazia (só com o registro de publicações sem nada gravado)")
    parser.add_argument("--rebaixar-apagados", action="store_true",
                        help="base nova: baixa de novo os cadernos que a limpeza já apagou (não vale para o acervo)")
    etapa = parser.add_mutually_exclusive_group()
    etapa.add_argument("--so-baixar", action="store_true",
                       help="só baixa os cadernos dos meses; não separa, não roda o lote e não para num mês "
                       "com problema (segue para o próximo)")
    etapa.add_argument("--so-processar", action="store_true",
                       help="só processa os cadernos que já estão nas pastas dos meses; não baixa nada")
    etapa.add_argument("--automatico", action="store_true",
                       help="só baixa os próximos meses do histórico que ainda faltam (para o agendador); "
                       f"--de e --ate são opcionais (padrão: {fila.PRIMEIRO_MES:%Y-%m} até o mês anterior ao atual)")
    parser.add_argument("--meses", type=int, default=fila.MESES_POR_RODADA, metavar="N",
                        help=f"com --automatico: quantos meses novos por rodada (padrão {fila.MESES_POR_RODADA}; "
                        f"do acervo, antes de 2004, no máximo {fila.MESES_COM_OCR_POR_RODADA})")
    args = parser.parse_args(argv)
    if args.automatico and (args.executar or args.manter_cadernos or args.reorganizar):
        parser.error("--automatico só baixa: não se combina com --executar, --manter-cadernos nem --reorganizar")
    if args.meses != fila.MESES_POR_RODADA and not args.automatico:
        parser.error("--meses só vale com --automatico")
    if args.meses < 1:
        parser.error("--meses precisa ser 1 ou mais")
    if args.so_baixar and (args.executar or args.manter_cadernos):
        parser.error("--so-baixar não grava na base: não se combina com --executar nem --manter-cadernos")
    if args.so_processar and args.rebaixar_apagados:
        parser.error("--rebaixar-apagados baixa: não se combina com --so-processar")
    if args.automatico and (args.rebaixar_apagados or args.permitir_pasta_vazia):
        parser.error("--automatico não se combina com --rebaixar-apagados nem --permitir-pasta-vazia")
    if args.reorganizar:
        if args.de or args.ate or args.manter_cadernos or args.so_baixar or args.so_processar:
            parser.error("--reorganizar só se combina com --executar")
        try:
            juncoes = reorganizar(mover=args.executar)
        except OSError as erro:
            saida.imprimir_erro(str(erro))
            return 2
        print(saida.titulo("REORGANIZAR O HISTÓRICO" + ("" if args.executar else " (SIMULAÇÃO)")))
        for juncao in juncoes:
            for linha in descrever(juncao, args.executar):
                if juncao.conflitos:
                    saida.imprimir_aviso(linha)
                else:
                    print(linha)
        if not juncoes:
            print(f"Nada a reorganizar em {PASTA_HISTORICO}.")
        elif not args.executar and any(not j.conflitos for j in juncoes):
            print("Simulação: rode de novo com --executar para mover.")
        return 1 if any(j.conflitos for j in juncoes) else 0
    if (args.de is None or args.ate is None) and not args.automatico:
        parser.error("informe --de e --ate (ou use --reorganizar ou --automatico)")
    if args.automatico:
        return _main_automatico(args)
    try:
        _recusar_formato_antigo()
        lista = meses(args.de, args.ate)
        ler_proximo_mes()  # ilegível: recusa antes de começar, não depois de gravar um mês
        cfg = carregar_configuracao()
        _configurar_log(cfg.pasta_logs)
        impedimento = "" if args.so_baixar else impedimento_para_processar(cfg)
        if impedimento and args.so_processar:
            raise ErroDeUso(impedimento)
    except (ErroDeUso, ErroConfiguracao, fila.ErroFila) as erro:
        saida.erro_fatal(log, str(erro))
        return 2
    todos = [Mes(inicio, rebaixar_apagados=args.rebaixar_apagados) for inicio in lista]
    feitos: list[Mes] = []
    duracao_do_download: float | None = None
    try:
        if not args.so_processar:
            inicio_do_download = time.perf_counter()
            _baixar_todos(cfg, todos)
            duracao_do_download = time.perf_counter() - inicio_do_download
        if args.so_baixar:
            return 1 if any(m.problema_no_download for m in todos) else 0
        if impedimento:
            saida.erro_fatal(log, f"Download feito, processamento não começou: {impedimento}")
            return 2
        titulo = "LOTE HISTÓRICO" + ("" if args.executar else " (SIMULAÇÃO)")
        with saida.rodada(log, titulo):
            log.info("De %s a %s: %d mês(es), %s; base: %s.",
                     lista[0].strftime("%Y-%m"), lista[-1].strftime("%Y-%m"), len(lista),
                     "GRAVANDO NA BASE" if args.executar else "nada vai para a base", cfg.pasta_dbf)
            for mes in todos:
                processar_mes(cfg, mes, args.executar, limpar=not args.manter_cadernos,
                              permitir_pasta_vazia=args.permitir_pasta_vazia)
                feitos.append(mes)
                if args.executar and not mes.parada and mes.fonte != FONTE_ACERVO and mes.fim < date.today():
                    anotar_mes_concluido(mes.inicio)  # a rotina diária começa no mês seguinte
                saida.bloco(log, f"FIM DO MÊS {mes.nome}", chave=mes.nome)
                log.log(logging.ERROR if mes.parada else logging.INFO, "%s", resumo_do_mes(mes, args.executar))
                if mes.parada:
                    break
            _resumo_final(feitos, args.executar, args.manter_cadernos, duracao_do_download)
    except (ErroRegistro, ErroConfiguracao, PastaDbfIndisponivel, captura.ErroCaptura,
            limpeza_dos_cadernos.ErroLimpeza) as erro:
        saida.erro_fatal(log, str(erro))
        return 2
    except KeyboardInterrupt:
        saida.erro_fatal(log, "Interrompido (Ctrl+C). O mês em andamento pode ter PDFs em dados/pendentes.")
        return 130
    return 1 if feitos and feitos[-1].parada else 0


def _esperar_entre_meses(segundos: float) -> None:
    time.sleep(segundos)


def _baixar_cada_mes(cfg: Configuracao, todos: list[Mes], prazo: datetime | None = None, com_ocr: bool = True,
                     devagar: bool = False) -> None:
    """Baixa os meses em ordem e, depois de todos, faz o OCR dos meses do acervo (só com a pasta).
    Um mês que falha por um problema dele fica com o problema anotado, e a rodada segue. Possível
    bloqueio do servidor para a rodada na hora (insistir só piora). Com o acervo fora do ar
    (sem resposta, ou erro 5xx, depois de todas as tentativas) num mês, a rodada tenta o mês
    seguinte antes de concluir que é o site todo (decisão de 18/12/2026: concluir por um mês só
    travaria a fila num mês com erro só dele, que vai primeiro em toda rodada e nunca contaria
    falha): se o seguinte responde, o erro era do mês, que conta como falha comum; com dois meses
    seguidos assim, a rodada para. Os meses que pararam a rodada, e os seguintes, não contam como
    falha na fila. Passado o `prazo` (rodada automática), nenhum mês novo começa: os que faltam
    ficam sem `baixado` e sem problema (`adiados_pelo_prazo`), e o OCR também respeita o prazo
    (`fazer_ocr_do_acervo`). Sem `com_ocr`, só baixa: quem chama faz o OCR depois (a rodada
    automática faz antes o OCR atrasado de rodadas anteriores). Com `devagar` (rodada automática),
    os pedidos ao S3 e ao site vão no ritmo de download_automatico.py, com uma pausa entre os meses."""
    suspeito: Mes | None = None  # o mês anterior deu acervo fora do ar: é o mês ou o site?
    for i, mes in enumerate(todos):
        if i and acervo_sdoe.passou_do_prazo(prazo):
            log.warning("A rodada chegou ao limite de tempo (%s): %s fica(m) para a próxima rodada.",
                        f"{prazo:%d/%m %H:%M}", ", ".join(m.nome for m in todos[i:]))
            break
        if devagar and i and mes.fonte != FONTE_ACERVO and todos[i - 1].fonte != FONTE_ACERVO:
            _esperar_entre_meses(fila.PAUSA_ENTRE_MESES)
        baixar_mes(cfg, mes, devagar=devagar)
        saida.bloco(log, f"FIM DO DOWNLOAD DE {mes.nome}", chave=mes.nome)
        log.log(logging.ERROR if mes.problema_no_download else logging.INFO, "%s", resumo_do_download(mes))
        if suspeito is not None and not mes.fora_do_ar:
            # O acervo respondeu (com ou sem falha neste mês): o erro do anterior era só dele.
            suspeito.fora_do_ar = False
            saida.aviso(log, "O acervo respondeu em %s, então o erro de %s era só desse mês: ele fica "
                        "pendente e conta como falha.", mes.nome, suspeito.nome)
            suspeito = None
        if mes.fora_do_ar and suspeito is None and todos[i + 1:]:
            suspeito = mes
            log.warning("%s: o acervo não respondeu. Tentando %s para ver se é o site todo ou só esse mês.",
                        mes.nome, todos[i + 1].nome)
            continue
        if mes.interrompe:
            parados = [suspeito, mes] if suspeito is not None and mes.fora_do_ar else [mes]
            for seguinte in todos[i + 1:]:
                seguinte.problema_no_download = f"não baixado: download interrompido {_motivo_da_parada(parados)}"
                seguinte.nao_tentado = True
            if todos[i + 1:]:
                log.error("Download interrompido %s: os meses seguintes (%s) não foram baixados; ficam para a "
                          "próxima rodada.", _motivo_da_parada(parados), ", ".join(m.nome for m in todos[i + 1:]))
            break
    if com_ocr:
        _ocr_dos_meses_do_acervo(cfg, meses_do_acervo_baixados(todos), prazo)


def meses_do_acervo_baixados(todos: list[Mes]) -> list[Mes]:
    """Os meses do acervo para o OCR, também o que falhou no meio: os dias completos ficam prontos."""
    return [m for m in todos if m.fonte == FONTE_ACERVO and m.baixado]


def _motivo_da_parada(parados: list[Mes]) -> str:
    """"por possível bloqueio do servidor em 2020-03" / "pelo acervo fora do ar em 1999-09 e 1999-10"."""
    motivo = "por possível bloqueio do servidor" if parados[-1].bloqueio else "pelo acervo fora do ar"
    return f"{motivo} em {' e '.join(m.nome for m in parados)}"


def adiados_pelo_prazo(todos: list[Mes]) -> list[Mes]:
    """Os meses que nem começaram a baixar porque a rodada chegou ao limite de tempo."""
    return [m for m in todos if not m.baixado and not m.problema_no_download]


def meses_com_ocr_pendente(baixados: list[str], fora: list[str], limite: int) -> list[Mes]:
    """Até `limite` meses do acervo já baixados (fora os de `fora`) com dias sem OCR na pasta, do
    mais antigo para o mais novo. Pasta ilegível conta como pendente (o OCR avisa o motivo)."""
    pendentes = []
    for nome in sorted(baixados):
        mes = Mes(date.fromisoformat(nome + "-01"))
        if nome in fora or mes.fonte != FONTE_ACERVO:
            continue
        try:
            falta = bool(acervo_sdoe.dias_sem_ocr(pasta_do_mes(nome)))
        except OSError:
            falta = True
        if falta:
            pendentes.append(mes)
            if len(pendentes) >= limite:
                break
    return pendentes


def _resultados_para_a_fila(todos: list[Mes]) -> list[fila.Resultado]:
    """Para a fila, `cadernos` do mês do acervo é o número de dias baixados. Mês com possível
    bloqueio ou com o acervo fora do ar, ou não baixado por causa deles, fica de fora: não é falha
    do mês, e ele continua na fila (novo ou pendente) para a próxima rodada."""
    return [fila.Resultado(m.nome, m.problema_no_download,
                           len(m.acervo.dias) if m.acervo is not None else m.cadernos_baixados, m.fonte, m.fim)
            for m in todos if m.baixado and not m.interrompe]


def _anotar_na_fila(cfg: Configuracao, todos: list[Mes]) -> None:
    """O download manual sem falha também conta para a fila do automático (o mês sai dela, ou da
    lista dos que falharam demais; neste caso, avisa na issue do download manual). Problema com o
    arquivo da fila não atrapalha o download."""
    try:
        estado = fila.ler_estado(PASTA_HISTORICO)
        antes = {nome for nome, _ in fila.para_baixar_a_mao(estado)}
        fila.anotar(estado, _resultados_para_a_fila(todos), _hoje(), contar_falhas=False)
        fila.gravar_estado(PASTA_HISTORICO, estado)
    except (fila.ErroFila, OSError) as erro:
        saida.aviso(log, "Fila do download automático não atualizada: %s", erro)
        return
    resolvidos = sorted(nome for nome in antes if estado.get(nome, {}).get("situacao") == fila.BAIXADO)
    if resolvidos:
        log.info("Baixado(s) à mão, fora da lista do download manual: %s.", ", ".join(resolvidos))
        notificacao_github.Notificador(cfg, notificacao_github.MANUAL).download_manual(
            [], resolvidos, fila.para_baixar_a_mao(estado))


def _avisar_download_manual(cfg: Configuracao, estado: dict) -> None:
    """Na rodada automática: os meses que acabaram de sair da fila vão para a issue do download
    manual (uma vez por mês: só os sem "avisado", que passam a ter depois do aviso)."""
    novos = fila.sem_aviso(estado)
    if not novos:
        return
    log.error("Para baixar à mão (o automático desistiu depois de %d falhas): %s. Aviso na issue do download "
              "manual.", fila.LIMITE_DE_TENTATIVAS, ", ".join(nome for nome, _ in novos))
    avisou = notificacao_github.Notificador(cfg, notificacao_github.MANUAL).download_manual(
        novos, [], fila.para_baixar_a_mao(estado))
    if avisou:
        fila.marcar_avisados(estado, [nome for nome, _ in novos])
        fila.gravar_estado(PASTA_HISTORICO, estado)


def _recusar_formato_antigo() -> None:
    antigas = pastas_no_formato_antigo()
    if antigas:
        raise ErroDeUso(
            f"{len(antigas)} pasta(s) de mês no formato antigo em {PASTA_HISTORICO} (ex.: {antigas[0].name}); "
            "rode antes: python -m ferramentas.lote_historico --reorganizar --executar"
        )


def _main_automatico(args: argparse.Namespace) -> int:
    """Toda falha, também a de antes de a rodada começar (.env recusado, pastas no formato antigo,
    fila ilegível), vira "❌" na issue: no Agendador, ninguém vê a tela."""
    try:
        cfg = carregar_configuracao()
    except ErroConfiguracao as erro:
        _configurar_log(configuracao_para_avisar().pasta_logs)
        saida.erro_fatal(log, str(erro))
        notificacao_github.avisar_que_nao_comecou(notificacao_github.DOWNLOAD, f".env com problema: {erro}")
        return 2
    _configurar_log(cfg.pasta_logs)
    notificador = notificacao_github.Notificador(cfg)
    try:
        _recusar_formato_antigo()
        with fila.sem_suspender_o_pc():
            return baixar_automatico(cfg, args.de, args.ate, args.meses, notificador)
    except (captura.ErroCaptura, OSError, fila.ErroFila, ErroDeUso) as erro:
        saida.erro_fatal(log, f"Download automático interrompido: {erro}")
        notificador.terminou(False, [], interrompido=str(erro))  # antes de começar, vira "Não começou"
        return 2
    except KeyboardInterrupt:
        saida.erro_fatal(log, "Interrompido (Ctrl+C). Rode de novo: o manifesto não baixa o que já veio.")
        notificador.terminou(False, [], interrompido="Ctrl+C")
        return 130
    except Exception as erro:  # noqa: BLE001 - qualquer outro erro é um bug: avisa em vez de sair calado
        # Decisão de 23/12/2026: as rodadas de 22/12 19:30 e 23/12 07:30 terminaram sem nenhum
        # comentário na issue: um IndexError (o caderno de 26/07/2001 digitalizado fora de ordem,
        # ver acervo_sdoe.Caderno.fora_de_ordem). Pelo Agendador, o traceback ia para um stderr que
        # ninguém vê, e o vigia não percebe porque a rodada seguinte muda o título. Agora o
        # traceback vai para o logs\pipeline.log e a issue recebe "❌".
        onde = _onde_foi(erro)
        saida.erro_fatal(log, f"Download automático interrompido por um erro inesperado ({type(erro).__name__}: "
                         f"{erro}){onde}. O traceback está abaixo, no log.")
        log.error("%s", traceback.format_exc().rstrip(), extra={"so_arquivo": True})
        notificador.terminou(False, [], interrompido=f"erro inesperado ({type(erro).__name__}: {erro}){onde}; o "
                             "traceback está no logs\\pipeline.log. A próxima rodada tenta de novo")
        return 1


def _onde_foi(erro: BaseException) -> str:
    """" em acervo_sdoe.py:412 (baixar_mes)": a última linha do traceback, só com o nome do arquivo
    (sem a pasta, que é local e não vai para a issue pública)."""
    quadros = traceback.extract_tb(erro.__traceback__)
    if not quadros:
        return ""
    ultimo = quadros[-1]
    return f" em {Path(ultimo.filename).name}:{ultimo.lineno} ({ultimo.name})"


_PREFIXO_DO_MES = re.compile(r"^\d{4}-\d{2} \| ")


def _sem_o_mes(linha: str) -> str:
    """"2004-02 | texto" -> "texto" (o mês que o bloco do log põe na frente do aviso)."""
    return _PREFIXO_DO_MES.sub("", linha, count=1)


def saida_da_rodada(limite: int = 40) -> list[str]:
    """Os avisos e erros da rodada em andamento, sem repetidos (os primeiros `limite`), para a notificação."""
    linhas = list(dict.fromkeys(texto for _, texto in saida.avisos_da_rodada()))
    if len(linhas) > limite:
        linhas = linhas[:limite] + [f"... e mais {len(linhas) - limite} (veja o logs\\pipeline.log)"]
    return linhas


# Avisos do log que a notificação do fim da rodada já traz, em linha própria: não se repetem na
# parte "Avisos e erros" (16 e 17/12/2026: a lista de pendentes aparecia duas vezes).
_JA_NA_NOTIFICACAO = (
    "Pendentes de download (vão primeiro",
    "Os meses com falha vão primeiro",
    "Não começaram (limite de tempo da rodada)",
    "Download interrompido por possível bloqueio do servidor em",
    "Download interrompido pelo acervo fora do ar em",
    "O acervo está fora do ar desde",
)


def avisos_sem_os_resumos(avisos: list[str], nomes: list[str]) -> list[str]:
    """Os avisos sem os resumos dos meses `nomes` ("1999-06: acervo digitalizado, ... | FALHA NO
    DOWNLOAD"): a notificação já traz o resumo final de cada mês, e o do fim do download dele
    (anterior ao OCR, com outra contagem de dias) só confundia."""
    prefixos = tuple(f"{nome}: " for nome in nomes)
    return [a for a in avisos if not _sem_o_mes(a).startswith(prefixos)]


def _baixar_todos(cfg: Configuracao, todos: list[Mes]) -> None:
    """Baixa todos os meses antes de processar qualquer um: um problema no processamento (ou no
    download de um mês) não impede o download dos outros."""
    with saida.rodada(log, "LOTE HISTÓRICO — DOWNLOAD"):
        _baixar_cada_mes(cfg, todos)
        _anotar_na_fila(cfg, todos)
        saida.fechar(log, "RESUMO DO DOWNLOAD")
        for mes in todos:
            log.log(_nivel_do_download(mes), "%s", resumo_do_download(mes))
        if any(m.problema_no_download for m in todos):
            saida.linha_em_branco(log)
            if any(m.interrompe for m in todos):
                log.error("O download foi interrompido (site fora do ar ou possível bloqueio): os meses não "
                          "baixados continuam na fila como estavam, sem contar falha. Espere algumas horas antes "
                          "de rodar de novo; o manifesto não baixa o que já veio.")
            else:
                log.error("Os meses com falha ficaram pendentes de download: o download automático os baixa "
                          "primeiro na próxima rodada (ou rode de novo à mão; o manifesto não baixa o que já veio).")


def fim_da_fila(cfg: Configuracao, hoje: date) -> date:
    """O último mês da fila automática: o mês anterior ao atual (o atual ainda não acabou) ou,
    com a rotina diária ligada, o anterior ao primeiro mês dela, que ela mesma baixa e processa
    (os dois baixando a mesma pasta ao mesmo tempo misturariam o manifesto)."""
    fim = fila.mes_anterior(hoje)
    proximo = ler_proximo_mes() if cfg.rotina_diaria_ativa else None
    if proximo is not None:
        fim = min(fim, fila.mes_anterior(proximo))
    return fim


def baixar_automatico(cfg: Configuracao, de: date | None, ate: date | None, quantidade: int,
                      notificador: notificacao_github.Notificador | None = None) -> int:
    """`--automatico`: baixa os `quantidade` meses mais antigos da fila que ainda faltam (ver
    ferramentas/download_automatico.py). Só download: nada é separado nem gravado na base.
    Levanta ErroDeUso / fila.ErroFila antes de baixar qualquer coisa. Com `notificador`, avisa
    no GitHub o começo e o fim da rodada (a que não começa por outra em andamento só muda o título)."""
    notificador = notificador or notificacao_github.Notificador(replace(cfg, github=None))
    hoje = _hoje()
    # Depois do prazo, nenhum dia novo de OCR começa: a rodada termina sozinha (e avisa no GitHub)
    # antes de o Agendador a matar, e o OCR que faltou segue na próxima.
    prazo = datetime.now() + fila.DURACAO_DA_RODADA
    nomes = [f"{m:%Y-%m}" for m in meses(de or fila.PRIMEIRO_MES, ate or fim_da_fila(cfg, hoje))]
    trava = fila.Trava(PASTA_HISTORICO)
    with trava as livre:
        if not livre:
            log.info("Download automático: outra rodada ainda está baixando (%s, trava em %s). "
                     "Esta não faz nada.", trava.dona, trava.arquivo)
            # Só o título, com a hora: o vigia do GitHub vê que o PC está ligado e rodando.
            notificador.nada_a_fazer("⏳ outra rodada ainda em andamento")
            return 0
        estado = fila.ler_estado(PASTA_HISTORICO)
        # Só os meses sem OCR (2004 em diante); acabados eles, a fila para (fila.da_rodada).
        # Primeiro os que falharam antes (fora da conta), depois até `quantidade` meses novos
        # (do acervo, no máximo fila.MESES_COM_OCR_POR_RODADA).
        candidatos = fila.da_rodada(estado, nomes)
        pendentes = fila.pendentes_de_download(estado, candidatos)
        novos = fila.novos(estado, candidatos, quantidade)
        escolhidos = pendentes + novos
        todos = [Mes(date.fromisoformat(nome + "-01")) for nome in escolhidos]
        with saida.rodada(log, "LOTE HISTÓRICO — DOWNLOAD AUTOMÁTICO"):
            if trava.vencida:
                saida.aviso(log, "Havia uma trava de mais de %s (%s), de uma rodada que não terminou; foi "
                            "desfeita.", fila.TRAVA_VENCIDA, trava.dona)
            log.info("Fila de %s a %s; nesta rodada: %s. Só download: o processamento é manual.",
                     nomes[0], nomes[-1], descrever_rodada(pendentes, novos) or (
                         "nada (acabaram os meses sem OCR: o acervo espera o download dos dias citados)"
                         if fila.acabaram_os_meses_sem_ocr(estado, nomes) else "nada (a fila acabou)"))
            antes = fila.progresso(estado, nomes)
            if todos:
                notificador.comecou(f"Meses desta rodada: {descrever_rodada(pendentes, novos)}\nHistórico: "
                                    f"{len(antes.baixados)} de {antes.total} mês(es) baixados; faltam {len(antes.faltam)}.",
                                    rodada_anterior_morta=trava.dona if trava.vencida else "")
            elif fila.acabaram_os_meses_sem_ocr(estado, nomes):
                _avisar_fim_dos_meses_sem_ocr(notificador, estado, nomes)
            else:
                notificador.nada_a_fazer("✅ nada a baixar")
            _baixar_cada_mes(cfg, todos, prazo, com_ocr=False, devagar=True)  # o OCR vem depois, o atrasado primeiro
            adiados = adiados_pelo_prazo(todos)
            todos = [m for m in todos if m not in adiados]
            if todos:
                estado = fila.ler_estado(PASTA_HISTORICO)  # relido: um --so-baixar manual pode ter anotado algo
                fila.anotar(estado, _resultados_para_a_fila(todos), hoje, contar_falhas=True)
                fila.gravar_estado(PASTA_HISTORICO, estado)
            fora_do_ar = _acompanhar_acervo_fora_do_ar(todos)
            # Com o GitHub do notificador da rodada (desligado nele, desligado aqui também).
            _avisar_download_manual(replace(cfg, github=notificador.github), estado)
            # Primeiro o OCR que ficou pendente em rodadas anteriores (só a pasta, sem baixar de novo),
            # depois o dos meses desta rodada (decisão de 19/12/2026). Antes era o contrário: os 3 meses
            # novos ocupavam quase toda a rodada, o atrasado ficava com umas 2 h, e os meses mais novos
            # ficavam prontos antes dos mais antigos (na rodada de 18/12, 1999-12 a 2000-05 sem OCR).
            anteriores = meses_com_ocr_pendente(fila.progresso(estado, nomes).baixados, escolhidos,
                                                fila.limite_com_ocr(quantidade))
            _ocr_dos_meses_do_acervo(cfg, anteriores, prazo)
            _ocr_dos_meses_do_acervo(cfg, meses_do_acervo_baixados(todos), prazo)
            saida.fechar(log, "RESUMO DO DOWNLOAD AUTOMÁTICO")
            for mes in todos:
                log.log(_nivel_do_download(mes), "%s", resumo_do_download(mes))
            for mes in anteriores:
                log.log(_nivel_do_download(mes), "OCR pendente de rodada anterior: %s", resumo_do_download(mes))
            depois = fila.progresso(estado, nomes)
            _resumo_da_fila(depois, todos + anteriores, fila.da_rodada(estado, nomes), quantidade)
            if adiados:
                log.warning("Não começaram (limite de tempo da rodada): %s; ficam para a próxima rodada.",
                            ", ".join(m.nome for m in adiados))
            if todos or anteriores:
                tentados = [m for m in todos if not m.nao_tentado]
                nao_tentados = [m for m in todos if m.nao_tentado]
                meses_da_rodada = [resumo_do_download(m) for m in tentados] + [
                    f"OCR pendente de rodada anterior: {resumo_do_download(m)}" for m in anteriores]
                avisos = avisos_sem_os_resumos([a for a in saida_da_rodada() if _sem_o_mes(a) not in meses_da_rodada],
                                               [m.nome for m in todos + anteriores])
                avisos = [a for a in avisos if not _sem_o_mes(a).startswith(_JA_NA_NOTIFICACAO)]
                notificador.terminou(
                    not any(m.problema_no_download for m in todos),
                    meses_da_rodada
                    + ([f"Não tentados ({nao_tentados[0].problema_no_download.removeprefix('não baixado: ')}; "
                        f"ficam para a próxima rodada, sem contar falha): {', '.join(m.nome for m in nao_tentados)}"]
                       if nao_tentados else [])
                    + [f"Histórico: {len(depois.baixados)} de {depois.total} mês(es) baixados; "
                       f"faltam {len(depois.faltam)}."]
                    + ([f"Pendentes de download (vão primeiro na próxima rodada): {', '.join(depois.pendentes)}"]
                       if depois.pendentes else [])
                    + ([f"Não começaram (limite de tempo da rodada): {', '.join(m.nome for m in adiados)}"]
                       if adiados else [])
                    + [f"{nome} saiu da fila depois de {fila.LIMITE_DE_TENTATIVAS} falhas ({motivo})"
                       for nome, motivo in depois.desistidos]
                    + (["", "Avisos e erros:"] + avisos if avisos else []),
                    acervo_fora_do_ar=fora_do_ar.desde if fora_do_ar else None,
                    avisar=bool(fora_do_ar and fora_do_ar.avisar),
                )
    return 1 if any(m.problema_no_download for m in todos) else 0


def _acompanhar_acervo_fora_do_ar(todos: list[Mes]) -> fila.ForaDoAr | None:
    """Rodada que parou com o acervo fora do ar: anota (e diz desde quando, e se já é hora de
    avisar). Rodada em que o acervo respondeu: apaga a anotação. Sem nenhum mês do acervo tentado,
    não muda nada."""
    if any(m.fora_do_ar for m in todos):
        fora = fila.anotar_acervo_fora_do_ar(PASTA_HISTORICO)
        log.error("O acervo está fora do ar desde %s: o download dele parou nesta rodada.", f"{fora.desde:%d/%m %H:%M}")
        return fora
    if any(m.baixado and m.fonte == FONTE_ACERVO and not m.interrompe for m in todos):
        if fila.acervo_voltou(PASTA_HISTORICO):
            log.info("O acervo voltou a responder.")
    return None


def descrever_rodada(pendentes: list[str], novos: list[str]) -> str:
    """"pendentes de download primeiro: 1999-04; depois 1999-08, 1999-09, 1999-10"."""
    if not pendentes:
        return ", ".join(novos)
    texto = f"pendentes de download primeiro: {', '.join(pendentes)}"
    return f"{texto}; depois {', '.join(novos)}" if novos else texto


def _avisar_fim_dos_meses_sem_ocr(notificador: notificacao_github.Notificador, estado: dict, nomes: list[str]) -> None:
    """Uma vez (anotado em fila.NOME_FIM_SEM_OCR, só depois de avisar): comentário na issue. Nas
    rodadas seguintes, só o título, com a hora (o vigia do GitHub vê que o PC está rodando)."""
    sem_ocr = [nome for nome in nomes if not fila.com_ocr(nome)]
    log.info("Acabaram os meses sem OCR (%s a %s): a fila parou. Do acervo, só os dias dos atos citados vão "
             "ser baixados, depois da lista (python -m ferramentas.citacoes_antigas).", sem_ocr[0], sem_ocr[-1])
    if fila.fim_sem_ocr_avisado(PASTA_HISTORICO):
        notificador.nada_a_fazer("🏁 meses sem OCR baixados; fila parada")
        return
    a_mao = [nome for nome, _ in fila.para_baixar_a_mao(estado) if nome in sem_ocr]
    if notificador.meses_sem_ocr_acabaram(f"{sem_ocr[0]} a {sem_ocr[-1]}", a_mao):
        fila.anotar_fim_sem_ocr_avisado(PASTA_HISTORICO)


def _resumo_da_fila(p: fila.Progresso, todos: list[Mes], candidatos: list[str],
                    quantidade: int = fila.MESES_POR_RODADA) -> None:
    saida.linha_em_branco(log)
    log.info("Histórico: %d de %d mês(es) baixados; faltam %d.", len(p.baixados), p.total, len(p.faltam))
    log.info("Baixados: %s.", fila.faixas(p.baixados))
    if p.pendentes:
        log.warning("Pendentes de download (vão primeiro na próxima rodada, sem ocupar a vaga dos novos): %s.",
                    ", ".join(p.pendentes))
    # Só os que a fila ainda pega (fila.da_rodada): os do acervo esperam os dias citados.
    da_fila = set(candidatos)
    faltam = [nome for nome in p.faltam if nome in da_fila]
    proximos_novos = fila.dentro_dos_limites([nome for nome in faltam if nome not in p.pendentes],
                                            quantidade)
    if proximos_novos:
        log.info("Próximos da fila: %s.", ", ".join(proximos_novos))
    for nome, motivo in p.desistidos:
        log.error("%s saiu da fila depois de %d falhas (%s). Resolva e baixe à mão: "
                  "python -m ferramentas.lote_historico --de %s --ate %s --so-baixar",
                  nome, fila.LIMITE_DE_TENTATIVAS, motivo, nome, nome)
    if any(m.problema_no_download and m.baixado and not m.interrompe for m in todos):
        log.warning("Os meses com falha vão primeiro na próxima rodada (o manifesto não baixa o que já veio).")
    com_ocr_pendente = [m.nome for m in todos if m.problema_no_ocr and not m.problema_no_download]
    if com_ocr_pendente:
        log.warning("OCR pendente em %s: refeito na próxima rodada, sem baixar de novo (ou à mão, sem rede: "
                    "python -m ferramentas.lote_historico --de %s --ate %s --so-processar).",
                    ", ".join(com_ocr_pendente), com_ocr_pendente[0], com_ocr_pendente[-1])
    if any(not m.problema_no_download and m.fonte != FONTE_ACERVO for m in todos):
        log.info("Para processar (à mão, um mês por vez, em ordem cronológica): python -m "
                 "ferramentas.lote_historico --de AAAA-MM --ate AAAA-MM --so-processar [--executar]")


def duracao_legivel(segundos: float) -> str:
    """"45 s", "12 min 05 s", "2 h 03 min"."""
    total = round(segundos)
    horas, resto = divmod(total, 3600)
    minutos, segs = divmod(resto, 60)
    if horas:
        return f"{horas} h {minutos:02d} min"
    return f"{minutos} min {segs:02d} s" if minutos else f"{segs} s"


def _resumo_final(
    feitos: list[Mes], executado: bool, manter_cadernos: bool, duracao_do_download: float | None = None,
) -> None:
    saida.fechar(log, "RESUMO DO LOTE HISTÓRICO")
    for mes in feitos:
        log.log(logging.ERROR if mes.parada else logging.INFO, "%s", resumo_do_mes(mes, executado))
    if duracao_do_download is not None:
        # A "Duração" do fim é só a do processamento; o download (com o OCR dos meses do acervo,
        # que roda nessa fase) teve a rodada dele, acima.
        saida.linha_em_branco(log)
        com_acervo = any(m.fonte == FONTE_ACERVO for m in feitos)
        log.info("Tempo do download%s: %s (ver RESUMO DO DOWNLOAD, acima). A duração abaixo é só a do processamento.",
                 " e do OCR do acervo" if com_acervo else "", duracao_legivel(duracao_do_download))
    conferir = sum((m.resumo_gravacao.situacoes["CONFERIR DUPLICATA"] if m.resumo_gravacao else 0) for m in feitos)
    if conferir and executado:
        saida.linha_em_branco(log)
        log.warning("%d decreto(s) foram para 'conferir duplicata': rode python main.py --conferir", conferir)
        if not manter_cadernos:
            log.info("Os cadernos deles ficaram guardados; depois do --conferir, apague-os com "
                     "python main.py --limpar-cadernos dados\\historico\\AAAA\\AAAA-MM --simular (e sem --simular).")
    do_acervo = [m for m in feitos if m.acervo is not None and m.acervo.dias]
    if do_acervo:
        saida.linha_em_branco(log)
        log.info("Meses do acervo digitalizado (%s): o PDF pesquisável e o .txt de cada dia estão em "
                 "dados\\historico\\AAAA\\AAAA-MM. Os CNPJs e CACEPEs dos decretos foram conferidos pelo dígito "
                 "verificador: confira os que ficaram para revisar, um por um, com python -m ferramentas.conferir_acervo "
                 "(o resultado também vai para o conferencia.csv da pasta). Os outros números do "
                 "OCR (NBM, quantidades) não têm como ser conferidos assim: confira na imagem antes de levar um "
                 "decreto para a base.", ", ".join(m.nome for m in do_acervo))
    if feitos and feitos[-1].parada:
        saida.linha_em_branco(log)
        log.error("Parou em %s. Resolva e rode de novo a partir de --de %s.", feitos[-1].nome, feitos[-1].nome)


if __name__ == "__main__":
    sys.exit(main())
