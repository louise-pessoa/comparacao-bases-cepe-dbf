"""Ferramenta auxiliar: a rotina diária, que o Agendador de Tarefas do Windows roda às 22h dos
dias de publicação do Diário (terça a sábado), para a base ficar em dia sem rodar nada no terminal.

Em que etapa entra: todas (1 a 5) e a limpeza dos cadernos, depois de o histórico estar em dia
e de `ROTINA_DIARIA_ATIVA=sim` no .env (desligada, cada execução termina sem fazer nada). Cada
execução faz, a partir do mês seguinte ao último que o `lote_historico --executar` concluiu, para o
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

Recebe: o .env (ROTINA_DIARIA_ATIVA, PASTA_DBF...) e `dados/rotina_diaria.json`, o primeiro mês
ainda não encerrado, que o lote histórico anota a cada mês concluído e a rotina, a cada mês que
encerra (sem ele, a rotina começa no mês de hoje e avisa). Devolve: código 0 (tudo em dia), 1 (parou num mês: nada mais foi
gravado depois do problema), 2 (erro de uso, de configuração ou rotina já em andamento).

Saída: o `logs/pipeline.log` de sempre, com os blocos de cada etapa; um resumo de poucas linhas
por execução em `logs/rotina_diaria.log`; no Windows, uma notificação na tela que abre esse
resumo ao ser clicada; e, com NOTIFICACAO_GITHUB_* no .env, um comentário numa issue do GitHub
quando a execução começa e quando termina (ferramentas/notificacao_github.py, assunto ROTINA),
para acompanhar de fora do PC: parada e erro chegam como notificação no celular.

Decisões (11/12/2026):
  - às 22h do dia da publicação (o Diário sai de manhã); com o PC desligado nesse horário, o
    Agendador roda assim que ele ligar, e a execução recupera os dias que faltaram;
  - grava na base como o `lote_historico --executar`; a conferência continua manual;
  - o mês é encerrado (limpeza dos cadernos e estado avançado) na primeira execução depois
    do último dia dele, sem problema;
  - a rotina não começa sozinha: só com ROTINA_DIARIA_ATIVA=sim no .env, que se liga depois
    de o histórico estar em dia; um mês só é processado depois do anterior estar encerrado;
  - o primeiro mês dela vem do lote histórico, sem comando; `--iniciar AAAA-MM` só corrige.

Uso (da raiz do repositório):
    python -m ferramentas.rotina_diaria --situacao          # ligada? de que mês começa? (só lê)
    python -m ferramentas.rotina_diaria --iniciar 2027-01   # só para corrigir o primeiro mês
    python -m ferramentas.rotina_diaria                     # o que o Agendador roda
Para agendar: ferramentas/agendar_rotina.ps1 (docs/uso.md, "Rotina diária").
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from dbf_cepe import captura, saida
from dbf_cepe.config import Configuracao, ErroConfiguracao, carregar_configuracao, configuracao_para_avisar
from dbf_cepe.pipeline import limpeza as limpeza_dos_cadernos
from dbf_cepe.pipeline.duplicidade import PastaDbfIndisponivel
from dbf_cepe.pipeline.lote import listar_pdfs
from dbf_cepe.pipeline.registro import ErroRegistro

from ferramentas import lote_historico as lh
from ferramentas import notificacao_github

log = logging.getLogger("pipeline")

ARQUIVO_TRAVA = Path("dados/rotina_diaria.lock")
NOME_RESUMO = "rotina_diaria.log"
# Trava mais velha que isto é de uma execução que morreu sem apagá-la (PC desligado no meio).
TRAVA_ABANDONADA_S = 12 * 3600
# Terça a sábado (date.weekday(): segunda = 0): dias com Diário.
DIAS_DE_PUBLICACAO = (1, 2, 3, 4, 5)
TITULO_NOTIFICACAO = "Rotina DBF/CEPE"


# O estado (o primeiro mês ainda não encerrado) é o mesmo que o lote histórico anota.
ErroDeUso = lh.ErroDeUso
ler_estado = lh.ler_proximo_mes
gravar_estado = lh.gravar_proximo_mes
mes_seguinte = lh.mes_seguinte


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
            lh.anotar_mes_concluido(inicio, caminho_estado)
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
        execucao.meses, execucao.encerrados = resultado.meses, resultado.encerrados
        execucao.avisos += resultado.avisos
        saida.fechar(log, "RESUMO DA ROTINA DIÁRIA")
        for linha in linhas_do_resumo(execucao)[1:]:
            log.log(logging.ERROR if execucao.parada else logging.INFO, "%s", linha.strip())


def main(argv: list[str] | None = None, hoje: date | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--iniciar", type=lh._mes_iso, metavar="AAAA-MM",
                        help="corrige o primeiro mês da rotina (normalmente o lote histórico o anota sozinho)")
    parser.add_argument("--situacao", action="store_true", help="mostra o estado da rotina (só lê)")
    parser.add_argument("--sem-notificacao", action="store_true",
                        help="não mostra a notificação na tela nem comenta no GitHub")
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
            try:
                ligada = carregar_configuracao().rotina_diaria_ativa
                print("Ligada (ROTINA_DIARIA_ATIVA=sim)." if ligada else
                      "Desligada: troque para ROTINA_DIARIA_ATIVA=sim no .env quando o histórico estiver em dia.")
            except ErroConfiguracao as erro:
                saida.imprimir_aviso(f".env com problema: {erro}")
            if atual is None:
                print(f"Nenhum mês anotado pelo lote histórico: a rotina começaria em {hoje:%Y-%m}.")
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
        print(f"A próxima execução da rotina roda de {args.iniciar:%Y-%m} até o mês de hoje.")
        return 0

    execucao = Execucao(hoje)
    cfg: Configuracao | None = None
    github: notificacao_github.Notificador | None = None
    try:
        cfg = carregar_configuracao()
        lh._configurar_log(cfg.pasta_logs)  # antes do Notificador, que pode avisar de .env incompleto
        github = notificacao_github.Notificador(
            replace(cfg, github=None) if args.sem_notificacao else cfg, notificacao_github.ROTINA)
        if not cfg.rotina_diaria_ativa:
            print("Rotina diária desligada (ROTINA_DIARIA_ATIVA=nao no .env); nada a fazer.")
            gravar_resumo(cfg.pasta_logs, [f"{datetime.now():%Y-%m-%d %H:%M:%S} | DESLIGADA "
                                           "(ROTINA_DIARIA_ATIVA=nao no .env)"])
            github.nada_a_fazer("⏸ desligada")
            return 0
        primeiro_mes = ler_estado()
        if primeiro_mes is None:
            primeiro_mes = hoje.replace(day=1)
            execucao.avisos.append(
                f"nenhum mês anotado pelo lote histórico: a rotina começa em {primeiro_mes:%Y-%m}. Se faltou "
                "algum mês, rode python -m ferramentas.lote_historico --de AAAA-MM --ate AAAA-MM --executar"
            )
            gravar_estado(primeiro_mes)
        with Trava():
            github.comecou(f"De {primeiro_mes:%Y-%m} a {hoje:%Y-%m}, gravando na base.")
            _preparar(cfg)
            _rodar_com_log(cfg, primeiro_mes, hoje, execucao)
    except (ErroDeUso, ErroConfiguracao, ErroRegistro, PastaDbfIndisponivel, captura.ErroCaptura,
            limpeza_dos_cadernos.ErroLimpeza, OSError) as erro:
        execucao.erro = str(erro)
        if cfg is None:  # o .env recusado: o log e o GitHub com o que der para ler dele
            minima = configuracao_para_avisar()
            lh._configurar_log(minima.pasta_logs)
            execucao.erro = f".env com problema: {erro}"
            if not args.sem_notificacao:
                github = notificacao_github.Notificador(minima, notificacao_github.ROTINA)
        saida.erro_fatal(log, execucao.erro)
    except KeyboardInterrupt:
        saida.erro_fatal(log, "Interrompido (Ctrl+C). O mês em andamento pode ter PDFs em dados/pendentes.")
        if github:
            github.terminou(False, [], interrompido="Ctrl+C (o mês em andamento pode ter PDFs em dados/pendentes)")
        return 130

    pasta_logs = cfg.pasta_logs if cfg else configuracao_para_avisar().pasta_logs
    try:
        resumo = gravar_resumo(pasta_logs, linhas_do_resumo(execucao))
    except OSError as erro:
        saida.imprimir_erro(f"não foi possível gravar o resumo em {pasta_logs}: {erro}")
        resumo = None
    if not args.sem_notificacao:
        notificar(*texto_da_notificacao(execucao), abrir=resumo)
    if github:
        linhas = [linha.strip() for linha in linhas_do_resumo(execucao)[1:]]
        if execucao.erro:
            github.terminou(False, linhas, interrompido=execucao.erro)
        else:
            github.terminou(not execucao.parada, linhas)
    return execucao.codigo


if __name__ == "__main__":
    sys.exit(main())
