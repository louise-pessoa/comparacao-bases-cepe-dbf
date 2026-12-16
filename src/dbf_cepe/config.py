"""Configuração do pipeline: pastas de trabalho e variáveis do .env."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from dotenv import dotenv_values

from dbf_cepe.proxy import VALOR_AUTOMATICO

# Raiz do repositório (src/dbf_cepe/config.py -> ../..): onde ficam o .env e, por padrão, dados/.
RAIZ = Path(__file__).resolve().parents[2]

_UNIDADE_WINDOWS = re.compile(r"^[A-Za-z]:[\\/]")


class ErroConfiguracao(Exception):
    """Configuração ausente ou inválida."""


# OCR_ATIVO: "auto" liga o OCR se o Tesseract for encontrado; "sim" exige o Tesseract;
# "nao" desliga (o pipeline se comporta como antes do OCR).
OCR_AUTO, OCR_SIM, OCR_NAO = "auto", "sim", "nao"
# Limites contra PDF defeituoso ou malicioso: a imagem de uma página a 600 dpi já tem
# dezenas de milhões de pixels.
DPI_MINIMO, DPI_MAXIMO = 150, 600
# Tratamento da imagem antes do OCR (OCR_PRE_PROCESSAMENTO; ver leitura/ocr.py).
PRE_PROCESSAMENTOS = ("nenhum", "binarizar", "limpar")
# Idioma do Tesseract: só nomes de arquivo .traineddata ("por", "por+eng"). Vai para
# a linha de comando do Tesseract, então nada além disso é aceito.
_IDIOMA_DO_TESSERACT = re.compile(r"^[a-z_]{3,20}(?:\+[a-z_]{3,20}){0,3}$")


@dataclass(frozen=True)
class ConfiguracaoOcr:
    """Variáveis OCR_* do .env (ver docs/plano_ocr.md). As confianças vêm da calibração de
    19/11/2026 (fase 2): palavra com confiança 90 ou mais erra até 2,9%; abaixo, 10% ou mais."""
    ativo: str = OCR_AUTO
    tesseract_cmd: Path | None = None  # None: procura "tesseract" no PATH
    # Pasta com os .traineddata (OCR_TESSDATA). None: a do próprio Tesseract. Serve para quem
    # não pode gravar na pasta do Tesseract (Program Files exige administrador).
    tessdata: Path | None = None
    # Tratamento da imagem antes do OCR: "nenhum", "binarizar" ou "limpar" (ver leitura/ocr.py).
    pre_processamento: str = "nenhum"
    idioma: str = "por"
    dpi: int = 300
    timeout: int = 120  # segundos por página
    # Páginas do acervo digitalizado lidas ao mesmo tempo (OCR_PROCESSOS). 0: metade dos
    # processadores lógicos (ferramentas/acervo_sdoe.py, processos_do_ocr).
    processos: int = 0
    confianca_media: float = 95.0
    confianca_critica: float = 90.0
    similaridade_duplicata: float = 0.95
    gravar_na_base: bool = False  # piloto: só vira True depois de conferido à mão
    # Anos (da publicação) com digitalização ruim na base: ali vale a regra do período ruim
    # (comparacao_ocr.decidir_em_periodo_ruim). Decisão de 26/11/2026, medida em 2020.
    periodo_ruim: tuple[tuple[int, int], ...] = ((2018, 2020),)
    # Releitura dos números que divergem (OCR_RELEITURA): o recorte do número é lido de novo
    # pelo Tesseract (só algarismos, mais resolução) e pelo RapidOCR (leitura/releitura.py).
    # Desligada até a medição nos pares de 2020 (decisão de 11/12/2026).
    releitura: bool = False

    def em_periodo_ruim(self, ano: int | None) -> bool:
        return ano is not None and any(inicio <= ano <= fim for inicio, fim in self.periodo_ruim)


@dataclass(frozen=True)
class ConfiguracaoGithub:
    """Variáveis NOTIFICACAO_GITHUB_* do .env: onde o download automático do lote histórico e a
    rotina diária comentam o começo e o fim de cada execução (ferramentas/notificacao_github.py),
    cada um na sua issue."""
    repositorio: str  # dono/nome, ex.: louise-pessoa/comparacao-bases-cepe-dbf
    token: str = field(repr=False)  # nunca vai para o log nem para a tela
    issue: int | None = None  # download automático; None: ainda não criada (--criar-issue)
    issue_rotina: int | None = None  # rotina diária; None: ainda não criada (--criar-issue --rotina)
    issue_manual: int | None = None  # meses para baixar à mão; None: ainda não criada (--criar-issue --manual)


@dataclass(frozen=True)
class Configuracao:
    """Concentre pastas, proxy e política TLS usados pelas etapas do pipeline."""
    pasta_temp: Path  # área temporária: um ato por PDF, lido pela etapa 2
    pasta_cadernos: Path  # etapa 1: cadernos (PDF completo do dia) baixados da CEPE
    pasta_erros: Path  # revisão manual
    pasta_ocr: Path  # "leitura tesseract": PDFs de imagem
    pasta_normalizados: Path  # saída local da etapa 4, antes de ir para a DBF
    pasta_logs: Path
    pasta_dbf: Path | None  # base oficial da DBF; obrigatória para executar
    proxy_https: str | None = None  # proxy da rede: http://127.0.0.1:9000 ou "auto"
    ssl_estrito: bool = True  # False: aceita certificado de cadeia sem Authority Key Identifier
    # Endereço de HTTPS_PROXY vindo do ambiente quando ele sobrepõe um valor diferente do
    # .env (a captura avisa; senha, se houver, não é guardada aqui).
    proxy_do_ambiente: str | None = None
    # Republicação: pasta LOCAL dos PDFs "(conferir duplicata)" e registro das
    # publicações gravadas. None = ao lado de PASTA_TEMP ("dados/conferir duplicata"
    # e "dados/registro_publicacoes.json" com a configuração padrão).
    pasta_conferir_duplicata: Path | None = None
    arquivo_registro: Path | None = None
    # `--conferir`: cópia de cada arquivo da base substituído pelo texto do Diário.
    pasta_substituidos: Path | None = None
    # Cache do OCR (derivado; pode ser apagado). Nunca dentro da base da DBF.
    pasta_cache_ocr: Path | None = None
    ocr: ConfiguracaoOcr = field(default_factory=ConfiguracaoOcr)
    # ROTINA_DIARIA_ATIVA: a rotina do Agendador (ferramentas/rotina_diaria.py) só roda com sim,
    # depois de o histórico estar em dia. Desligada, cada execução termina sem fazer nada.
    rotina_diaria_ativa: bool = False
    # NOTIFICACAO_GITHUB_*: None (sem token) desliga a notificação.
    github: ConfiguracaoGithub | None = None

    @property
    def cache_ocr(self) -> Path:
        return self.pasta_cache_ocr or self.pasta_temp.parent / "cache ocr"

    @property
    def substituidos(self) -> Path:
        return self.pasta_substituidos or self.pasta_temp.parent / "substituidos"

    @property
    def conferir_duplicata(self) -> Path:
        return self.pasta_conferir_duplicata or self.pasta_temp.parent / "conferir duplicata"

    @property
    def registro(self) -> Path:
        return self.arquivo_registro or self.pasta_temp.parent / "registro_publicacoes.json"


def _resolver_caminho(variavel: str, valor: str) -> Path:
    # Caminho de unidade do Windows (G:\...) rodando em Linux/WSL2 viraria,
    # em silêncio, uma pasta relativa estranha dentro do projeto.
    if os.name != "nt" and _UNIDADE_WINDOWS.match(valor):
        raise ErroConfiguracao(
            f"{variavel}={valor!r} é um caminho do Windows, mas o script está "
            "rodando em Linux/WSL2. Use o caminho montado, por exemplo "
            "/mnt/g/... (monte o drive com: sudo mount -t drvfs G: /mnt/g)."
        )
    caminho = Path(valor).expanduser()
    return caminho if caminho.is_absolute() else RAIZ / caminho


def _pastas_nomeadas(cfg: Configuracao) -> list[tuple[str, Path]]:
    pastas = [
        ("PASTA_TEMP", cfg.pasta_temp),
        ("PASTA_CADERNOS", cfg.pasta_cadernos),
        ("PASTA_ERROS", cfg.pasta_erros),
        ("PASTA_OCR", cfg.pasta_ocr),
        ("PASTA_NORMALIZADOS", cfg.pasta_normalizados),
        ("PASTA_LOGS", cfg.pasta_logs),
        ("PASTA_CONFERIR_DUPLICATA", cfg.conferir_duplicata),
        ("PASTA_SUBSTITUIDOS", cfg.substituidos),
        ("PASTA_CACHE_OCR", cfg.cache_ocr),
    ]
    if cfg.pasta_dbf is not None:
        pastas.append(("PASTA_DBF", cfg.pasta_dbf))
    return pastas


def _partes(caminho: Path) -> tuple[str, ...]:
    # resolve(): segue atalhos e elimina "..". casefold(): o G: (Windows) não
    # diferencia maiúsculas de minúsculas, então "DBF" e "dbf" são a mesma pasta.
    return tuple(parte.casefold() for parte in caminho.resolve().parts)


def _se_sobrepoem(a: Path, b: Path) -> bool:
    """True se as pastas são a mesma ou se uma está dentro da outra.

    Compara por componentes do caminho, não por texto: "dbf" e "dbf2" são
    pastas irmãs.
    """
    partes_a, partes_b = _partes(a), _partes(b)
    menor = min(len(partes_a), len(partes_b))
    return partes_a[:menor] == partes_b[:menor]


_MES_DO_HISTORICO = re.compile(r"^\d{4}-\d{2}$")


def _recusar_mes_fora_do_ano(pasta_cadernos: Path) -> None:
    """PASTA_CADERNOS=dados/historico/AAAA-MM é o formato antigo do lote histórico: o mês fica
    fora da pasta do ano e, se o mês já existe em dados/historico/AAAA/AAAA-MM, é baixado de novo
    numa segunda pasta (decisão de 17/11/2026; caso de 2010-09 e 2010-10)."""
    if pasta_cadernos.parent.name.casefold() == "historico" and _MES_DO_HISTORICO.match(pasta_cadernos.name):
        certa = pasta_cadernos.parent / pasta_cadernos.name[:4] / pasta_cadernos.name
        raise ErroConfiguracao(
            f"PASTA_CADERNOS={pasta_cadernos} é uma pasta de mês fora da pasta do ano. Use {certa} "
            "(no PowerShell: $pasta = \"dados\\historico\\$($mes.Substring(0,4))\\$mes\"). "
            "Para juntar uma pasta assim que já exista: python -m ferramentas.lote_historico --reorganizar"
        )


def validar_configuracao(cfg: Configuracao) -> None:
    """Recusa pastas iguais ou aninhadas (a da DBF e as de trabalho).

    Principal risco: com PASTA_TEMP igual à pasta da DBF, todo decreto da base
    seria visto como "já existe na DBF" e apagado.
    """
    _recusar_mes_fora_do_ano(cfg.pasta_cadernos)
    pastas = _pastas_nomeadas(cfg)
    conflitos = [
        f"{nome_a} ({pasta_a}) e {nome_b} ({pasta_b})"
        for i, (nome_a, pasta_a) in enumerate(pastas)
        for nome_b, pasta_b in pastas[i + 1 :]
        if _se_sobrepoem(pasta_a, pasta_b)
    ]
    # O registro é um arquivo: só não pode ficar DENTRO da base da DBF.
    if cfg.pasta_dbf is not None and _partes(cfg.registro)[: len(_partes(cfg.pasta_dbf))] == _partes(cfg.pasta_dbf):
        conflitos.append(f"REGISTRO_PUBLICACOES ({cfg.registro}) e PASTA_DBF ({cfg.pasta_dbf})")
    if conflitos:
        raise ErroConfiguracao(
            "As pastas configuradas não podem ser iguais nem ficar uma dentro "
            "da outra:\n"
            + "\n".join(f"  - {conflito}" for conflito in conflitos)
            + "\nPastas sobrepostas podem misturar PDFs de trabalho com a base "
            "da DBF e levar o script a apagar decretos dela (o descarte é "
            "definitivo). Corrija o .env."
        )


_REPOSITORIO_GITHUB = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")


def _ler_github(valores: dict[str, str | None]) -> ConfiguracaoGithub | None:
    """Sem NOTIFICACAO_GITHUB_TOKEN, a notificação fica desligada (as outras duas são ignoradas)."""
    token = (valores.get("NOTIFICACAO_GITHUB_TOKEN") or "").strip()
    if not token:
        return None
    repositorio = (valores.get("NOTIFICACAO_GITHUB_REPOSITORIO") or "").strip()
    if not _REPOSITORIO_GITHUB.match(repositorio) or repositorio.endswith((".", "/")):
        raise ErroConfiguracao(
            f"NOTIFICACAO_GITHUB_REPOSITORIO={repositorio!r} é inválido. Use dono/nome "
            "(ex.: louise-pessoa/comparacao-bases-cepe-dbf), ou apague NOTIFICACAO_GITHUB_TOKEN para "
            "desligar a notificação."
        )
    return ConfiguracaoGithub(
        repositorio=repositorio, token=token,
        issue=_ler_issue(valores, "NOTIFICACAO_GITHUB_ISSUE", ""),
        issue_rotina=_ler_issue(valores, "NOTIFICACAO_GITHUB_ISSUE_ROTINA", " --rotina"),
        issue_manual=_ler_issue(valores, "NOTIFICACAO_GITHUB_ISSUE_MANUAL", " --manual"),
    )


def _ler_issue(valores: dict[str, str | None], variavel: str, opcao: str) -> int | None:
    bruto = (valores.get(variavel) or "").strip().lstrip("#")
    if bruto and not (bruto.isdigit() and int(bruto) > 0):
        raise ErroConfiguracao(
            f"{variavel}={bruto!r} é inválido. Use o número da issue (ex.: 52), ou deixe em branco e crie a "
            f"issue com python -m ferramentas.notificacao_github --criar-issue{opcao}."
        )
    return int(bruto) if bruto else None


def _ler_proxy(valor: str) -> str | None:
    valor = valor.strip()
    if not valor:
        return None
    if valor.casefold() == VALOR_AUTOMATICO:  # o proxy é descoberto no Windows a cada captura
        return VALOR_AUTOMATICO
    partes = urlsplit(valor)
    if partes.scheme not in ("http", "https") or not partes.hostname:
        raise ErroConfiguracao(
            f"HTTPS_PROXY={valor!r} é inválido. Use auto (descobre o proxy do Windows) "
            "ou o formato http://endereco:porta (por exemplo, http://127.0.0.1:9000)."
        )
    return valor


_VERDADEIRO = {"1", "true", "sim", "s", "yes", "y"}
_FALSO = {"0", "false", "nao", "não", "n", "no"}


def _ler_booleano(variavel: str, valor: str, padrao: bool) -> bool:
    texto = valor.strip().casefold()
    if not texto:
        return padrao
    if texto in _VERDADEIRO:
        return True
    if texto in _FALSO:
        return False
    raise ErroConfiguracao(
        f"{variavel}={valor!r} é inválido. Use sim ou não (também aceita true/false, 1/0)."
    )


def _ler_numero(variavel: str, valor: str, padrao: float, minimo: float, maximo: float) -> float:
    texto = valor.strip().replace(",", ".")
    if not texto:
        return padrao
    try:
        numero = float(texto)
    except ValueError:
        numero = float("nan")
    if not minimo <= numero <= maximo:  # também recusa nan
        raise ErroConfiguracao(f"{variavel}={valor!r} é inválido. Use um número de {minimo:g} a {maximo:g}.")
    return numero


def _ler_pre_processamento(valor: str) -> str:
    texto = valor.strip().casefold() or "nenhum"
    if texto not in PRE_PROCESSAMENTOS:
        raise ErroConfiguracao(
            f"OCR_PRE_PROCESSAMENTO={valor!r} é inválido. Use {', '.join(PRE_PROCESSAMENTOS)}."
        )
    return texto


def _ler_ocr(valores: dict[str, str | None]) -> ConfiguracaoOcr:
    def valor(variavel: str) -> str:
        return (valores.get(variavel) or "").strip()

    ativo = valor("OCR_ATIVO").casefold().replace("ã", "a") or OCR_AUTO
    if ativo not in (OCR_AUTO, OCR_SIM, OCR_NAO):
        raise ErroConfiguracao(f"OCR_ATIVO={valor('OCR_ATIVO')!r} é inválido. Use auto, sim ou nao.")
    idioma = valor("OCR_IDIOMA") or "por"
    if not _IDIOMA_DO_TESSERACT.match(idioma):
        raise ErroConfiguracao(
            f"OCR_IDIOMA={idioma!r} é inválido. Use o nome do idioma do Tesseract, por exemplo por ou por+eng."
        )
    bruto_cmd = valor("TESSERACT_CMD")
    bruto_tessdata = valor("OCR_TESSDATA")
    return ConfiguracaoOcr(
        ativo=ativo,
        tesseract_cmd=_resolver_caminho("TESSERACT_CMD", bruto_cmd) if bruto_cmd else None,
        tessdata=_resolver_caminho("OCR_TESSDATA", bruto_tessdata) if bruto_tessdata else None,
        idioma=idioma,
        dpi=int(_ler_numero("OCR_DPI", valor("OCR_DPI"), 300, DPI_MINIMO, DPI_MAXIMO)),
        timeout=int(_ler_numero("OCR_TIMEOUT", valor("OCR_TIMEOUT"), 120, 10, 3600)),
        processos=int(_ler_numero("OCR_PROCESSOS", valor("OCR_PROCESSOS"), 0, 0, 64)),
        confianca_media=_ler_numero("OCR_CONFIANCA_MEDIA", valor("OCR_CONFIANCA_MEDIA"), 95, 0, 100),
        confianca_critica=_ler_numero("OCR_CONFIANCA_CRITICA", valor("OCR_CONFIANCA_CRITICA"), 90, 0, 100),
        similaridade_duplicata=_ler_numero(
            "OCR_SIMILARIDADE_DUPLICATA", valor("OCR_SIMILARIDADE_DUPLICATA"), 0.95, 0.5, 1
        ),
        gravar_na_base=_ler_booleano("OCR_GRAVAR_NA_BASE", valor("OCR_GRAVAR_NA_BASE"), False),
        pre_processamento=_ler_pre_processamento(valor("OCR_PRE_PROCESSAMENTO")),
        periodo_ruim=_ler_periodo_ruim(valores.get("OCR_PERIODO_RUIM")),
        releitura=_ler_booleano("OCR_RELEITURA", valor("OCR_RELEITURA"), False),
    )


_FAIXA_DE_ANOS = re.compile(r"(\d{4})(?:\s*-\s*(\d{4}))?")


def _ler_periodo_ruim(bruto: str | None) -> tuple[tuple[int, int], ...]:
    """OCR_PERIODO_RUIM: anos ou faixas separados por vírgula ("2018-2020", "2005,2018-2020");
    "nenhum" desliga; sem a variável (ou vazia), 2018-2020."""
    texto = (bruto or "").strip()
    if not texto:
        return ConfiguracaoOcr.periodo_ruim
    if texto.casefold() == "nenhum":
        return ()
    faixas = []
    for parte in texto.split(","):
        casamento = _FAIXA_DE_ANOS.fullmatch(parte.strip())
        if not casamento:
            raise ErroConfiguracao(
                f"OCR_PERIODO_RUIM={texto!r} é inválido. Use anos ou faixas separados por vírgula "
                "(ex.: 2018-2020 ou 2005,2018-2020) ou nenhum."
            )
        inicio = int(casamento[1])
        fim = int(casamento[2] or inicio)
        if fim < inicio:
            raise ErroConfiguracao(f"OCR_PERIODO_RUIM: a faixa {parte.strip()!r} termina antes de começar.")
        faixas.append((inicio, fim))
    return tuple(faixas)


def _ler_proxy_do_arquivo(arquivo_env: Path | None) -> str:
    return (dotenv_values(arquivo_env or RAIZ / ".env").get("HTTPS_PROXY") or "").strip()


def _sem_credenciais(proxy: str) -> str:
    """host:porta de um endereço de proxy, sem usuário nem senha."""
    partes = urlsplit(proxy)
    if not partes.hostname:
        return "(endereço inválido)"
    return f"{partes.hostname}:{partes.port}" if partes.port else partes.hostname


def carregar_configuracao(arquivo_env: Path | None = None) -> Configuracao:
    """Lê o .env (variáveis de ambiente reais têm precedência sobre ele)."""
    valores = {**dotenv_values(arquivo_env or RAIZ / ".env"), **os.environ}

    def pasta(variavel: str, padrao: str) -> Path:
        valor = (valores.get(variavel) or "").strip() or padrao
        return _resolver_caminho(variavel, valor)

    bruto_dbf = (valores.get("PASTA_DBF") or "").strip()
    do_arquivo = _ler_proxy_do_arquivo(arquivo_env)
    do_ambiente = (os.environ.get("HTTPS_PROXY") or "").strip()
    cfg = Configuracao(
        pasta_temp=pasta("PASTA_TEMP", "dados/pendentes"),
        pasta_cadernos=pasta("PASTA_CADERNOS", "dados/cadernos"),
        pasta_erros=pasta("PASTA_ERROS", "dados/erros"),
        pasta_ocr=pasta("PASTA_OCR", "dados/leitura tesseract"),
        pasta_normalizados=pasta("PASTA_NORMALIZADOS", "dados/normalizados"),
        pasta_logs=pasta("PASTA_LOGS", "logs"),
        pasta_conferir_duplicata=pasta("PASTA_CONFERIR_DUPLICATA", "dados/conferir duplicata"),
        arquivo_registro=pasta("REGISTRO_PUBLICACOES", "dados/registro_publicacoes.json"),
        pasta_substituidos=pasta("PASTA_SUBSTITUIDOS", "dados/substituidos"),
        pasta_cache_ocr=pasta("PASTA_CACHE_OCR", "dados/cache ocr"),
        ocr=_ler_ocr(valores),
        pasta_dbf=_resolver_caminho("PASTA_DBF", bruto_dbf) if bruto_dbf else None,
        proxy_https=_ler_proxy(valores.get("HTTPS_PROXY") or ""),
        ssl_estrito=_ler_booleano("SSL_ESTRITO", valores.get("SSL_ESTRITO") or "", True),
        rotina_diaria_ativa=_ler_booleano("ROTINA_DIARIA_ATIVA", valores.get("ROTINA_DIARIA_ATIVA") or "", False),
        github=_ler_github(valores),
        proxy_do_ambiente=(
            _sem_credenciais(do_ambiente)
            if do_ambiente and do_arquivo and do_ambiente.casefold() != do_arquivo.casefold()
            else None
        ),
    )
    validar_configuracao(cfg)
    return cfg


def configuracao_para_avisar(arquivo_env: Path | None = None) -> Configuracao:
    """Só o necessário para notificar no GitHub (e escrever o log) quando `carregar_configuracao`
    recusou o .env: NOTIFICACAO_GITHUB_*, HTTPS_PROXY, SSL_ESTRITO e PASTA_LOGS. Cada uma que também
    estiver inválida fica com o padrão (sem notificação, sem proxy, TLS estrito, "logs"), sem erro.
    As outras pastas são as padrão e não são validadas: não serve para rodar nenhuma etapa."""
    valores = {**dotenv_values(arquivo_env or RAIZ / ".env"), **os.environ}

    def ou_padrao(ler: Callable[[], Any], padrao: Any) -> Any:
        try:
            return ler()
        except ErroConfiguracao:
            return padrao

    return Configuracao(
        pasta_temp=RAIZ / "dados/pendentes", pasta_cadernos=RAIZ / "dados/cadernos", pasta_erros=RAIZ / "dados/erros",
        pasta_ocr=RAIZ / "dados/leitura tesseract", pasta_normalizados=RAIZ / "dados/normalizados",
        pasta_logs=ou_padrao(lambda: _resolver_caminho("PASTA_LOGS", (valores.get("PASTA_LOGS") or "").strip()
                                                       or "logs"), RAIZ / "logs"),
        pasta_dbf=None,
        proxy_https=ou_padrao(lambda: _ler_proxy(valores.get("HTTPS_PROXY") or ""), None),
        ssl_estrito=ou_padrao(lambda: _ler_booleano("SSL_ESTRITO", valores.get("SSL_ESTRITO") or "", True), True),
        github=ou_padrao(lambda: _ler_github(valores), None),
    )