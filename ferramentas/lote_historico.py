"""Ferramenta auxiliar: roda o lote histórico de vários meses, baixando primeiro todos os meses
e depois processando um mês por vez, parando o processamento no primeiro sinal de problema.

Download e processamento são fases separadas: um problema no processamento (ou no download de
um mês) não impede o download dos outros meses. As fases também rodam sozinhas:
  --so-baixar     só baixa; segue para o próximo mês mesmo com falha (lista as falhas no fim);
  --so-processar  só processa os cadernos que já estão nas pastas dos meses (não usa a rede).

Faz o mesmo que o passo a passo de docs/uso.md ("Lote histórico"):

    1. baixa os cadernos de todos os meses em dados/historico/AAAA/AAAA-MM. A fonte sai do mês,
       sem opção: os PDFs do S3 de 01/2004 a 05/2026, o site atual depois. Antes de 2004 não há
       PDF: o mês vem do acervo digitalizado (páginas escaneadas + OCR, ferramentas/acervo_sdoe.py),
       e o download e o OCR dele andam juntos nesta fase (também com --so-baixar). O mês do
       acervo fica só nisso, sem gravar nada na base: os passos 2 a 6 não valem para ele, e com
       --so-processar ele não tem o que processar;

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
Sai com código 0 se todos os meses terminaram, 1 se parou num mês (com --so-baixar: se algum
mês teve falha no download), 2 em erro de uso.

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
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path

from dbf_cepe import captura, saida
from ferramentas import acervo_sdoe
from dbf_cepe.cli import _configurar_log, capturar
from dbf_cepe.config import Configuracao, ErroConfiguracao, carregar_configuracao
from dbf_cepe.pipeline import limpeza as limpeza_dos_cadernos
from dbf_cepe.pipeline.lote import Destino, executar, listar_pdfs
from dbf_cepe.pipeline.registro import ErroRegistro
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
    parada: str = ""  # motivo da parada do processamento; vazio = mês concluído
    acervo: acervo_sdoe.ResultadoDoMes | None = None  # só nos meses do acervo digitalizado
    ate: date | None = None  # último dia a baixar (rotina diária: hoje); None = o fim do mês
    nota: str = ""  # observação que não para a sequência (rotina diária: mês ainda sem caderno)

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


def meses(de: date, ate: date) -> list[date]:
    if ate < de:
        raise ErroDeUso("--ate é anterior a --de")
    lista, atual = [], de.replace(day=1)
    while atual <= ate:
        lista.append(atual)
        atual = (atual.replace(day=28) + timedelta(days=4)).replace(day=1)
    return lista


def _mes_iso(texto: str) -> date:
    try:
        return date.fromisoformat(texto + "-01")
    except ValueError:
        raise argparse.ArgumentTypeError(f"mês inválido: {texto!r} (use AAAA-MM)")


def motivos_de_parada_na_separacao(resumo: ResumoRelatorio) -> list[str]:
    motivos = [f"decreto da DBF reprovado no critério de leitura: {r}" for r in resumo.reprovados_dbf]
    motivos += [f"edital da DBF com número repetido na base em outra série, a conferir: {r}"
                for r in resumo.series_a_conferir]
    for nome, comparado in resumo.comparacoes:
        # Base lida por OCR: a similaridade é com o texto cru do OCR (cai com o ruído: 87,56% no
        # Decreto 38015 de 2012, confiança média 88, com uma só diferença real). Ali quem decide
        # são as diferenças que o OCR não explica, e com alguma o decreto vai para conferir.
        if comparado.por_ocr:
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


def baixar_mes(cfg: Configuracao, mes: Mes, exigir_cadernos: bool = True) -> Mes:
    """Só o download do mês (até `mes.ultimo_dia`), na pasta do mês. Problema no download fica em
    `mes.problema_no_download` (vazio = ok); nunca depende do processamento. `exigir_cadernos=False`
    (rotina diária, mês em andamento): mês ainda sem caderno não é problema, só fica em `mes.nota`."""
    pasta = pasta_do_mes(mes.nome)
    saida.linha_em_branco(log)
    log.info(saida.titulo(f"DOWNLOAD DO MÊS {mes.nome} (fonte {mes.fonte})", "="),
             extra={"estrutura": True, "chave": mes.nome})
    if mes.fonte == FONTE_ACERVO:
        return baixar_mes_do_acervo(cfg, mes, pasta)
    downloads = capturar(replace(cfg, pasta_cadernos=pasta), mes.inicio, mes.ultimo_dia, False, mes.fonte)
    mes.cadernos_baixados = downloads[captura.StatusDownload.BAIXADO] + downloads[captura.StatusDownload.JA_BAIXADO]
    if downloads[captura.StatusDownload.FALHA] or downloads[captura.StatusDownload.SEM_CONEXAO]:
        mes.problema_no_download = "download com falha ou sem conexão (rode de novo; o manifesto não baixa o que já veio)"
    elif not mes.cadernos_baixados:
        if exigir_cadernos:
            mes.problema_no_download = "nenhum caderno no mês: confira a rede, o proxy e a fonte"
        else:
            mes.nota = f"nenhum caderno de {mes.inicio:%d/%m} a {mes.ultimo_dia:%d/%m}"
    mes.baixado = True
    return mes


def cadernos_na_pasta(pasta: Path) -> int:
    return sum(1 for p in pasta.glob("*.pdf") if p.is_file()) if pasta.is_dir() else 0


def processar_mes(cfg: Configuracao, mes: Mes, executar_de_verdade: bool, limpar: bool = True) -> Mes:
    """Separação, gravação em pendentes, simulação, lote e limpeza do mês, com os cadernos que
    já estão na pasta do mês (não baixa nada). Para no primeiro sinal de problema."""
    pasta = pasta_do_mes(mes.nome)
    saida.linha_em_branco(log)
    log.info(saida.titulo(f"MÊS {mes.nome} (fonte {mes.fonte})", "="), extra={"estrutura": True, "chave": mes.nome})
    if mes.fonte == FONTE_ACERVO:
        return processar_mes_do_acervo(mes)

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

    mes.resumo_separacao = relatorio_dos_cadernos(cfg, pasta, comparar=True)
    motivos = motivos_de_parada_na_separacao(mes.resumo_separacao)
    if motivos:
        mes.parada = "; ".join(motivos)
        return mes

    mes.resumo_gravacao = relatorio_dos_cadernos(cfg, pasta, gravar=True)
    if mes.resumo_gravacao.falhas:
        mes.parada = f"{mes.resumo_gravacao.falhas} decreto(s) não puderam ser gravados em pendentes"
        _esvaziar_pendentes(cfg)
        return mes

    simulacao = executar(cfg, simular=True)
    motivos = motivos_de_parada_no_lote(simulacao)
    if motivos:
        mes.parada = "; ".join(motivos)
        _esvaziar_pendentes(cfg)
        return mes
    if executar_de_verdade:
        mes.lote = executar(cfg)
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
    Executivo de cada dia e faz o OCR (PDF pesquisável, .txt e conferência dos CNPJs/CACEPEs por
    dia e o conferencia.csv, em `pasta`). O OCR anda junto com o download (acervo_sdoe.processar_mes)
    e precisa da rede para achar os dias, por isso fica nesta fase. Nada vai para a base, com ou sem
    --executar: o OCR dessas páginas troca dígitos (CNPJ, NBM, quantidades) e o layout não passa
    pelo separador. O resumo mostra os decretos achados, para conferência na imagem."""
    log.info("Mês sem PDF no site: páginas escaneadas do acervo digitalizado, com OCR. Nada deste mês "
             "vai para a base; os decretos achados são para conferir na imagem.")
    mes.baixado = True
    try:
        mes.acervo = acervo_sdoe.processar_mes(
            acervo_sdoe.abrir_acervo(cfg), mes.nome, pasta, cfg_ocr=cfg.ocr, registro=log)
    except (acervo_sdoe.ErroAcervo, OSError) as erro:
        mes.problema_no_download = f"acervo digitalizado: {erro}"
        return mes
    for aviso in mes.acervo.avisos:
        saida.aviso(log, "%s", aviso)
    if not mes.acervo.dias:
        mes.problema_no_download = "o acervo digitalizado não tem o Poder Executivo neste mês"
    return mes


def processar_mes_do_acervo(mes: Mes) -> Mes:
    """O mês do acervo não tem processamento: tudo (download e OCR) é feito na fase de download.
    Com --so-processar, só avisa."""
    if mes.problema_no_download:
        mes.parada = mes.problema_no_download
    elif not mes.baixado:
        log.info("Mês do acervo digitalizado: o download e o OCR rodam na fase de download (sem "
                 "--so-processar); nada a processar.")
    return mes


def rodar_mes(
    cfg: Configuracao, mes: Mes, executar_de_verdade: bool, limpar: bool = True, exigir_cadernos: bool = True
) -> Mes:
    """Download e processamento de um mês, em sequência (`exigir_cadernos`: ver `baixar_mes`)."""
    return processar_mes(cfg, baixar_mes(cfg, mes, exigir_cadernos), executar_de_verdade, limpar)


def _resumo_do_acervo(mes: Mes) -> str:
    a = mes.acervo or acervo_sdoe.ResultadoDoMes()
    return (f"{mes.nome}: acervo digitalizado, {len(a.dias)} dia(s), {a.paginas} página(s) "
            f"({a.baixadas} baixada(s) agora), {a.total_de_decretos} decreto(s) achados pelo OCR, "
            f"CNPJ/CACEPE {a.conferidos} confere(m) e {a.corrigidos} corrigido(s), {a.a_revisar} a revisar, "
            f"nada vai para a base")


def resumo_do_download(mes: Mes) -> str:
    estado = f"FALHA NO DOWNLOAD: {mes.problema_no_download}" if mes.problema_no_download else "ok"
    if mes.fonte == FONTE_ACERVO:
        return f"{_resumo_do_acervo(mes)} | {estado}"
    return f"{mes.nome}: {mes.cadernos_baixados} caderno(s) | {estado}"


def resumo_do_mes(mes: Mes, executado: bool = True) -> str:
    if mes.fonte == FONTE_ACERVO:
        if mes.acervo is None and not mes.parada:
            return f"{mes.nome}: acervo digitalizado, nada a processar (o OCR roda no download) | ok"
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
    etapa = parser.add_mutually_exclusive_group()
    etapa.add_argument("--so-baixar", action="store_true",
                       help="só baixa os cadernos dos meses; não separa, não roda o lote e não para num mês "
                       "com problema (segue para o próximo)")
    etapa.add_argument("--so-processar", action="store_true",
                       help="só processa os cadernos que já estão nas pastas dos meses; não baixa nada")
    args = parser.parse_args(argv)
    if args.so_baixar and (args.executar or args.manter_cadernos):
        parser.error("--so-baixar não grava na base: não se combina com --executar nem --manter-cadernos")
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
    if args.de is None or args.ate is None:
        parser.error("informe --de e --ate (ou use --reorganizar)")
    try:
        antigas = pastas_no_formato_antigo()
        if antigas:
            raise ErroDeUso(
                f"{len(antigas)} pasta(s) de mês no formato antigo em {PASTA_HISTORICO} (ex.: {antigas[0].name}); "
                "rode antes: python -m ferramentas.lote_historico --reorganizar --executar"
            )
        lista = meses(args.de, args.ate)
        ler_proximo_mes()  # ilegível: recusa antes de começar, não depois de gravar um mês
        cfg = carregar_configuracao()
        _configurar_log(cfg.pasta_logs)
        impedimento = "" if args.so_baixar else impedimento_para_processar(cfg)
        if impedimento and args.so_processar:
            raise ErroDeUso(impedimento)
    except (ErroDeUso, ErroConfiguracao) as erro:
        saida.imprimir_erro(str(erro))
        return 2
    todos = [Mes(inicio) for inicio in lista]
    feitos: list[Mes] = []
    try:
        if not args.so_processar:
            _baixar_todos(cfg, todos)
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
                processar_mes(cfg, mes, args.executar, limpar=not args.manter_cadernos)
                feitos.append(mes)
                if args.executar and not mes.parada and mes.fonte != FONTE_ACERVO and mes.fim < date.today():
                    anotar_mes_concluido(mes.inicio)  # a rotina diária começa no mês seguinte
                saida.bloco(log, f"FIM DO MÊS {mes.nome}", chave=mes.nome)
                log.log(logging.ERROR if mes.parada else logging.INFO, "%s", resumo_do_mes(mes, args.executar))
                if mes.parada:
                    break
            _resumo_final(feitos, args.executar, args.manter_cadernos)
    except (ErroRegistro, ErroConfiguracao, captura.ErroCaptura, limpeza_dos_cadernos.ErroLimpeza) as erro:
        saida.erro_fatal(log, str(erro))
        return 2
    except KeyboardInterrupt:
        saida.erro_fatal(log, "Interrompido (Ctrl+C). O mês em andamento pode ter PDFs em dados/pendentes.")
        return 130
    return 1 if feitos and feitos[-1].parada else 0


def _baixar_todos(cfg: Configuracao, todos: list[Mes]) -> None:
    """Baixa todos os meses antes de processar qualquer um: um problema no processamento (ou no
    download de um mês) não impede o download dos outros."""
    with saida.rodada(log, "LOTE HISTÓRICO — DOWNLOAD"):
        for mes in todos:
            baixar_mes(cfg, mes)
            saida.bloco(log, f"FIM DO DOWNLOAD DE {mes.nome}", chave=mes.nome)
            log.log(logging.ERROR if mes.problema_no_download else logging.INFO, "%s", resumo_do_download(mes))
        saida.fechar(log, "RESUMO DO DOWNLOAD")
        for mes in todos:
            log.log(logging.ERROR if mes.problema_no_download else logging.INFO, "%s", resumo_do_download(mes))
        if any(m.problema_no_download for m in todos):
            saida.linha_em_branco(log)
            log.error("Rode o download de novo para os meses com falha (o manifesto não baixa o que já veio).")


def _resumo_final(feitos: list[Mes], executado: bool, manter_cadernos: bool) -> None:
    saida.fechar(log, "RESUMO DO LOTE HISTÓRICO")
    for mes in feitos:
        log.log(logging.ERROR if mes.parada else logging.INFO, "%s", resumo_do_mes(mes, executado))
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
                 "verificador: veja o conferencia.csv da pasta (coluna situacao = revisar). Os outros números do "
                 "OCR (NBM, quantidades) não têm como ser conferidos assim: confira na imagem antes de levar um "
                 "decreto para a base.", ", ".join(m.nome for m in do_acervo))
    if feitos and feitos[-1].parada:
        saida.linha_em_branco(log)
        log.error("Parou em %s. Resolva e rode de novo a partir de --de %s.", feitos[-1].nome, feitos[-1].nome)


if __name__ == "__main__":
    sys.exit(main())
