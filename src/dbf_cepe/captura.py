"""Etapa 1 — captura dos cadernos (PDF completo do dia) publicados pela CEPE.

Decisão do projeto: os decretos sempre estão no PDF completo do dia; editais,
portarias e erratas podem aparecer também como arquivos isolados por órgão.
Por isso baixamos APENAS os cadernos completos, o que evita o mesmo decreto
chegar duas vezes por caminhos diferentes.

Os cadernos são arquivos públicos com endereço previsível, em duas "fontes":

  resumo (padrão; dias recentes, a confirmar na rede da DBF):
    https://diariooficial.cepe.com.br/1/arquivos/resumoDiario/{aaaa-mm-dd}/
        {aaaa-mm-dd}.pdf     (Poder Executivo do dia)
        {aaaa-mm-dd}E.pdf    (edição extra)

  s3 (histórico; respondeu 403 para 19 a 22/10/2026):
    https://cepebr-prod.s3.amazonaws.com/1/cadernos/{ano}/{aaaammdd}/
        1-PoderExecutivo/PoderExecutivo({aaaammdd}).pdf
        1-PoderExecutivoExtra/PoderExecutivoExtra({aaaammdd}).pdf
        6-PoderLegislativo/PoderLegislativo({aaaammdd}).pdf

Padrão do S3 conferido em endereços publicados: Executivo em 2026 (janeiro a
maio), Extra e Legislativo até 2025. Padrão "resumo" visto em endereços
publicados em julho, setembro e outubro de 2026. Se `baixar_cadernos` não
encontrar nenhuma edição num período com dias úteis, ele avisa no log: abra um
caderno recente no site da CEPE, copie o endereço do PDF e compare com
`Caderno.modelo_url`. As fontes não devem ser misturadas no mesmo período: o
mesmo dia existiria duas vezes (com nomes de arquivo diferentes).

Cadernos NÃO são entregues à etapa 2 (que espera um ato por PDF). Ficam em
`pasta_cadernos`, aguardando o passo de separação dos decretos (ainda não
implementado).

Cuidados com o download (o leitor de PDF não detecta arquivo truncado):
  - só https e só o host permitido; redirecionamentos são recusados;
  - tamanho conferido contra o Content-Length e limite máximo por arquivo;
  - cabeçalho "%PDF-" e abertura pelo PyMuPDF antes de entregar o arquivo;
  - grava em ".part" e só então renomeia; nunca deixa arquivo pela metade;
  - manifesto JSON: o que já foi baixado não é baixado de novo;
  - nome do arquivo montado só a partir da data e do nome do caderno (nada
    vindo do servidor entra no caminho).

403 e 404 são lidos como "não houve edição nesse dia": o S3 responde 403 para
objeto inexistente quando o bucket não permite listagem. Não há como distinguir
isso de um bloqueio real; daí os avisos do log: quando nada é encontrado e
quando dias que deveriam ter edição (terça a sábado) respondem 403 em sequência
ou em proporção alta (ver `LIMITE_403_SEGUIDOS` e `PROPORCAO_MAXIMA_403`).
"""

from __future__ import annotations

import gc
import hashlib
import http.client
import json
import logging
import os
import random
import ssl
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pymupdf

from dbf_cepe import saida
from dbf_cepe.arquivos import trocar

log = logging.getLogger("pipeline")

HOSTS_PERMITIDOS = frozenset({"cepebr-prod.s3.amazonaws.com", "diariooficial.cepe.com.br"})
USER_AGENT = "comparacao-bases-CEPE-DBF (DBF/SEFAZ-PE)"
NOME_MANIFESTO = "manifesto.json"

TIMEOUT_SEGUNDOS = 30
TENTATIVAS = 3
# Sem conexão (timeout, DNS, firewall): repetir muito só atrasa o aviso.
TENTATIVAS_SEM_CONEXAO = 2
# Cadernos seguidos sem conexão que fazem o lote desistir do resto do período.
LIMITE_SEM_CONEXAO = 2
ESPERA_ENTRE_TENTATIVAS = 2.0  # multiplicada pelo número da tentativa
# O Retry-After de uma resposta 5xx é seguido (em vez da espera acima, se for maior) até este limite.
ESPERA_MAXIMA_PEDIDA = 120.0
PAUSA_ENTRE_REQUISICOES = 0.5  # cortesia com o servidor da CEPE
# HTTP 429 (Too Many Requests): o servidor pediu para ir mais devagar. O resto do período é
# cancelado na hora e conta como possível bloqueio (a rodada automática para, sem gastar tentativa).
HTTP_DEVAGAR = 429
MAX_BYTES = 300 * 1024 * 1024  # limite por caderno (proteção de disco)
MAX_DIAS = 366  # proteção contra período digitado errado
# O Diário sai de terça a sábado (weekday 1 a 5); segunda e domingo não têm edição.
DIAS_COM_EDICAO = frozenset({1, 2, 3, 4, 5})
# Dias com edição seguidos respondendo só 403 que fazem o log avisar de possível
# bloqueio. Feriados emendados (Natal, Carnaval) dão no máximo 2 seguidos.
LIMITE_403_SEGUIDOS = 3
# Fração dos dias com edição do período respondendo só 403 que também gera o aviso
# (pega bloqueio intermitente); só vale a partir de MINIMO_DIAS_403 dias assim.
PROPORCAO_MAXIMA_403 = 0.25
MINIMO_DIAS_403 = 5
TAMANHO_BLOCO = 1024 * 1024


class ResumoCaptura(Counter):
    """Contagem por situação (`StatusDownload`) de uma captura, com a suspeita de
    bloqueio do servidor (`suspeita_de_bloqueio`; vazia quando não há)."""

    suspeita_de_bloqueio: str = ""


class ErroCaptura(Exception):
    """Pedido de captura inválido ou manifesto ilegível."""


@dataclass(frozen=True)
class Caderno:
    """Um tipo de caderno publicado todos os dias (ou quando houver edição)."""

    nome: str  # usado no nome do arquivo salvo, ex.: "PoderExecutivo"
    modelo_url: str  # aceita {ano}, {data} (aaaammdd) e {data_iso} (aaaa-mm-dd)

    def url(self, dia: date) -> str:
        """Monte o endereço do caderno para uma data, sem aceitar caminho do servidor."""
        return self.modelo_url.format(
            ano=dia.year, data=f"{dia:%Y%m%d}", data_iso=dia.isoformat()
        )

    def nome_arquivo(self, dia: date) -> str:
        """Gere o nome local previsível do caderno a partir da data e do tipo."""
        return f"{dia:%Y%m%d}_{self.nome}.pdf"


_BASE = "https://cepebr-prod.s3.amazonaws.com/1/cadernos/{ano}/{data}"

PODER_EXECUTIVO = Caderno(
    "PoderExecutivo", _BASE + "/1-PoderExecutivo/PoderExecutivo({data}).pdf"
)
PODER_EXECUTIVO_EXTRA = Caderno(
    "PoderExecutivoExtra",
    _BASE + "/1-PoderExecutivoExtra/PoderExecutivoExtra({data}).pdf",
)

PODER_LEGISLATIVO = Caderno(
    "PoderLegislativo", _BASE + "/6-PoderLegislativo/PoderLegislativo({data}).pdf"
)

_BASE_RESUMO = "https://diariooficial.cepe.com.br/1/arquivos/resumoDiario/{data_iso}"

RESUMO_DIARIO = Caderno("ResumoDiario", _BASE_RESUMO + "/{data_iso}.pdf")
RESUMO_DIARIO_EXTRA = Caderno("ResumoDiarioExtra", _BASE_RESUMO + "/{data_iso}E.pdf")

FONTES: dict[str, tuple[Caderno, ...]] = {
    "resumo": (RESUMO_DIARIO, RESUMO_DIARIO_EXTRA),
    "s3": (PODER_EXECUTIVO, PODER_EXECUTIVO_EXTRA, PODER_LEGISLATIVO),
}
FONTE_PADRAO = "resumo"
CADERNOS_ATIVOS: tuple[Caderno, ...] = FONTES[FONTE_PADRAO]

# A fonte sai da data (decisão de 10/12/2026: quem roda não precisa saber a fonte). O S3 tem
# cadernos de 01/01/2004 (conferido em 10/12/2026: nenhum dia de 1999 a 2003) até 05/2026; o
# site atual (resumo diário), de 06/2026 em diante. Antes de 2004 não há PDF: só o acervo
# digitalizado (páginas escaneadas), que é baixado por ferramentas/acervo_sdoe.py e pelo
# ferramentas/lote_historico, não por aqui.
PRIMEIRO_DIA_DO_S3 = date(2004, 1, 1)
ULTIMO_DIA_DO_S3 = date(2026, 5, 31)
SEM_PDF = None  # a "fonte" dos dias antes de PRIMEIRO_DIA_DO_S3


def fonte_do_dia(dia: date) -> str | None:
    """A fonte dos cadernos de `dia`: "s3", "resumo" ou None (antes de 2004, sem PDF)."""
    if dia < PRIMEIRO_DIA_DO_S3:
        return SEM_PDF
    return "s3" if dia <= ULTIMO_DIA_DO_S3 else "resumo"


def trechos_por_fonte(inicio: date, fim: date) -> list[tuple[str | None, date, date]]:
    """O período dividido nos trechos de mesma fonte, em ordem: (fonte, início, fim)."""
    if inicio > fim:
        raise ErroCaptura(f"período invertido: {inicio} é posterior a {fim}")
    trechos: list[tuple[str | None, date, date]] = []
    for corte_inicio, corte_fim in ((date.min, PRIMEIRO_DIA_DO_S3 - timedelta(days=1)),
                                    (PRIMEIRO_DIA_DO_S3, ULTIMO_DIA_DO_S3),
                                    (ULTIMO_DIA_DO_S3 + timedelta(days=1), date.max)):
        de, ate = max(inicio, corte_inicio), min(fim, corte_fim)
        if de <= ate:
            trechos.append((fonte_do_dia(de), de, ate))
    return trechos


class StatusDownload(Enum):
    """Classifique o resultado de uma tentativa, inclusive ausência legítima de edição."""
    BAIXADO = "baixado"
    JA_BAIXADO = "já baixado (manifesto)"
    SEM_EDICAO = "sem edição nesse dia (403/404)"
    SEM_CONEXAO = "sem conexão com o servidor"
    FALHA = "falha"
    SIMULADO = "seria baixado (simulação)"


@dataclass(frozen=True)
class ResultadoDownload:
    """Relacione caderno, data, situação e caminho produzido pela captura."""
    caderno: Caderno
    dia: date
    status: StatusDownload
    caminho: Path | None = None
    detalhe: str = ""


class _Falha(Exception):
    def __init__(self, motivo: str, repetir: bool) -> None:
        super().__init__(motivo)
        self.repetir = repetir


# Abridor: recebe a URL e devolve algo que se comporta como a resposta do
# urllib (gerenciador de contexto com .status, .headers e .read(n)). É
# injetável para os testes não dependerem de rede.
Abridor = Callable[[str], AbstractContextManager[Any]]


class _SemRedirecionamento(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        """Recuse qualquer redirecionamento para manter host e protocolo fixos."""
        raise urllib.error.HTTPError(
            req.full_url, code, f"redirecionamento recusado para {newurl}", headers, fp
        )


def _contexto_ssl(estrito: bool) -> ssl.SSLContext:
    """Contexto TLS padrão (usa as autoridades de certificação do Windows).

    A partir do Python 3.13 a verificação é "estrita" (RFC 5280) e recusa
    certificados da cadeia sem Authority Key Identifier, como os emitidos por
    alguns proxies de inspeção de HTTPS. Com `estrito=False` só essa checagem
    de conformidade é desligada: a cadeia continua validada contra as
    autoridades confiáveis e o nome do servidor continua conferido.
    """
    contexto = ssl.create_default_context()
    if not estrito:
        contexto.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return contexto


def _criar_opener(proxy: str | None, ssl_estrito: bool) -> urllib.request.OpenerDirector:
    manipuladores: list[Any] = [
        _SemRedirecionamento(),
        urllib.request.HTTPSHandler(context=_contexto_ssl(ssl_estrito)),
    ]
    if proxy:
        manipuladores.insert(0, urllib.request.ProxyHandler({"https": proxy, "http": proxy}))
    return urllib.request.build_opener(*manipuladores)


def criar_opener(proxy: str | None, ssl_estrito: bool) -> urllib.request.OpenerDirector:
    """O opener da captura (proxy, política TLS, sem seguir redirecionamento) para as outras
    chamadas HTTPS do projeto, como a notificação no GitHub (ferramentas/notificacao_github.py)."""
    return _criar_opener(proxy, ssl_estrito)


def criar_abridor(
    timeout: float = TIMEOUT_SEGUNDOS,
    proxy: str | None = None,
    ssl_estrito: bool = True,
) -> Abridor:
    """Abridor de URLs. Sem `proxy`, o urllib usa os proxies do ambiente
    (variáveis HTTPS_PROXY/NO_PROXY e configurações manuais do Windows). Não lê
    proxy automático (PAC/WPAD): nesse caso informe o endereço em `proxy`."""
    opener = _criar_opener(proxy, ssl_estrito)

    def abrir(url: str) -> AbstractContextManager[Any]:
        pedido = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Accept": "application/pdf"}
        )
        return opener.open(pedido, timeout=timeout)

    return abrir


# ----------------------------------------------------------------------------
# Manifesto
# ----------------------------------------------------------------------------


def _ler_manifesto(caminho: Path) -> dict[str, dict[str, Any]]:
    if not caminho.exists():
        return {}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        arquivos = dados["arquivos"]
        if not isinstance(arquivos, dict):
            raise ValueError("'arquivos' não é um objeto")
        return arquivos
    except (OSError, ValueError, KeyError, TypeError) as erro:
        # Baixar de novo é inofensivo; o arquivo ruim é guardado para análise.
        guardado = caminho.with_name(caminho.name + ".invalido")
        os.replace(caminho, guardado)
        log.warning(
            "Manifesto ilegível (%s); guardado como %s. Será criado um novo.",
            erro,
            guardado.name,
        )
        return {}


def _gravar_manifesto(caminho: Path, arquivos: dict[str, dict[str, Any]]) -> None:
    temporario = caminho.with_name(caminho.name + ".tmp")
    temporario.write_text(
        json.dumps({"versao": 1, "arquivos": arquivos}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    trocar(temporario, caminho)  # tolera o arquivo preso pelo antivírus/OneDrive


def ler_manifesto(pasta_cadernos: Path) -> dict[str, dict[str, Any]]:
    """Os arquivos do manifesto da pasta ({} se não houver manifesto). Ao contrário da
    leitura da captura, NÃO substitui um manifesto ilegível: levanta `ErroCaptura`
    (quem chama, como a limpeza dos cadernos, não pode seguir sem ele)."""
    caminho = Path(pasta_cadernos) / NOME_MANIFESTO
    if not caminho.exists():
        return {}
    try:
        arquivos = json.loads(caminho.read_text(encoding="utf-8"))["arquivos"]
    except (OSError, ValueError, KeyError, TypeError) as erro:
        raise ErroCaptura(f"manifesto ilegível em {caminho}: {erro}") from erro
    if not isinstance(arquivos, dict):
        raise ErroCaptura(f"manifesto ilegível em {caminho}: 'arquivos' não é um objeto")
    return arquivos


def gravar_manifesto(pasta_cadernos: Path, arquivos: dict[str, dict[str, Any]]) -> None:
    """Grava o manifesto da pasta (de forma atômica)."""
    _gravar_manifesto(Path(pasta_cadernos) / NOME_MANIFESTO, arquivos)


# ----------------------------------------------------------------------------
# Download de um caderno
# ----------------------------------------------------------------------------


def _validar_url(url: str) -> None:
    partes = urlsplit(url)
    if partes.scheme != "https" or partes.hostname not in HOSTS_PERMITIDOS:
        raise ErroCaptura(f"URL fora da lista permitida (https + host): {url}")


def _receber(url: str, destino: Path, abrir: Abridor, max_bytes: int) -> tuple[int, str]:
    """Baixa para `destino` e devolve (bytes, sha256). Levanta _Falha ou erro de rede."""
    with abrir(url) as resposta:
        if resposta.status != 200:
            raise _Falha(f"HTTP {resposta.status}", repetir=False)
        bruto = resposta.headers.get("Content-Length")
        try:
            esperado = int(bruto) if bruto is not None else None
        except ValueError:
            esperado = None
        if esperado is None:
            raise _Falha(
                "resposta sem Content-Length válido (integridade não verificável)",
                repetir=False,
            )
        if esperado > max_bytes:
            raise _Falha(
                f"arquivo de {esperado} bytes excede o limite de {max_bytes}",
                repetir=False,
            )
        resumo = hashlib.sha256()
        recebido = 0
        with destino.open("wb") as saida:
            while bloco := resposta.read(TAMANHO_BLOCO):
                recebido += len(bloco)
                if recebido > max_bytes:
                    raise _Falha("recebeu mais bytes que o limite", repetir=False)
                resumo.update(bloco)
                saida.write(bloco)
    if recebido != esperado:
        raise _Falha(
            f"download incompleto: {recebido} de {esperado} bytes", repetir=True
        )
    return recebido, resumo.hexdigest()


def _validar_pdf(caminho: Path) -> None:
    """Confere cabeçalho e abertura. NÃO detecta truncamento (ver módulo)."""
    with caminho.open("rb") as arquivo:
        if arquivo.read(len(PDF_ASSINATURA)) != PDF_ASSINATURA:
            raise _Falha("o conteúdo não é um PDF", repetir=False)
    problema = ""
    try:
        with pymupdf.open(caminho) as doc:
            if doc.needs_pass:
                problema = "PDF protegido por senha"
            elif doc.page_count == 0:
                problema = "PDF sem páginas"
    except Exception as erro:
        problema = f"PDF não abre: {type(erro).__name__}: {erro}"
    # Levantado FORA do except: no Windows, a exceção do PyMuPDF segura o
    # arquivo aberto enquanto estiver viva, e isso impediria apagar o ".part".
    if problema:
        raise _Falha(problema, repetir=False)


def _remover(caminho: Path) -> None:
    """Apaga o arquivo parcial. No Windows, um identificador ainda aberto
    (WinError 32) é liberado por uma coleta de lixo; se mesmo assim falhar, o
    ".part" fica e será sobrescrito na próxima tentativa."""
    try:
        caminho.unlink(missing_ok=True)
    except PermissionError:
        gc.collect()
        try:
            caminho.unlink(missing_ok=True)
        except OSError as erro:
            log.warning("%s | não foi possível apagar o arquivo parcial: %s", caminho.name, erro)


def _baixar_um(
    caderno: Caderno,
    dia: date,
    pasta: Path,
    manifesto: dict[str, dict[str, Any]],
    abrir: Abridor,
    esperar: Callable[[float], None],
    tentativas: int,
    max_bytes: int,
) -> ResultadoDownload:
    url = caderno.url(dia)
    _validar_url(url)
    nome = caderno.nome_arquivo(dia)
    final = pasta / nome
    parcial = pasta / (nome + ".part")

    def resultado(status: StatusDownload, detalhe: str = "") -> ResultadoDownload:
        caminho = final if status is StatusDownload.BAIXADO else None
        return ResultadoDownload(caderno, dia, status, caminho, detalhe)

    for tentativa in range(1, tentativas + 1):
        ultima = tentativa == tentativas
        try:
            tamanho, sha256 = _receber(url, parcial, abrir, max_bytes)
            _validar_pdf(parcial)
        except urllib.error.HTTPError as erro:
            _remover(parcial)
            if erro.code in (403, 404):
                return resultado(StatusDownload.SEM_EDICAO, f"HTTP {erro.code}")
            if erro.code == HTTP_DEVAGAR:
                return resultado(StatusDownload.FALHA, f"HTTP {HTTP_DEVAGAR}: {erro.reason}")
            if erro.code >= 500 and not ultima:
                esperar(max(ESPERA_ENTRE_TENTATIVAS * tentativa, _espera_pedida(erro)))
                continue
            return resultado(StatusDownload.FALHA, f"HTTP {erro.code}: {erro.reason}")
        except _Falha as falha:
            _remover(parcial)
            if falha.repetir and not ultima:
                esperar(ESPERA_ENTRE_TENTATIVAS * tentativa)
                continue
            return resultado(StatusDownload.FALHA, str(falha))
        except urllib.error.URLError as erro:  # não conectou: DNS, timeout, firewall, SSL
            _remover(parcial)
            if tentativa < min(tentativas, TENTATIVAS_SEM_CONEXAO):
                esperar(ESPERA_ENTRE_TENTATIVAS * tentativa)
                continue
            return resultado(
                StatusDownload.SEM_CONEXAO, f"{type(erro.reason).__name__}: {erro.reason}"
            )
        except KeyboardInterrupt:
            _remover(parcial)  # Ctrl+C não deixa .part para trás
            raise
        except (OSError, http.client.HTTPException) as erro:  # queda no meio do download, disco
            _remover(parcial)
            if not ultima:
                esperar(ESPERA_ENTRE_TENTATIVAS * tentativa)
                continue
            return resultado(StatusDownload.FALHA, f"{type(erro).__name__}: {erro}")
        os.replace(parcial, final)
        manifesto[nome] = {
            "url": url,
            "bytes": tamanho,
            "sha256": sha256,
            "baixado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        return resultado(StatusDownload.BAIXADO)
    return resultado(StatusDownload.FALHA, "sem tentativas")  # inalcançável com tentativas >= 1


# ----------------------------------------------------------------------------
# Período
# ----------------------------------------------------------------------------


def _espera_pedida(erro: urllib.error.HTTPError) -> float:
    """O Retry-After da resposta, em segundos (só a forma em segundos), até ESPERA_MAXIMA_PEDIDA;
    0 sem ele."""
    valor = (erro.headers.get("Retry-After") if erro.headers else None) or ""
    try:
        return min(max(float(valor.strip()), 0.0), ESPERA_MAXIMA_PEDIDA)
    except ValueError:
        return 0.0


def pediu_para_ir_devagar(res: ResultadoDownload) -> bool:
    return res.status is StatusDownload.FALHA and res.detalhe.startswith(f"HTTP {HTTP_DEVAGAR}")


def dias_do_periodo(inicio: date, fim: date) -> list[date]:
    """Enumere dias inclusivos, recusando intervalo invertido ou maior que um ano."""
    if inicio > fim:
        raise ErroCaptura(f"período invertido: {inicio} é posterior a {fim}")
    total = (fim - inicio).days + 1
    if total > MAX_DIAS:
        raise ErroCaptura(
            f"período de {total} dias excede o máximo de {MAX_DIAS}; divida em partes"
        )
    return [inicio + timedelta(days=i) for i in range(total)]


def _apagado(entrada: object, caminho: Path) -> bool:
    """A entrada do manifesto é de um caderno que a limpeza apagou e que não voltou à pasta."""
    return isinstance(entrada, dict) and bool(entrada.get("apagado_em")) and not caminho.exists()


def baixar_cadernos(
    inicio: date,
    fim: date,
    pasta_cadernos: Path,
    *,
    cadernos: tuple[Caderno, ...] = CADERNOS_ATIVOS,
    simular: bool = False,
    abrir: Abridor | None = None,
    esperar: Callable[[float], None] | None = None,
    tentativas: int = TENTATIVAS,
    max_bytes: int = MAX_BYTES,
    pausa: float = PAUSA_ENTRE_REQUISICOES,
    variacao_da_pausa: float = 0.0,
    proxy: str | None = None,
    ssl_estrito: bool = True,
    parar_apos_403_seguidos: int | None = None,
    rebaixar_apagados: bool = False,
) -> list[ResultadoDownload]:
    """Baixa os cadernos do período (inclusive) para `pasta_cadernos`.

    O caderno que está no manifesto não é baixado de novo, nem o que a limpeza apagou
    (`apagado_em`). Com `rebaixar_apagados` (montar uma base nova a partir dos meses já limpos,
    decisão de 29/12/2026), o apagado que não está na pasta é baixado outra vez, e a entrada
    dele no manifesto é refeita pelo download.

    Em simulação não há rede nem escrita: apenas indica o que seria baixado.
    Falhas de um caderno não interrompem os demais, exceto a falta de conexão:
    depois de LIMITE_SEM_CONEXAO cadernos seguidos sem conexão, o restante do
    período é cancelado (senão cada caderno custaria minutos de espera).
    Com `parar_apos_403_seguidos`, o restante do período também é cancelado
    quando esse número de dias com edição seguidos responde só 403 (possível
    bloqueio: insistir só piora), e na primeira resposta HTTP 429 (o servidor pediu para ir mais
    devagar). Antes de cancelar, o caderno mais recente que o servidor entregou no período é
    pedido de novo (`_servidor_ainda_entrega`): se vier, é lacuna do S3, não bloqueio, e o
    download segue (decisão de 30/12/2026: o S3 não tem 02 a 16/04/2004, 11 dias com edição,
    nem 20/04 a 07/05/2004, e entrega 01/04 e 17/04; acervo.sdoe.com.br não tem 2004).

    Entre um pedido e o seguinte, espera `pausa` segundos mais um acréscimo sorteado entre 0 e
    `variacao_da_pausa` (a rodada automática usa os dois: pedidos num ritmo de pessoa, não de robô
    martelando o servidor). Um pedido por vez, nunca em paralelo.
    """
    dias = dias_do_periodo(inicio, fim)
    tentativas = max(1, tentativas)
    esperar = esperar or time.sleep  # resolvido na chamada (facilita testar)
    caminho_manifesto = pasta_cadernos / NOME_MANIFESTO
    manifesto = _ler_manifesto(caminho_manifesto)
    if not simular:
        pasta_cadernos.mkdir(parents=True, exist_ok=True)
        if abrir is None:
            abrir = criar_abridor(proxy=proxy, ssl_estrito=ssl_estrito)
            if not ssl_estrito:
                log.warning(
                    "SSL_ESTRITO desligado: certificados sem Authority Key Identifier "
                    "são aceitos. A cadeia e o nome do servidor continuam verificados."
                )
            if proxy:
                destino = urlsplit(proxy)
                log.info("Usando o proxy %s:%s", destino.hostname, destino.port or "(porta padrão)")

    saida.bloco(log, f"CADERNOS ({len(dias)} dia(s) x {len(cadernos)} caderno(s) por dia)")
    resultados: list[ResultadoDownload] = []
    houve_requisicao = False
    sem_conexao_seguidos = 0
    seguidos_403 = 0
    devagar = False
    prova: ResultadoDownload | None = None  # o caderno mais recente que o servidor entregou

    def e_lacuna() -> bool:
        """Pede `prova` de novo; se vier, anota os dias só com 403 da sequência como lacuna."""
        if prova is None or simular:
            return False
        esperar(pausa + (random.uniform(0.0, variacao_da_pausa) if variacao_da_pausa > 0 else 0.0))
        if not _servidor_ainda_entrega(abrir, prova.caderno.url(prova.dia)):  # type: ignore[arg-type]
            return False
        nota = f"HTTP 403 (lacuna: o servidor ainda entrega o caderno de {prova.dia:%d/%m/%Y})"
        for i, r in enumerate(resultados):  # depois de `prova`, nenhum dia teve caderno encontrado
            if r.dia > prova.dia and r.status is StatusDownload.SEM_EDICAO and r.detalhe == "HTTP 403":
                resultados[i] = replace(r, detalhe=nota)
        log.info(
            "%d dias com edição seguidos (até %s) responderam só 403, mas o servidor ainda entrega o "
            "caderno de %s: é falta desses dias no servidor (lacuna), não bloqueio. O download segue.",
            seguidos_403, resultados[-1].dia, prova.dia,
        )
        return True

    for dia in dias:
        if sem_conexao_seguidos >= LIMITE_SEM_CONEXAO or devagar:
            break
        if parar_apos_403_seguidos and seguidos_403 >= parar_apos_403_seguidos and e_lacuna():
            seguidos_403 = 0
        if parar_apos_403_seguidos and seguidos_403 >= parar_apos_403_seguidos:
            log.error(
                "%d dias com edição seguidos (até %s) responderam só 403: o restante do "
                "período (a partir de %s) foi cancelado por possível bloqueio do servidor. "
                "Espere algumas horas (ou até amanhã) e rode de novo; o que já foi baixado "
                "continua no manifesto.",
                seguidos_403, resultados[-1].dia, dia,
            )
            break
        inicio_do_dia = len(resultados)
        for caderno in cadernos:
            if sem_conexao_seguidos >= LIMITE_SEM_CONEXAO or devagar:
                break
            nome = caderno.nome_arquivo(dia)
            if nome in manifesto and not (rebaixar_apagados and _apagado(manifesto[nome], pasta_cadernos / nome)):
                res = ResultadoDownload(caderno, dia, StatusDownload.JA_BAIXADO)
            elif simular:
                _validar_url(caderno.url(dia))
                res = ResultadoDownload(
                    caderno, dia, StatusDownload.SIMULADO, detalhe=caderno.url(dia)
                )
            else:
                if houve_requisicao:
                    esperar(pausa + (random.uniform(0.0, variacao_da_pausa) if variacao_da_pausa > 0 else 0.0))
                houve_requisicao = True
                res = _baixar_um(
                    caderno, dia, pasta_cadernos, manifesto, abrir,  # type: ignore[arg-type]
                    esperar, tentativas, max_bytes,
                )
                if res.status is StatusDownload.BAIXADO:
                    _gravar_manifesto(caminho_manifesto, manifesto)
                if res.status is StatusDownload.SEM_CONEXAO:
                    sem_conexao_seguidos += 1
                else:
                    sem_conexao_seguidos = 0
                if pediu_para_ir_devagar(res):
                    devagar = True
                    log.error(
                        "%s respondeu HTTP %d (pediu para ir mais devagar): o restante do período foi "
                        "cancelado. Espere algumas horas antes de rodar de novo; o que já foi baixado "
                        "continua no manifesto.", urlsplit(caderno.url(dia)).hostname, HTTP_DEVAGAR,
                    )
            nivel = (
                logging.ERROR if res.status is StatusDownload.FALHA
                else logging.WARNING if res.status is StatusDownload.SEM_CONEXAO
                else logging.INFO
            )
            log.log(nivel, "%s | %s | %s", nome, res.status.value, res.detalhe or caderno.url(dia))
            resultados.append(res)
            if res.status in _ENCONTRADO:
                prova = res
        do_dia = resultados[inicio_do_dia:]
        if do_dia and dia.weekday() in DIAS_COM_EDICAO:
            seguidos_403 = seguidos_403 + 1 if _so_403(do_dia) else 0
            if seguidos_403 == LIMITE_403_SEGUIDOS:
                log.warning(
                    "%d dias com edição seguidos (até %s) responderam só 403: pode ser bloqueio "
                    "do servidor. Se continuar, interrompa (Ctrl+C) e tente de novo amanhã; "
                    "esses dias não vão para o manifesto e serão consultados outra vez.",
                    seguidos_403, dia,
                )

    if (parar_apos_403_seguidos and LIMITE_403_SEGUIDOS <= seguidos_403 < parar_apos_403_seguidos
            and not devagar and sem_conexao_seguidos < LIMITE_SEM_CONEXAO):
        e_lacuna()  # a sequência que chega ao fim do período, sem um dia encontrado depois
    if sem_conexao_seguidos >= LIMITE_SEM_CONEXAO:
        log.error(
            "Sem conexão com %s em %d cadernos seguidos: o restante do período foi "
            "cancelado. Se o navegador abre o link, a rede provavelmente exige proxy "
            "para o Python (informe-o em HTTPS_PROXY no .env) ou bloqueia o python.exe. "
            "O que já foi baixado continua no manifesto.",
            urlsplit(resultados[-1].caderno.url(resultados[-1].dia)).hostname,
            sem_conexao_seguidos,
        )
    _avisar_se_nada_encontrado(resultados)
    _avisar_se_muitos_403(resultados)
    return resultados


_ENCONTRADO = (StatusDownload.BAIXADO, StatusDownload.JA_BAIXADO)
PDF_ASSINATURA = b"%PDF-"


def _servidor_ainda_entrega(abrir: Abridor, url: str) -> bool:
    """Se o servidor entrega `url` (um caderno que já entregou): lê só o começo do PDF, sem gravar
    nada. Qualquer erro (403 inclusive) é não: aí os 403 seguidos podem ser bloqueio."""
    _validar_url(url)
    try:
        with abrir(url) as resposta:
            return resposta.status == 200 and resposta.read(len(PDF_ASSINATURA)) == PDF_ASSINATURA
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
        return False


def _so_403(do_dia: list[ResultadoDownload]) -> bool:
    """O dia não trouxe nenhum caderno e o servidor respondeu 403 a pelo menos um."""
    return not any(r.status in _ENCONTRADO for r in do_dia) and any(
        r.status is StatusDownload.SEM_EDICAO and r.detalhe == "HTTP 403" for r in do_dia
    )


def dias_com_edicao_so_403(resultados: list[ResultadoDownload]) -> tuple[list[date], int, int]:
    """Dias com edição esperada (terça a sábado) que só tiveram 403, quantos dias com
    edição esperada foram consultados e a maior sequência seguida de dias só com 403."""
    por_dia: dict[date, list[ResultadoDownload]] = {}
    for r in resultados:
        if r.dia.weekday() in DIAS_COM_EDICAO:
            por_dia.setdefault(r.dia, []).append(r)
    so_403: list[date] = []
    maior = seguidos = 0
    for dia in sorted(por_dia):
        if _so_403(por_dia[dia]):
            so_403.append(dia)
            seguidos += 1
            maior = max(maior, seguidos)
        else:
            seguidos = 0
    return so_403, len(por_dia), maior


def lacunas(resultados: list[ResultadoDownload]) -> list[date]:
    """Os dias de cada sequência de LIMITE_403_SEGUIDOS ou mais dias com edição só com 403 que
    termina num dia com caderno encontrado: é o S3 sem aqueles dias (ele responde 403 ao arquivo
    que não existe), não bloqueio, porque o servidor voltou a entregar logo depois. Acervo real:
    21 a 27/02/2004, a semana do Carnaval, faltam no S3, e 28/02 está lá (rodada automática de
    30/12/2026, parada por "possível bloqueio" em 2004-02)."""
    por_dia: dict[date, list[ResultadoDownload]] = {}
    for r in resultados:
        if r.dia.weekday() in DIAS_COM_EDICAO:
            por_dia.setdefault(r.dia, []).append(r)
    achados: list[date] = []
    sequencia: list[date] = []
    for dia in sorted(por_dia):
        if _so_403(por_dia[dia]):
            sequencia.append(dia)
            continue
        if len(sequencia) >= LIMITE_403_SEGUIDOS and any(r.status in _ENCONTRADO for r in por_dia[dia]):
            achados += sequencia
        sequencia = []
    return achados


def _sem_lacunas(resultados: list[ResultadoDownload]) -> list[ResultadoDownload]:
    fora = set(lacunas(resultados))
    return [r for r in resultados if r.dia not in fora]


def suspeita_de_bloqueio(resultados: list[ResultadoDownload]) -> str:
    """Descrição do padrão de 403 que sugere bloqueio do servidor, ou "" se não há
    (3+ dias com edição seguidos só com 403, ou 25%+ desses dias, no mínimo 5). As `lacunas`
    (uma sequência dessas seguida de um dia com caderno) não contam."""
    if any(pediu_para_ir_devagar(r) for r in resultados):
        return f"o servidor respondeu HTTP {HTTP_DEVAGAR} (Too Many Requests: pediu para ir mais devagar)"
    so_403, consultados, maior_sequencia = dias_com_edicao_so_403(_sem_lacunas(resultados))
    if not so_403:
        return ""
    proporcao = len(so_403) / consultados
    if maior_sequencia < LIMITE_403_SEGUIDOS and (
        len(so_403) < MINIMO_DIAS_403 or proporcao < PROPORCAO_MAXIMA_403
    ):
        return ""
    return (
        f"{len(so_403)} de {consultados} dias com edição (terça a sábado) responderam só 403 "
        f"({proporcao:.0%}; maior sequência: {maior_sequencia} dias seguidos)"
    )


def _avisar_se_muitos_403(resultados: list[ResultadoDownload]) -> None:
    descricao = suspeita_de_bloqueio(resultados)
    if not descricao or any(pediu_para_ir_devagar(r) for r in resultados):  # o 429 já foi avisado
        return
    so_403 = dias_com_edicao_so_403(_sem_lacunas(resultados))[0]
    log.warning(
        "POSSÍVEL BLOQUEIO: %s. Feriados explicam 1 ou 2 por mês, não isso. Espere algumas "
        "horas (ou até amanhã), reduza o volume e rode o mesmo período de novo: esses dias "
        "não estão no manifesto. Dias: %s",
        descricao, ", ".join(f"{d:%d/%m/%Y}" for d in so_403),
    )


def _avisar_se_nada_encontrado(resultados: list[ResultadoDownload]) -> None:
    sem_edicao = sum(r.status is StatusDownload.SEM_EDICAO for r in resultados)
    encontrados = sum(
        r.status in (StatusDownload.BAIXADO, StatusDownload.JA_BAIXADO) for r in resultados
    )
    # 5 ou mais respostas "sem edição" e nenhum caderno encontrado: provável
    # padrão de URL errado ou bloqueio, não ausência real de publicações.
    if encontrados == 0 and sem_edicao >= 5:
        log.warning(
            "Nenhum caderno encontrado em %d consultas (403/404). Confira o padrão "
            "da URL em captura.py com um caderno recente do site da CEPE.",
            sem_edicao,
        )