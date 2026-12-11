"""Ferramenta auxiliar: a rotina diária, que o Agendador de Tarefas do Windows roda às 22h dos
dias de publicação do Diário (terça a sábado), para a base ficar em dia sem rodar nada no terminal.

Em que etapa entra: todas (1 a 5) e a limpeza dos cadernos, depois de o histórico estar em dia
(o `lote_historico` levou a base até o mês anterior a `--iniciar`). Cada execução faz, para o
mês em andamento (e para o anterior, se ele ainda não foi encerrado), o mesmo que o
`lote_historico --executar` faz com um mês (`rodar_mes`):

    1. baixa os cadernos do início do mês até hoje em dados/historico/AAAA/AAAA-MM (o
       manifesto não baixa de novo o que já veio, e consulta outra vez os dias sem edição:
       uma Extra que saiu depois das 22h entra na noite seguinte);
    2. --separar --comparar, --separar --gravar, simulação e lote de verdade, parando
       antes de gravar na base ao primeiro sinal de problema (os mesmos do lote histórico);
    3. só depois de o mês acabar: a limpeza dos cadernos processados.

Rodar o mês de novo não grava nada duas vezes: o que já foi gravado está no registro de
publicações ("já registrado"). O que vai para "conferir duplicata" não para a rotina e fica
para o `python main.py --conferir`, como no lote histórico.

Recebe: o .env (PASTA_DBF...) e o estado em `dados/rotina_diaria.json` (o primeiro mês
ainda não encerrado). Devolve: código 0 (tudo em dia), 1 (parou num mês: nada mais foi
gravado depois do problema), 2 (erro de uso, de configuração ou rotina já em andamento).

Saída: o `logs/pipeline.log` de sempre, com os blocos de cada etapa; um resumo de poucas linhas
por execução em `logs/rotina_diaria.log`; e, no Windows, uma notificação na tela que abre esse
resumo ao ser clicada.

Decisões (11/12/2026):
  - às 22h do dia da publicação (o Diário sai de manhã); com o PC desligado nesse horário, o
    Agendador roda assim que ele ligar, e a execução recupera os dias que faltaram;
  - grava na base como o `lote_historico --executar`; a conferência continua manual;
  - o mês é encerrado (limpeza dos cadernos e estado avançado) na primeira execução depois
    do último dia dele, sem problema;
  - a rotina não começa sozinha: `--iniciar AAAA-MM` diz qual é o primeiro mês dela, depois
    de o histórico estar em dia; um mês só é processado depois do anterior estar encerrado.

Uso (da raiz do repositório):
    python -m ferramentas.rotina_diaria --iniciar 2027-01   # uma vez: primeiro mês da rotina
    python -m ferramentas.rotina_diaria --situacao          # mostra o estado (só lê)
    python -m ferramentas.rotina_diaria                     # o que o Agendador roda
Para agendar: ferramentas/agendar_rotina.ps1 (docs/uso.md, "Rotina diária").
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from dbf_cepe import captura, saida
from dbf_cepe.config import Configuracao, ErroConfiguracao, carregar_configuracao
from dbf_cepe.pipeline import limpeza as limpeza_dos_cadernos
from dbf_cepe.pipeline.duplicidade import PastaDbfIndisponivel
from dbf_cepe.pipeline.lote import listar_pdfs
from dbf_cepe.pipeline.registro import ErroRegistro

from ferramentas import lote_historico as lh

log = logging.getLogger("pipeline")

ARQUIVO_ESTADO = Path("dados/rotina_diaria.json")
ARQUIVO_TRAVA = Path("dados/rotina_diaria.lock")
NOME_RESUMO = "rotina_diaria.log"
# Trava mais velha que isto é de uma execução que morreu sem apagá-la (PC desligado no meio).
TRAVA_ABANDONADA_S = 12 * 3600
# Terça a sábado (date.weekday(): segunda = 0): dias com Diário.
DIAS_DE_PUBLICACAO = (1, 2, 3, 4, 5)
TITULO_NOTIFICACAO = "Rotina DBF/CEPE"


class ErroDeUso(Exception):
    pass


# ----------------------------------------------------------------------------
# Estado: o primeiro mês ainda não encerrado
# ----------------------------------------------------------------------------


def ler_estado(caminho: Path | None = None) -> date | None:
    """O primeiro mês ainda não encerrado; None se a rotina não foi iniciada."""
    caminho = caminho or ARQUIVO_ESTADO
    if not caminho.exists():
        return None
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        return date.fromisoformat(dados["proximo_mes"] + "-01")
    except (OSError, ValueError, KeyError, TypeError) as erro:
        raise ErroDeUso(f"estado da rotina ilegível em {caminho}: {erro}") from erro


def gravar_estado(proximo_mes: date, caminho: Path | None = None) -> None:
    """Grava de forma atômica (arquivo temporário e troca)."""
    caminho = caminho or ARQUIVO_ESTADO
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(".json.tmp")
    temporario.write_text(
        json.dumps({"proximo_mes": f"{proximo_mes:%Y-%m}", "atualizado_em": datetime.now().isoformat(timespec="seconds")},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporario, caminho)


def mes_seguinte(inicio: date) -> date:
    return date(inicio.year + inicio.month // 12, inicio.month % 12 + 1, 1)


# ----------------------------------------------------------------------------
# Trava: uma execução por vez
# ----------------------------------------------------------------------------


class Trava:
    """Arquivo criado com exclusividade; impede duas execuções ao mesmo tempo (o Agendador e
    alguém no terminal, por exemplo). Trava velha (execução interrompida) é substituída."""

    def __init__(self, caminho: Path | None = None, agora: float | None = None) -> None:
        self.caminho = caminho or ARQUIVO_TRAVA
        self.agora = agora

    def __enter__(self) -> "Trava":
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._criar()
        except FileExistsError:
            idade = (self.agora or time.time()) - self.caminho.stat().st_mtime
            if idade < TRAVA_ABANDONADA_S:
                raise ErroDeUso(
                    f"outra execução da rotina está em andamento ({self.caminho} existe). Se nenhuma "
                    "está rodando (o PC desligou no meio), apague o arquivo e rode de novo"
                )
            self.caminho.unlink()
            self._criar()
        return self

    def _criar(self) -> None:
        with open(self.caminho, "x", encoding="utf-8") as arquivo:
            arquivo.write(f"{os.getpid()} {datetime.now().isoformat(timespec='seconds')}\n")

    def __exit__(self, *_: object) -> None:
        self.caminho.unlink(missing_ok=True)


# ----------------------------------------------------------------------------
# Execução
# ----------------------------------------------------------------------------


@dataclass
class Execucao:
    hoje: date
    meses: list[lh.Mes] = field(default_factory=list)
    encerrados: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    erro: str = ""  # erro que impediu a execução (configuração, base inacessível...)

    @property
    def parada(self) -> str:
        return self.meses[-1].parada if self.meses and self.meses[-1].parada else ""

    @property
    def conferir(self) -> int:
        return sum(m.resumo_gravacao.situacoes["CONFERIR DUPLICATA"] for m in self.meses if m.resumo_gravacao)

    @property
    def gravados(self) -> int:
        return sum(m.lote[lh.Destino.CONCLUIDO] for m in self.meses)

    @property
    def codigo(self) -> int:
        return 2 if self.erro else 1 if self.parada else 0


def caderno_do_dia_encontrado(pasta: Path, dia: date) -> bool:
    """Algum caderno do dia no manifesto da pasta do mês."""
    try:
        nomes = captura.ler_manifesto(pasta)
    except captura.ErroCaptura:
        return False
    return any(nome.startswith(f"{dia:%Y%m%d}_") for nome in nomes)


def rodar(cfg: Configuracao, primeiro_mes: date, hoje: date, caminho_estado: Path | None = None) -> Execucao:
    """Roda do `primeiro_mes` (o primeiro ainda não encerrado) até o mês de hoje, em ordem,
    parando no primeiro mês com problema. Encerra (avança o estado) cada mês que já acabou."""
    execucao = Execucao(hoje)
    if primeiro_mes > hoje.replace(day=1):
        execucao.avisos.append(f"a rotina começa em {primeiro_mes:%Y-%m}; nada a fazer antes disso")
        return execucao
    for inicio in lh.meses(primeiro_mes, hoje):
        acabou = lh.Mes(inicio).fim < hoje
        mes = lh.rodar_mes(
            cfg, lh.Mes(inicio, ate=hoje), executar_de_verdade=True, limpar=acabou, exigir_cadernos=acabou
        )
        execucao.meses.append(mes)
        saida.bloco(log, f"FIM DO MÊS {mes.nome}", chave=mes.nome)
        log.log(logging.ERROR if mes.parada else logging.INFO, "%s", lh.resumo_do_mes(mes))
        if mes.parada:
            break
        if acabou:
            gravar_estado(mes_seguinte(inicio), caminho_estado)
            execucao.encerrados.append(mes.nome)
    if not execucao.parada and hoje.weekday() in DIAS_DE_PUBLICACAO:
        if not caderno_do_dia_encontrado(lh.pasta_do_mes(f"{hoje:%Y-%m}"), hoje):
            execucao.avisos.append(
                f"nenhum caderno de hoje ({hoje:%d/%m}): feriado, ou o site ainda não publicou "
                "(entra na próxima execução)"
            )
    return execucao


# ----------------------------------------------------------------------------
# Resumo e notificação
# ----------------------------------------------------------------------------


def linhas_do_resumo(execucao: Execucao) -> list[str]:
    if execucao.erro:
        estado = "ERRO"
    elif execucao.parada:
        estado = "PAROU"
    else:
        estado = "OK"
    linhas = [f"{datetime.now():%Y-%m-%d %H:%M:%S} | {estado}"]
    if execucao.erro:
        linhas.append(f"  erro: {execucao.erro}")
    linhas += [f"  {lh.resumo_do_mes(mes)}" for mes in execucao.meses]
    linhas += [f"  mês encerrado: {nome} (cadernos processados apagados)" for nome in execucao.encerrados]
    linhas += [f"  aviso: {aviso}" for aviso in execucao.avisos]
    if execucao.conferir:
        linhas.append(f"  {execucao.conferir} decreto(s) em 'conferir duplicata': rode python main.py --conferir")
    if execucao.parada:
        linhas.append(f"  resolva o problema de {execucao.meses[-1].nome} (detalhes no pipeline.log); "
                      "a próxima execução tenta de novo")
    return linhas


def texto_da_notificacao(execucao: Execucao) -> tuple[str, str]:
    """(título, texto) curtos para a notificação."""
    if execucao.erro:
        return f"{TITULO_NOTIFICACAO}: erro", execucao.erro
    if execucao.parada:
        return f"{TITULO_NOTIFICACAO}: parou em {execucao.meses[-1].nome}", execucao.parada
    partes = [f"{execucao.gravados} gravado(s) na base"]
    if execucao.conferir:
        partes.append(f"{execucao.conferir} para --conferir")
    partes += execucao.avisos
    return f"{TITULO_NOTIFICACAO}: ok", "; ".join(partes)


def gravar_resumo(pasta_logs: Path, linhas: list[str]) -> Path:
    pasta_logs.mkdir(parents=True, exist_ok=True)
    caminho = pasta_logs / NOME_RESUMO
    with open(caminho, "a", encoding="utf-8") as arquivo:
        arquivo.write("\n".join(linhas) + "\n\n")
    return caminho


# Aplicativo que "assina" a notificação: o próprio Windows PowerShell, que já vem registrado
# (sem módulo extra, como o BurntToast).
_APP_DA_NOTIFICACAO = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
_SCRIPT_NOTIFICACAO = (
    "$ErrorActionPreference = 'Stop'; "
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] "
    "| Out-Null; "
    "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null; "
    "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; $xml.LoadXml($env:NOTIFICACAO_XML); "
    "$aviso = [Windows.UI.Notifications.ToastNotification]::new($xml); "
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:NOTIFICACAO_APP).Show($aviso)"
)


def xml_da_notificacao(titulo: str, texto: str, abrir: Path | None = None) -> str:
    """Toast do Windows; clicado, abre `abrir` (o resumo) no programa padrão."""
    lancar = f" activationType=\"protocol\" launch={quoteattr(abrir.resolve().as_uri())}" if abrir else ""
    return (
        f"<toast{lancar}><visual><binding template=\"ToastGeneric\">"
        f"<text>{escape(titulo)}</text><text>{escape(texto[:250])}</text>"
        "</binding></visual></toast>"
    )


def notificar(
    titulo: str,
    texto: str,
    abrir: Path | None = None,
    *,
    executar=subprocess.run,
    plataforma: str | None = None,
) -> bool:
    """Mostra a notificação no Windows. Falha (ou outro sistema) vira aviso no log, nunca erro:
    o resumo continua no arquivo."""
    if (plataforma or sys.platform) != "win32":
        log.info("Notificação na tela só no Windows; o resumo está em %s.", abrir)
        return False
    try:
        resultado = executar(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT_NOTIFICACAO],
            capture_output=True, text=True, errors="replace", timeout=30, check=False,
            env={**os.environ, "NOTIFICACAO_XML": xml_da_notificacao(titulo, texto, abrir),
                 "NOTIFICACAO_APP": _APP_DA_NOTIFICACAO},
        )
    except (OSError, subprocess.SubprocessError) as erro:
        log.warning("Não foi possível mostrar a notificação (%s).", erro)
        return False
    if resultado.returncode != 0:
        log.warning("O PowerShell falhou ao mostrar a notificação (código %s): %s",
                    resultado.returncode, (resultado.stderr or "").strip()[:300])
        return False
    return True


# ----------------------------------------------------------------------------
# Linha de comando
# ----------------------------------------------------------------------------


def _preparar(cfg: Configuracao) -> None:
    """As mesmas recusas do lote histórico, antes de tocar em qualquer coisa."""
    if cfg.pasta_dbf is None:
        raise ErroConfiguracao("PASTA_DBF não está definida no .env")
    antigas = lh.pastas_no_formato_antigo()
    if antigas:
        raise ErroDeUso(
            f"{len(antigas)} pasta(s) de mês no formato antigo em {lh.PASTA_HISTORICO}; "
            "rode antes: python -m ferramentas.lote_historico --reorganizar --executar"
        )
    sobra = listar_pdfs(cfg.pasta_temp)
    if sobra:
        raise ErroDeUso(
            f"{cfg.pasta_temp} tem {len(sobra)} PDF(s) de uma rodada anterior; rode o lote "
            "(python main.py) ou esvazie a pasta antes"
        )


def _rodar_com_log(cfg: Configuracao, primeiro_mes: date, hoje: date, execucao: Execucao) -> None:
    with saida.rodada(log, "ROTINA DIÁRIA"):
        log.info("Hoje %s; de %s ao mês de hoje; GRAVANDO NA BASE %s.",
                 f"{hoje:%d/%m/%Y}", f"{primeiro_mes:%Y-%m}", cfg.pasta_dbf)
        resultado = rodar(cfg, primeiro_mes, hoje)
        execucao.meses, execucao.encerrados, execucao.avisos = resultado.meses, resultado.encerrados, resultado.avisos
        saida.fechar(log, "RESUMO DA ROTINA DIÁRIA")
        for linha in linhas_do_resumo(execucao)[1:]:
            log.log(logging.ERROR if execucao.parada else logging.INFO, "%s", linha.strip())


def main(argv: list[str] | None = None, hoje: date | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--iniciar", type=lh._mes_iso, metavar="AAAA-MM",
                        help="primeiro mês da rotina (o histórico já está na base até o mês anterior)")
    parser.add_argument("--situacao", action="store_true", help="mostra o estado da rotina (só lê)")
    parser.add_argument("--sem-notificacao", action="store_true", help="não mostra a notificação na tela")
    args = parser.parse_args(argv)
    hoje = hoje or date.today()

    if args.iniciar or args.situacao:
        if args.iniciar and args.situacao:
            parser.error("use --iniciar ou --situacao, não os dois")
        try:
            atual = ler_estado()
        except ErroDeUso as erro:
            saida.imprimir_erro(str(erro))
            return 2
        if args.situacao:
            if atual is None:
                print("Rotina não iniciada: rode python -m ferramentas.rotina_diaria --iniciar AAAA-MM")
            else:
                print(f"Primeiro mês ainda não encerrado: {atual:%Y-%m} (a próxima execução roda de "
                      f"{atual:%Y-%m} a {hoje:%Y-%m}).")
            return 0
        if args.iniciar > mes_seguinte(hoje.replace(day=1)):
            saida.imprimir_erro(f"--iniciar {args.iniciar:%Y-%m} está longe demais no futuro (no máximo o mês que vem)")
            return 2
        if atual is not None and atual != args.iniciar:
            print(f"A rotina estava em {atual:%Y-%m}; passa a começar em {args.iniciar:%Y-%m}.")
        gravar_estado(args.iniciar)
        print(f"Rotina iniciada: a próxima execução roda de {args.iniciar:%Y-%m} até o mês de hoje. "
              "O histórico até o mês anterior já deve estar na base.")
        return 0

    execucao = Execucao(hoje)
    cfg: Configuracao | None = None
    try:
        primeiro_mes = ler_estado()
        if primeiro_mes is None:
            raise ErroDeUso("rotina não iniciada: rode python -m ferramentas.rotina_diaria --iniciar AAAA-MM "
                            "depois de o histórico estar em dia")
        cfg = carregar_configuracao()
        lh._configurar_log(cfg.pasta_logs)
        with Trava():
            _preparar(cfg)
            _rodar_com_log(cfg, primeiro_mes, hoje, execucao)
    except (ErroDeUso, ErroConfiguracao, ErroRegistro, PastaDbfIndisponivel, captura.ErroCaptura,
            limpeza_dos_cadernos.ErroLimpeza, OSError) as erro:
        execucao.erro = str(erro)
        saida.erro_fatal(log, execucao.erro)
    except KeyboardInterrupt:
        saida.erro_fatal(log, "Interrompido (Ctrl+C). O mês em andamento pode ter PDFs em dados/pendentes.")
        return 130

    pasta_logs = cfg.pasta_logs if cfg else Path("logs")
    try:
        resumo = gravar_resumo(pasta_logs, linhas_do_resumo(execucao))
    except OSError as erro:
        saida.imprimir_erro(f"não foi possível gravar o resumo em {pasta_logs}: {erro}")
        resumo = None
    if not args.sem_notificacao:
        notificar(*texto_da_notificacao(execucao), abrir=resumo)
    return execucao.codigo


if __name__ == "__main__":
    sys.exit(main())
