"""Fila do download automático do lote histórico: que meses já foram baixados, quais faltam e
quais falharam, para o agendador do Windows baixar o histórico aos poucos, sem ninguém escolher
os meses (`python -m ferramentas.lote_historico --automatico`).

Etapa: só a 1 (captura). O processamento continua manual (decisão de 11/12/2026: quase todo mês
ainda tem algum problema a resolver à mão), com `--so-processar` nos meses já baixados.

Recebe a pasta do histórico (dados/historico); guarda nela:
  - download_automatico.json: por mês ("1999-01"), {"situacao": "baixado", "em", "cadernos",
    "fonte"} ou {"situacao": "falha", "tentativas", "em", "motivo"};
  - download_automatico.lock: existe enquanto uma rodada automática baixa (PID e hora dentro);
  - acervo_fora_do_ar.json: existe enquanto as rodadas param com o acervo fora do ar ({"desde",
    "avisado"}); some na primeira rodada que o acervo responde.

Decisões e limites:
  - a fila vai do primeiro mês do histórico (PRIMEIRO_MES: 1999-01, o ano do PRODEPE, Lei
    11.675/1999, e o começo do histórico da decisão de 17/11/2026) até o mês anterior ao atual,
    que ainda não acabou; com a rotina diária ligada (ferramentas/rotina_diaria.py), só até o mês
    antes do primeiro dela, que ela mesma baixa e processa (lote_historico.fim_da_fila);
  - mês só conta como baixado se o download terminou sem falha DEPOIS do fim do mês (um
    `--so-baixar` no meio do mês não fecha o mês); qualquer download sem falha conta, o
    automático ou o manual (`--so-baixar`, ou o lote completo);
  - mês com falha no download (na rodada automática ou num lote manual) fica PENDENTE DE DOWNLOAD
    (decisão de 15/12/2026): a rodada seguinte baixa primeiro todos os pendentes e, depois, os
    meses novos de sempre. O pendente não ocupa a vaga de um mês novo: antes, cada falha tirava um
    mês novo da rodada, e o histórico atrasava a cada falha;
  - meses novos por rodada (decisão de 18/12/2026): até MESES_POR_RODADA (6), dos quais no
    máximo MESES_COM_OCR_POR_RODADA (3) do acervo digitalizado (antes de PRIMEIRO_MES_SEM_OCR,
    2004-01). O limite é do período porque o custo é outro: o mês do acervo é uma imagem por
    página (cerca de 1.000 pedidos ao servidor do acervo, frágil, e ~3 h de OCR no PC; 3 meses
    já enchem a rodada), e o mês do S3 ou do site atual é um PDF por caderno do dia (cerca de 70
    pedidos e 50 a 100 MB, medidos em 18/12/2026, em poucos minutos, sem OCR). Os meses seguem
    em ordem: com os 3 do acervo, a rodada para nele (não pula para 2004); na virada, os últimos
    do acervo e o S3 completam os 6 (2003-11, 2003-12 e 2004-01 a 2004-04);
  - só os meses sem OCR (decisões de 30/12/2026): a rodada só pega os meses de 2004 em diante (S3
    ou site atual; os pendentes e os novos), em ordem, e, quando eles acabam, a fila PARA: o acervo
    (1999 a 2003) não é mais baixado mês a mês (`da_rodada`). A base nova começa por 2004 em diante,
    e é dela que sai a lista dos atos antigos citados (ferramentas/citacoes_antigas.py): do acervo,
    só os dias desses atos vão ser baixados, de uma vez, depois. O fim é avisado uma vez na issue
    (anotado em NOME_FIM_SEM_OCR). O OCR dos meses do acervo que já vieram continua nas rodadas: só
    lê a pasta, sem rede. Uma fila só com meses do acervo (`--de`/`--ate` até 2003, pedida à mão)
    ainda baixa o acervo como antes;
  - ritmo dos pedidos (decisão de 30/12/2026), para a rodada não parecer um ataque ao servidor: um
    pedido por vez, nunca em paralelo; entre um e outro, PAUSA_ENTRE_PEDIDOS segundos mais um
    acréscimo sorteado até VARIACAO_DA_PAUSA (antes, 0,5 s fixos: 70 pedidos em pouco mais de
    meio minuto); entre um mês e o seguinte, PAUSA_ENTRE_MESES. Um mês do S3 leva uns 5 minutos,
    e uma rodada de 6 meses, uns 35. O Retry-After de um erro 5xx é seguido, e um HTTP 429 (o
    servidor pediu para ir mais devagar) para a rodada na hora, como possível bloqueio, sem gastar
    tentativa (captura.baixar_cadernos). O User-Agent diz quem pede (captura.USER_AGENT);
  - depois de LIMITE_DE_TENTATIVAS falhas na rodada automática, o mês sai da fila (para não
    gastar toda rodada num mês que o site não tem) e aparece em todo resumo, até um download
    manual dele dar certo. A rodada em que TODOS os meses falharam não conta tentativa: é rede,
    proxy, site fora do ar ou Tesseract faltando, não o mês. A falha do lote manual também não
    conta tentativa (só põe o mês na lista de pendentes);
  - o mês que sai da fila é avisado uma vez na issue "Download manual pendente" do GitHub (ver
    notificacao_github.MANUAL): a entrada dele ganha "avisado", que a falha manual seguinte mantém.
    Sem aviso (issue não configurada ou rede fora), fica sem "avisado" e é avisado na rodada
    seguinte;
  - a trava impede duas rodadas automáticas ao mesmo tempo (a da noite com a da manhã ainda
    baixando, possível nos meses do acervo, por causa do OCR). Trava com mais de TRAVA_VENCIDA é
    de uma rodada que morreu (computador desligado no meio, ou parada pelo agendador, que tem
    limite de 11 horas em agendar_download_historico.ps1): é desfeita, com aviso. TRAVA_VENCIDA fica entre esse
    limite e as 12 horas entre as duas rodadas do dia, para a rodada parada não custar a seguinte;
  - a rodada tem DURACAO_DA_RODADA (decisão de 15/12/2026): depois disso, nenhum dia novo de OCR do
    acervo começa, e o que faltou fica pendente para a rodada seguinte (sem baixar de novo). Antes,
    o OCR de 3 meses do acervo (milhares de páginas) passava das 11 horas: o Agendador matava a
    rodada, que não avisava o fim no GitHub, e o título ficava parado em "⏳". A folga até as 11
    horas cobre o dia que está sendo lido e as páginas relidas no fim;
  - com o acervo fora do ar (503 de 16/12/2026 em diante, dias seguidos), a rodada para sem
    contar falha, e a notificação não usa a marca de falha (que manda e-mail): o problema é do
    site, não há o que corrigir aqui. Só depois de AVISO_DO_ACERVO_FORA_DO_AR seguido fora do ar
    ela notifica, no máximo uma vez a cada AVISO_DO_ACERVO_FORA_DO_AR (`anotar_acervo_fora_do_ar`);
  - enquanto a rodada roda, o Windows não suspende o PC por inatividade (`sem_suspender_o_pc`): a
    rodada da noite, com o PC suspenso no meio, ficava congelada até alguém mexer nele, e a da manhã
    era descartada pelo Agendador (uma execução por vez). A tela pode apagar e a sessão bloquear.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from dbf_cepe.captura import PRIMEIRO_DIA_DO_S3

PRIMEIRO_MES = date(1999, 1, 1)
MESES_POR_RODADA = 6  # meses novos por rodada (os pendentes vão por fora)
MESES_COM_OCR_POR_RODADA = 3  # desses, no máximo 3 do acervo digitalizado (com OCR)
PRIMEIRO_MES_SEM_OCR = PRIMEIRO_DIA_DO_S3  # 2004-01: daí em diante, PDF do S3 ou do site
PAUSA_ENTRE_PEDIDOS = 3.0  # segundos entre dois pedidos ao S3 ou ao site, na rodada automática...
VARIACAO_DA_PAUSA = 2.0  # ... mais um acréscimo sorteado entre 0 e isto (3 a 5 s)
PAUSA_ENTRE_MESES = 60.0  # segundos entre o download de um mês e o do seguinte
LIMITE_DE_TENTATIVAS = 3
TRAVA_VENCIDA = timedelta(hours=11, minutes=30)
DURACAO_DA_RODADA = timedelta(hours=9, minutes=30)
NOME_ESTADO = "download_automatico.json"
NOME_TRAVA = "download_automatico.lock"
NOME_FORA_DO_AR = "acervo_fora_do_ar.json"
NOME_FIM_SEM_OCR = "meses_sem_ocr_baixados.json"  # existe depois do aviso de que eles acabaram
AVISO_DO_ACERVO_FORA_DO_AR = timedelta(hours=24)

BAIXADO = "baixado"
FALHA = "falha"
AVISADO = "avisado"  # na entrada do mês que saiu da fila: quando foi avisado no GitHub


class ErroFila(Exception):
    pass


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def mes_anterior(hoje: date) -> date:
    return (hoje.replace(day=1) - timedelta(days=1)).replace(day=1)


def ler_estado(historico: Path) -> dict[str, dict[str, Any]]:
    """Os meses anotados (vazio se o arquivo ainda não existe). Arquivo ilegível é erro: não
    é sobrescrito, para não perder o que já foi baixado."""
    arquivo = historico / NOME_ESTADO
    if not arquivo.exists():
        return {}
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        meses = dados["meses"]
        if not isinstance(meses, dict):
            raise TypeError
        return meses
    except (OSError, ValueError, KeyError, TypeError) as erro:
        raise ErroFila(f"{arquivo} não pôde ser lido ({erro}); corrija ou apague o arquivo "
                       "(apagado, a fila confere de novo os meses, sem baixar o que já está no manifesto)")


def gravar_estado(historico: Path, meses: dict[str, dict[str, Any]]) -> None:
    """Grava num temporário e troca (nunca deixa o arquivo pela metade)."""
    historico.mkdir(parents=True, exist_ok=True)
    arquivo = historico / NOME_ESTADO
    temporario = arquivo.with_suffix(".tmp")
    conteudo = {"versao": 1, "meses": dict(sorted(meses.items()))}
    temporario.write_text(json.dumps(conteudo, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(temporario, arquivo)


def desistido(entrada: dict[str, Any] | None) -> bool:
    return bool(entrada) and entrada.get("situacao") == FALHA and entrada.get("tentativas", 0) >= LIMITE_DE_TENTATIVAS


def pendente_de_download(entrada: dict[str, Any] | None) -> bool:
    """Mês que já falhou e ainda volta para a fila (não desistido)."""
    return bool(entrada) and entrada.get("situacao") == FALHA and not desistido(entrada)


def pendentes_de_download(estado: dict[str, dict[str, Any]], nomes: list[str]) -> list[str]:
    """Todos os meses de `nomes` (em ordem) que falharam antes e ainda voltam: vão primeiro na rodada."""
    return [nome for nome in nomes if pendente_de_download(estado.get(nome))]


def com_ocr(nome: str) -> bool:
    """O mês ("1999-01") é do acervo digitalizado: páginas escaneadas, com OCR."""
    return date.fromisoformat(nome + "-01") < PRIMEIRO_MES_SEM_OCR


def limite_com_ocr(quantidade: int) -> int:
    """Quantos meses do acervo cabem numa rodada de `quantidade` meses novos."""
    return min(quantidade, MESES_COM_OCR_POR_RODADA)


def dentro_dos_limites(candidatos: list[str], quantidade: int) -> list[str]:
    """Os primeiros de `candidatos` (em ordem) até `quantidade` meses, com no máximo
    `limite_com_ocr(quantidade)` do acervo. Cheio o limite do acervo, para no primeiro mês do
    acervo que sobra: não pula os que faltam para baixar meses mais novos antes deles."""
    escolhidos: list[str] = []
    do_acervo = 0
    for nome in candidatos:
        if len(escolhidos) >= quantidade:
            break
        if com_ocr(nome):
            if do_acervo >= limite_com_ocr(quantidade):
                break
            do_acervo += 1
        escolhidos.append(nome)
    return escolhidos


def falta(entrada: dict[str, Any] | None) -> bool:
    """O mês ainda volta para a fila: nem baixado, nem desistido."""
    return not (entrada and entrada.get("situacao") == BAIXADO) and not desistido(entrada)


def da_rodada(estado: dict[str, dict[str, Any]], nomes: list[str]) -> list[str]:
    """Os meses de `nomes` de onde sai a rodada: só os sem OCR (2004 em diante). Acabados eles,
    nenhum: a fila para, e o acervo espera o download dos dias citados. Só uma fila sem nenhum mês
    sem OCR (pedida à mão com --de/--ate até 2003) pega o acervo."""
    sem_ocr = [nome for nome in nomes if not com_ocr(nome)]
    return sem_ocr if sem_ocr else nomes


def acabaram_os_meses_sem_ocr(estado: dict[str, dict[str, Any]], nomes: list[str]) -> bool:
    """A fila parou com o acervo ainda por baixar: tem meses sem OCR, nenhum deles falta (os que
    saíram da fila ficam com o download manual), e falta algum mês do acervo."""
    sem_ocr = [nome for nome in nomes if not com_ocr(nome)]
    return (bool(sem_ocr) and not any(falta(estado.get(nome)) for nome in sem_ocr)
            and any(falta(estado.get(nome)) for nome in nomes if com_ocr(nome)))


def fim_sem_ocr_avisado(historico: Path) -> bool:
    return (historico / NOME_FIM_SEM_OCR).exists()


def anotar_fim_sem_ocr_avisado(historico: Path) -> None:
    historico.mkdir(parents=True, exist_ok=True)
    (historico / NOME_FIM_SEM_OCR).write_text(json.dumps({"avisado": _agora()}) + "\n", encoding="utf-8")


def novos(estado: dict[str, dict[str, Any]], nomes: list[str], quantidade: int) -> list[str]:
    """Os primeiros meses de `nomes` (em ordem) que nunca foram tentados, dentro dos limites da
    rodada (`dentro_dos_limites`)."""
    return dentro_dos_limites([nome for nome in nomes if not estado.get(nome)], quantidade)


def proximos(estado: dict[str, dict[str, Any]], nomes: list[str], quantidade: int) -> list[str]:
    """Os meses da rodada: primeiro os pendentes de download (fora da conta) e depois os
    meses novos (`novos`)."""
    return pendentes_de_download(estado, nomes) + novos(estado, nomes, quantidade)


@dataclass
class Resultado:
    nome: str
    problema: str = ""  # vazio = baixado sem falha
    cadernos: int = 0
    fonte: str = ""
    fim_do_mes: date | None = None


def anotar(estado: dict[str, dict[str, Any]], resultados: list[Resultado], hoje: date,
           contar_falhas: bool) -> None:
    """Atualiza `estado` com o download destes meses. Sucesso depois do fim do mês: baixado.
    Falha: pendente de download (vai primeiro na rodada seguinte). A tentativa só conta com
    `contar_falhas` (a rodada automática), e não quando todos falharam. A falha do lote manual
    não desfaz um mês já baixado (o que veio antes continua na pasta)."""
    falhas_contam = contar_falhas and any(not r.problema for r in resultados)
    for r in resultados:
        if not r.problema:
            if r.fim_do_mes is None or hoje > r.fim_do_mes:
                estado[r.nome] = {"situacao": BAIXADO, "em": _agora(), "cadernos": r.cadernos, "fonte": r.fonte}
            continue
        anterior = estado.get(r.nome) or {}
        if not contar_falhas and anterior.get("situacao") == BAIXADO:
            continue
        tentativas = anterior.get("tentativas", 0) if anterior.get("situacao") == FALHA else 0
        estado[r.nome] = {"situacao": FALHA, "tentativas": tentativas + (1 if falhas_contam else 0),
                          "em": _agora(), "motivo": r.problema}
        if anterior.get("situacao") == FALHA and anterior.get(AVISADO):
            estado[r.nome][AVISADO] = anterior[AVISADO]


def para_baixar_a_mao(estado: dict[str, dict[str, Any]]) -> list[tuple[str, str]]:
    """Todos os meses que saíram da fila (falharam demais), em ordem: (mês, motivo)."""
    return [(nome, entrada.get("motivo", "")) for nome, entrada in sorted(estado.items()) if desistido(entrada)]


def sem_aviso(estado: dict[str, dict[str, Any]]) -> list[tuple[str, str]]:
    """Os de `para_baixar_a_mao` que ainda não foram avisados no GitHub."""
    return [(nome, motivo) for nome, motivo in para_baixar_a_mao(estado) if not estado[nome].get(AVISADO)]


def marcar_avisados(estado: dict[str, dict[str, Any]], nomes: list[str]) -> None:
    for nome in nomes:
        estado[nome][AVISADO] = _agora()


@dataclass
class Progresso:
    total: int
    baixados: list[str] = field(default_factory=list)
    desistidos: list[tuple[str, str]] = field(default_factory=list)  # (mês, motivo)
    faltam: list[str] = field(default_factory=list)  # também os pendentes de download
    pendentes: list[str] = field(default_factory=list)  # os de `faltam` que já falharam


def progresso(estado: dict[str, dict[str, Any]], nomes: list[str]) -> Progresso:
    p = Progresso(total=len(nomes))
    for nome in nomes:
        entrada = estado.get(nome)
        if entrada and entrada.get("situacao") == BAIXADO:
            p.baixados.append(nome)
        elif desistido(entrada):
            p.desistidos.append((nome, entrada.get("motivo", "") if entrada else ""))
        else:
            p.faltam.append(nome)
            if pendente_de_download(entrada):
                p.pendentes.append(nome)
    return p


def faixas(nomes: list[str]) -> str:
    """["2020-01", "2020-02", "2020-04"] -> "2020-01 a 2020-02, 2020-04" (meses seguidos juntos)."""
    if not nomes:
        return "nenhum"

    def numero(nome: str) -> int:
        return int(nome[:4]) * 12 + int(nome[5:7])

    partes: list[str] = []
    inicio = anterior = nomes[0]
    for nome in nomes[1:] + [""]:
        if nome and numero(nome) == numero(anterior) + 1:
            anterior = nome
            continue
        partes.append(inicio if inicio == anterior else f"{inicio} a {anterior}")
        inicio = anterior = nome
    return ", ".join(partes)


@dataclass(frozen=True)
class ForaDoAr:
    """O acervo fora do ar `desde` (a primeira rodada seguida que parou por isso); `avisar`: esta
    rodada notifica (com a marca de falha)."""

    desde: datetime
    avisar: bool


def anotar_acervo_fora_do_ar(historico: Path, agora: datetime | None = None) -> ForaDoAr:
    """Anota mais uma rodada parada com o acervo fora do ar. Avisa quando já faz
    AVISO_DO_ACERVO_FORA_DO_AR que ele está fora, e de novo a cada AVISO_DO_ACERVO_FORA_DO_AR.
    Arquivo ilegível recomeça a contagem (é só um aviso: não vale parar a rodada por ele)."""
    agora = agora or datetime.now()
    arquivo = historico / NOME_FORA_DO_AR
    desde, avisado = agora, None
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        desde = min(datetime.fromisoformat(dados["desde"]), agora)
        avisado = datetime.fromisoformat(dados["avisado"]) if dados.get("avisado") else None
    except (OSError, ValueError, KeyError, TypeError):
        pass
    avisar = agora - desde >= AVISO_DO_ACERVO_FORA_DO_AR and (
        avisado is None or agora - avisado >= AVISO_DO_ACERVO_FORA_DO_AR)
    historico.mkdir(parents=True, exist_ok=True)
    conteudo = {"desde": desde.isoformat(timespec="seconds"),
                "avisado": (agora if avisar else avisado).isoformat(timespec="seconds") if (avisar or avisado) else None}
    temporario = arquivo.with_suffix(".tmp")
    temporario.write_text(json.dumps(conteudo, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporario, arquivo)
    return ForaDoAr(desde, avisar)


def acervo_voltou(historico: Path) -> bool:
    """O acervo respondeu: apaga a anotação de fora do ar. True se havia uma."""
    arquivo = historico / NOME_FORA_DO_AR
    if not arquivo.exists():
        return False
    arquivo.unlink(missing_ok=True)
    return True


class Trava:
    """`with Trava(historico) as livre:` — `livre` é False se outra rodada já está baixando.
    `vencida` diz se havia uma trava velha, desfeita."""

    def __init__(self, historico: Path, agora: datetime | None = None):
        self.arquivo = historico / NOME_TRAVA
        self.agora = agora
        self.minha = False
        self.vencida = False
        self.dona = ""

    def __enter__(self) -> bool:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                with open(self.arquivo, "x", encoding="utf-8") as saida:
                    saida.write(f"pid {os.getpid()}, desde {_agora()}\n")
                self.minha = True
                return True
            except FileExistsError:
                try:
                    self.dona = self.arquivo.read_text(encoding="utf-8").strip()
                    criada = datetime.fromtimestamp(self.arquivo.stat().st_mtime)
                except OSError:
                    continue  # sumiu entre o open e o stat: tenta de novo
                if (self.agora or datetime.now()) - criada < TRAVA_VENCIDA:
                    return False
                self.vencida = True
                self.arquivo.unlink(missing_ok=True)
        return False

    def __exit__(self, *_: object) -> None:
        if self.minha:
            self.arquivo.unlink(missing_ok=True)


# SetThreadExecutionState (kernel32): ES_CONTINUOUS mantém o pedido até ser desfeito;
# ES_SYSTEM_REQUIRED impede a suspensão por inatividade (não liga a tela).
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


@contextmanager
def sem_suspender_o_pc() -> Iterator[bool]:
    """Durante o bloco, o Windows não suspende o PC por inatividade (devolve se conseguiu pedir).
    Fora do Windows não faz nada. O pedido vale para a thread que o fez e acaba com o processo:
    a rodada que morre não deixa o PC acordado para sempre."""
    pedido = False
    if sys.platform == "win32":
        import ctypes

        try:
            pedido = bool(ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED))
        except (AttributeError, OSError):
            pedido = False
    try:
        yield pedido
    finally:
        if pedido:
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
