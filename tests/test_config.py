"""Configuração: .env, caminhos relativos, caminho do Windows no Linux e pastas sobrepostas."""

from __future__ import annotations

import os

import pytest

from dbf_cepe.config import (
    RAIZ,
    Configuracao,
    ErroConfiguracao,
    carregar_configuracao,
    configuracao_para_avisar,
    validar_configuracao,
)


@pytest.fixture(autouse=True)
def sem_variaveis_do_projeto(monkeypatch):
    for variavel in (
        "PASTA_DBF",
        "PASTA_TEMP",
        "PASTA_CADERNOS",
        "PASTA_ERROS",
        "PASTA_OCR",
        "PASTA_NORMALIZADOS",
        "PASTA_LOGS",
        "HTTPS_PROXY",
        "https_proxy",
        "SSL_ESTRITO",
        "NOTIFICACAO_GITHUB_TOKEN",
        "NOTIFICACAO_GITHUB_REPOSITORIO",
        "NOTIFICACAO_GITHUB_ISSUE",
        "NOTIFICACAO_GITHUB_ISSUE_ROTINA",
        "NOTIFICACAO_GITHUB_ISSUE_MANUAL",
    ):
        monkeypatch.delenv(variavel, raising=False)


def test_padroes_sem_env(tmp_path):
    cfg = carregar_configuracao(tmp_path / "nao_existe.env")
    assert cfg.pasta_dbf is None
    assert cfg.pasta_temp == RAIZ / "dados/pendentes"
    assert cfg.pasta_ocr == RAIZ / "dados" / "leitura tesseract"


def test_le_o_env_com_espacos_no_caminho(tmp_path):
    # Caminho montado a partir do tmp_path: funciona no Windows e no Linux.
    pasta = tmp_path / "Meu Drive" / "DBF" / "Decretos"
    env = tmp_path / ".env"
    env.write_text(f"PASTA_DBF={pasta}\n", encoding="utf-8")
    cfg = carregar_configuracao(env)
    assert cfg.pasta_dbf == pasta


def test_caminho_relativo_e_resolvido_a_partir_da_raiz(tmp_path):
    env = tmp_path / ".env"
    env.write_text("PASTA_TEMP=entrada\n", encoding="utf-8")
    assert carregar_configuracao(env).pasta_temp == RAIZ / "entrada"


def test_variavel_de_ambiente_tem_precedencia_sobre_o_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(f"PASTA_DBF={tmp_path / 'do_env'}\n", encoding="utf-8")
    monkeypatch.setenv("PASTA_DBF", str(tmp_path / "do_ambiente"))
    assert carregar_configuracao(env).pasta_dbf == tmp_path / "do_ambiente"


@pytest.mark.skipif(os.name == "nt", reason="o alerta só vale fora do Windows")
def test_caminho_do_windows_no_linux_e_rejeitado(tmp_path):
    env = tmp_path / ".env"
    env.write_text("PASTA_DBF=G:\\Meu Drive\\DBF\n", encoding="utf-8")
    with pytest.raises(ErroConfiguracao, match="/mnt/g"):
        carregar_configuracao(env)


# ----------------------------------------------------------------------------
# Pastas sobrepostas: a DBF e as pastas de trabalho não podem coincidir nem
# ficar uma dentro da outra (o descarte de PDFs é definitivo).
# ----------------------------------------------------------------------------


def _cfg(tmp_path, **mudancas):
    pastas = dict(
        pasta_temp=tmp_path / "pendentes",
        pasta_cadernos=tmp_path / "cadernos",
        pasta_erros=tmp_path / "erros",
        pasta_ocr=tmp_path / "leitura tesseract",
        pasta_normalizados=tmp_path / "normalizados",
        pasta_logs=tmp_path / "logs",
        pasta_dbf=tmp_path / "dbf",
    )
    return Configuracao(**{**pastas, **mudancas})


def test_pastas_distintas_sao_aceitas(tmp_path):
    validar_configuracao(_cfg(tmp_path))


def test_padroes_do_projeto_nao_se_sobrepoem(tmp_path):
    # As pastas padrão (dados/..., logs) precisam coexistir com uma DBF qualquer.
    cfg = carregar_configuracao(tmp_path / "nao_existe.env")
    validar_configuracao(Configuracao(**{**cfg.__dict__, "pasta_dbf": tmp_path / "dbf"}))


def test_pastas_com_nome_parecido_nao_sao_sobreposicao(tmp_path):
    # "dbf" e "dbf2" começam igual como texto, mas são pastas irmãs.
    validar_configuracao(_cfg(tmp_path, pasta_temp=tmp_path / "dbf2"))


def test_sem_pasta_dbf_valida_so_as_de_trabalho(tmp_path):
    validar_configuracao(_cfg(tmp_path, pasta_dbf=None))
    with pytest.raises(ErroConfiguracao, match="PASTA_ERROS"):
        validar_configuracao(
            _cfg(tmp_path, pasta_dbf=None, pasta_erros=tmp_path / "pendentes")
        )


@pytest.mark.parametrize(
    "campo, relativo, citadas",
    [
        # trabalho x DBF: mesma pasta
        ("pasta_temp", "dbf", ("PASTA_TEMP", "PASTA_DBF")),
        ("pasta_normalizados", "dbf", ("PASTA_NORMALIZADOS", "PASTA_DBF")),
        # trabalho dentro da DBF
        ("pasta_temp", "dbf/pendentes", ("PASTA_TEMP", "PASTA_DBF")),
        ("pasta_erros", "dbf/erros", ("PASTA_ERROS", "PASTA_DBF")),
        ("pasta_logs", "dbf/logs", ("PASTA_LOGS", "PASTA_DBF")),
        # DBF dentro de uma pasta de trabalho
        ("pasta_dbf", "pendentes/dbf", ("PASTA_TEMP", "PASTA_DBF")),
        # trabalho x trabalho
        ("pasta_temp", "erros", ("PASTA_TEMP", "PASTA_ERROS")),
        ("pasta_ocr", "erros", ("PASTA_ERROS", "PASTA_OCR")),
        # o mesmo caminho escrito de outro jeito
        ("pasta_temp", "qualquer/../dbf", ("PASTA_TEMP", "PASTA_DBF")),
        ("pasta_temp", "DBF", ("PASTA_TEMP", "PASTA_DBF")),
    ],
)
def test_pastas_sobrepostas_sao_rejeitadas(tmp_path, campo, relativo, citadas):
    cfg = _cfg(tmp_path, **{campo: tmp_path / relativo})
    with pytest.raises(ErroConfiguracao) as erro:
        validar_configuracao(cfg)
    for nome in citadas:
        assert nome in str(erro.value)


@pytest.mark.skipif(os.name == "nt", reason="atalho simbólico exige privilégio no Windows")
def test_atalho_para_a_pasta_da_dbf_e_detectado(tmp_path):
    (tmp_path / "dbf").mkdir()
    (tmp_path / "atalho").symlink_to(tmp_path / "dbf", target_is_directory=True)
    with pytest.raises(ErroConfiguracao, match="PASTA_TEMP"):
        validar_configuracao(_cfg(tmp_path, pasta_temp=tmp_path / "atalho"))


def test_env_com_pastas_sobrepostas_e_rejeitado(tmp_path):
    base = tmp_path / "base"
    env = tmp_path / ".env"
    env.write_text(f"PASTA_DBF={base}\nPASTA_TEMP={base}\n", encoding="utf-8")
    with pytest.raises(ErroConfiguracao, match="PASTA_TEMP"):
        carregar_configuracao(env)


def test_pasta_dbf_referencia_e_opcional_e_lida_do_env(tmp_path):
    assert carregar_configuracao(tmp_path / "nao_existe.env").pasta_dbf_referencia is None
    env = tmp_path / ".env"
    env.write_text(f"PASTA_DBF={tmp_path / 'nova'}\nPASTA_DBF_REFERENCIA={tmp_path / 'dbf antiga'}\n", encoding="utf-8")
    assert carregar_configuracao(env).pasta_dbf_referencia == tmp_path / "dbf antiga"


@pytest.mark.parametrize("relativo", ["dbf", "dbf/antiga", "pendentes", "antiga/pendentes"])
def test_pasta_dbf_referencia_nao_se_sobrepoe_a_nenhuma_pasta(tmp_path, relativo):
    # Sobreposta à base nova ou a uma pasta de trabalho, a base da DBF poderia ser gravada ou limpa.
    referencia = tmp_path / relativo if not relativo.startswith("antiga/") else tmp_path / "antiga"
    ajustes = {"pasta_dbf_referencia": referencia}
    if relativo.startswith("antiga/"):
        ajustes["pasta_temp"] = tmp_path / relativo
    with pytest.raises(ErroConfiguracao, match="PASTA_DBF_REFERENCIA"):
        validar_configuracao(_cfg(tmp_path, **ajustes))


def test_registro_nao_fica_dentro_da_pasta_dbf_referencia(tmp_path):
    cfg = _cfg(tmp_path, pasta_dbf_referencia=tmp_path / "antiga", arquivo_registro=tmp_path / "antiga" / "r.json")
    with pytest.raises(ErroConfiguracao, match="REGISTRO_PUBLICACOES .* e PASTA_DBF_REFERENCIA"):
        validar_configuracao(cfg)
    validar_configuracao(_cfg(tmp_path, pasta_dbf_referencia=tmp_path / "antiga"))


def test_pasta_de_cadernos_tem_padrao_e_aceita_o_env(tmp_path):
    padrao = carregar_configuracao(tmp_path / "nao_existe.env")
    assert padrao.pasta_cadernos == RAIZ / "dados" / "cadernos"

    env = tmp_path / ".env"
    env.write_text("PASTA_CADERNOS=/dados/cadernos_cepe\n", encoding="utf-8")
    assert carregar_configuracao(env).pasta_cadernos.parts[-2:] == ("dados", "cadernos_cepe")


def test_pasta_de_cadernos_nao_pode_ficar_dentro_da_dbf(tmp_path):
    with pytest.raises(ErroConfiguracao, match="PASTA_CADERNOS"):
        validar_configuracao(_cfg(tmp_path, pasta_cadernos=tmp_path / "dbf" / "cadernos"))


# ----------------------------------------------------------------------------
# Proxy da rede (HTTPS_PROXY)
# ----------------------------------------------------------------------------


def test_proxy_vem_vazio_por_padrao(tmp_path):
    assert carregar_configuracao(tmp_path / "nao_existe.env").proxy_https is None


def test_proxy_e_lido_do_env(tmp_path):
    env = tmp_path / ".env"
    env.write_text("HTTPS_PROXY=http://127.0.0.1:9000\n", encoding="utf-8")
    assert carregar_configuracao(env).proxy_https == "http://127.0.0.1:9000"


def test_proxy_em_branco_no_env_conta_como_sem_proxy(tmp_path):
    env = tmp_path / ".env"
    env.write_text("HTTPS_PROXY=\n", encoding="utf-8")
    assert carregar_configuracao(env).proxy_https is None


def test_variavel_de_ambiente_do_proxy_tem_precedencia(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("HTTPS_PROXY=http://127.0.0.1:9000\n", encoding="utf-8")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    assert carregar_configuracao(env).proxy_https == "http://127.0.0.1:8888"


@pytest.mark.parametrize("valor", ["auto", "AUTO", " Auto "])
def test_proxy_auto_e_aceito_e_normalizado(tmp_path, valor):
    env = tmp_path / ".env"
    env.write_text(f"HTTPS_PROXY={valor}\n", encoding="utf-8")
    assert carregar_configuracao(env).proxy_https == "auto"


@pytest.mark.parametrize("valor", ["127.0.0.1:9000", "ftp://127.0.0.1:21", "http://", "proxy"])
def test_proxy_em_formato_invalido_e_recusado(tmp_path, valor):
    env = tmp_path / ".env"
    env.write_text(f"HTTPS_PROXY={valor}\n", encoding="utf-8")
    with pytest.raises(ErroConfiguracao, match="HTTPS_PROXY"):
        carregar_configuracao(env)


# ----------------------------------------------------------------------------
# Verificação estrita de certificado (SSL_ESTRITO)
# ----------------------------------------------------------------------------


def test_ssl_estrito_por_padrao(tmp_path):
    assert carregar_configuracao(tmp_path / "nao_existe.env").ssl_estrito is True


@pytest.mark.parametrize("valor", ["nao", "não", "false", "0", "NAO", "False"])
def test_ssl_estrito_pode_ser_desligado(tmp_path, valor):
    env = tmp_path / ".env"
    env.write_text(f"SSL_ESTRITO={valor}\n", encoding="utf-8")
    assert carregar_configuracao(env).ssl_estrito is False


@pytest.mark.parametrize("valor", ["sim", "true", "1", ""])
def test_ssl_estrito_ligado_ou_em_branco(tmp_path, valor):
    env = tmp_path / ".env"
    env.write_text(f"SSL_ESTRITO={valor}\n", encoding="utf-8")
    assert carregar_configuracao(env).ssl_estrito is True


def test_ssl_estrito_em_formato_invalido_e_recusado(tmp_path):
    env = tmp_path / ".env"
    env.write_text("SSL_ESTRITO=talvez\n", encoding="utf-8")
    with pytest.raises(ErroConfiguracao, match="SSL_ESTRITO"):
        carregar_configuracao(env)


# ----------------------------------------------------------------------------
# HTTPS_PROXY do ambiente sobrepondo o do .env
# ----------------------------------------------------------------------------


def test_ambiente_diferente_do_env_e_sinalizado_sem_credenciais(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("HTTPS_PROXY=auto\n", encoding="utf-8")
    monkeypatch.setenv("HTTPS_PROXY", "http://usuario:segredo@127.0.0.1:61843")
    cfg = carregar_configuracao(env)
    assert cfg.proxy_https is not None and cfg.proxy_https.endswith("127.0.0.1:61843")  # o ambiente vence
    assert cfg.proxy_do_ambiente == "127.0.0.1:61843"


def test_ambiente_igual_ao_env_nao_e_sinalizado(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("HTTPS_PROXY=http://127.0.0.1:9000\n", encoding="utf-8")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9000")
    assert carregar_configuracao(env).proxy_do_ambiente is None


def test_ambiente_sem_proxy_no_env_nao_e_sinalizado(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("HTTPS_PROXY=\n", encoding="utf-8")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9000")
    assert carregar_configuracao(env).proxy_do_ambiente is None


def test_sem_variavel_de_ambiente_nao_ha_sinalizacao(tmp_path):
    env = tmp_path / ".env"
    env.write_text("HTTPS_PROXY=auto\n", encoding="utf-8")
    assert carregar_configuracao(env).proxy_do_ambiente is None
"""Proteja a leitura do .env e a trava contra pastas iguais ou aninhadas."""


# ----------------------------------------------------------------------------
# OCR (docs/plano_ocr.md)
# ----------------------------------------------------------------------------

_VARIAVEIS_OCR = (
    "OCR_ATIVO", "TESSERACT_CMD", "OCR_IDIOMA", "OCR_DPI", "OCR_TIMEOUT", "OCR_PROCESSOS", "OCR_CONFIANCA_CRITICA",
    "PASTA_CACHE_OCR", "OCR_TESSDATA",
)


@pytest.fixture
def sem_ocr_no_ambiente(monkeypatch):
    for variavel in _VARIAVEIS_OCR:
        monkeypatch.delenv(variavel, raising=False)


def test_ocr_padroes(tmp_path, sem_ocr_no_ambiente):
    cfg = carregar_configuracao(tmp_path / "nao_existe.env")
    assert cfg.ocr.ativo == "auto" and cfg.ocr.idioma == "por" and cfg.ocr.dpi == 300
    assert cfg.ocr.processos == 0  # automático: metade dos processadores lógicos
    assert cfg.cache_ocr == RAIZ / "dados" / "cache ocr"


def test_ocr_le_o_env(tmp_path, sem_ocr_no_ambiente):
    env = tmp_path / ".env"
    env.write_text(
        "OCR_ATIVO=Não\nOCR_IDIOMA=por+eng\nOCR_DPI=400\nOCR_CONFIANCA_CRITICA=90,5\nOCR_PROCESSOS=3\n",
        encoding="utf-8",
    )
    cfg = carregar_configuracao(env).ocr
    assert (cfg.ativo, cfg.idioma, cfg.dpi, cfg.confianca_critica) == ("nao", "por+eng", 400, 90.5)
    assert cfg.processos == 3


@pytest.mark.parametrize(
    "linha",
    [
        "OCR_ATIVO=talvez",
        "OCR_DPI=1200",
        "OCR_DPI=abc",
        "OCR_CONFIANCA_CRITICA=101",
        "OCR_CONFIANCA_CRITICA=nan",
        "OCR_PROCESSOS=-1",
        "OCR_PROCESSOS=muitos",
        "OCR_IDIOMA=por --tessdata-dir x",  # nada além do nome do idioma vai para o Tesseract
        "OCR_IDIOMA=../por",
    ],
)
def test_ocr_valores_invalidos(tmp_path, sem_ocr_no_ambiente, linha):
    env = tmp_path / ".env"
    env.write_text(linha + "\n", encoding="utf-8")
    with pytest.raises(ErroConfiguracao):
        carregar_configuracao(env)


def test_cache_do_ocr_nao_pode_ficar_dentro_da_base(tmp_path, sem_ocr_no_ambiente):
    base = tmp_path / "dbf"
    env = tmp_path / ".env"
    env.write_text(f"PASTA_DBF={base}\nPASTA_CACHE_OCR={base / 'cache'}\n", encoding="utf-8")
    with pytest.raises(ErroConfiguracao, match="PASTA_CACHE_OCR"):
        carregar_configuracao(env)


def test_ocr_tessdata_relativo_a_raiz(tmp_path, sem_ocr_no_ambiente):
    env = tmp_path / ".env"
    env.write_text("OCR_TESSDATA=dados/tessdata\n", encoding="utf-8")
    assert carregar_configuracao(env).ocr.tessdata == RAIZ / "dados" / "tessdata"


def test_pasta_de_mes_fora_da_pasta_do_ano_e_recusada(tmp_path):
    env = tmp_path / ".env"
    env.write_text("PASTA_CADERNOS=dados/historico/2010-09\n", encoding="utf-8")
    with pytest.raises(ErroConfiguracao, match=r"historico.2010.2010-09"):
        carregar_configuracao(env)
    env.write_text("PASTA_CADERNOS=dados/historico/2010/2010-09\n", encoding="utf-8")
    assert carregar_configuracao(env).pasta_cadernos == RAIZ / "dados/historico/2010/2010-09"


def test_env_antigo_com_variaveis_de_ocr_que_sairam_continua_valendo(tmp_path, sem_ocr_no_ambiente):
    """OCR_PRE_PROCESSAMENTO e OCR_SIMILARIDADE_DUPLICATA (14/12/2026), OCR_CONFIANCA_MEDIA e
    OCR_GRAVAR_NA_BASE (15/12/2026) saíram; o .env de quem ainda as tem carrega igual (são
    ignoradas, com qualquer valor)."""
    env = tmp_path / ".env"
    env.write_text(
        "OCR_PRE_PROCESSAMENTO=magica\nOCR_SIMILARIDADE_DUPLICATA=nan\nOCR_CONFIANCA_MEDIA=101\n"
        "OCR_GRAVAR_NA_BASE=talvez\nOCR_DPI=400\n",
        encoding="utf-8",
    )
    assert carregar_configuracao(env).ocr.dpi == 400


def test_periodo_ruim_do_ocr():
    from dbf_cepe.config import _ler_periodo_ruim

    assert _ler_periodo_ruim(None) == ((2018, 2020),) == _ler_periodo_ruim(" ")
    assert _ler_periodo_ruim("nenhum") == ()
    assert _ler_periodo_ruim("2005, 2018-2020") == ((2005, 2005), (2018, 2020))
    for ruim in ("2018-", "18-20", "2020-2018", "2018 a 2020"):
        with pytest.raises(ErroConfiguracao, match="OCR_PERIODO_RUIM"):
            _ler_periodo_ruim(ruim)
    from dbf_cepe.config import ConfiguracaoOcr

    cfg = ConfiguracaoOcr()
    assert cfg.em_periodo_ruim(2019) and not cfg.em_periodo_ruim(2021) and not cfg.em_periodo_ruim(None)


def test_rotina_diaria_desligada_por_padrao(tmp_path):
    assert carregar_configuracao(tmp_path / "nao_existe.env").rotina_diaria_ativa is False


@pytest.mark.parametrize(("valor", "esperado"), [("sim", True), ("true", True), ("nao", False), ("false", False)])
def test_rotina_diaria_ligada_no_env(tmp_path, monkeypatch, valor, esperado):
    monkeypatch.delenv("ROTINA_DIARIA_ATIVA", raising=False)
    env = tmp_path / ".env"
    env.write_text(f"ROTINA_DIARIA_ATIVA={valor}\n", encoding="utf-8")
    assert carregar_configuracao(env).rotina_diaria_ativa is esperado


def test_notificacao_github_desligada_sem_token(tmp_path):
    env = tmp_path / ".env"
    env.write_text("NOTIFICACAO_GITHUB_REPOSITORIO=dona/repo\nNOTIFICACAO_GITHUB_ISSUE=7\n", encoding="utf-8")
    assert carregar_configuracao(env).github is None


def test_notificacao_github_ligada(tmp_path):
    env = tmp_path / ".env"
    env.write_text("NOTIFICACAO_GITHUB_TOKEN=github_pat_segredo\nNOTIFICACAO_GITHUB_REPOSITORIO=dona/repo-x\n"
                   "NOTIFICACAO_GITHUB_ISSUE=#52\nNOTIFICACAO_GITHUB_ISSUE_ROTINA=60\n"
                   "NOTIFICACAO_GITHUB_ISSUE_MANUAL=61\n", encoding="utf-8")
    cfg = carregar_configuracao(env)
    assert (cfg.github.repositorio, cfg.github.issue, cfg.github.token) == ("dona/repo-x", 52, "github_pat_segredo")
    assert cfg.github.issue_rotina == 60 and cfg.github.issue_manual == 61
    assert "segredo" not in repr(cfg)  # o token nunca aparece num log da configuração


def test_notificacao_github_sem_issue_ainda(tmp_path):
    env = tmp_path / ".env"
    env.write_text("NOTIFICACAO_GITHUB_TOKEN=t\nNOTIFICACAO_GITHUB_REPOSITORIO=dona/repo\n", encoding="utf-8")
    assert carregar_configuracao(env).github.issue is None
    assert carregar_configuracao(env).github.issue_rotina is None
    assert carregar_configuracao(env).github.issue_manual is None


def test_configuracao_para_avisar_le_o_token_mesmo_com_o_resto_invalido(tmp_path):
    """O .env recusado pelo carregar_configuracao ainda serve para avisar da recusa no GitHub."""
    env = tmp_path / ".env"
    env.write_text("NOTIFICACAO_GITHUB_TOKEN=t\nNOTIFICACAO_GITHUB_REPOSITORIO=dona/repo\nNOTIFICACAO_GITHUB_ISSUE=52\n"
                   f"PASTA_TEMP={tmp_path}\nPASTA_CADERNOS={tmp_path}\nOCR_DPI=abc\nHTTPS_PROXY=http://10.0.0.1:9000\n"
                   f"PASTA_LOGS={tmp_path / 'meus logs'}\n", encoding="utf-8")
    with pytest.raises(ErroConfiguracao):
        carregar_configuracao(env)
    cfg = configuracao_para_avisar(env)
    assert (cfg.github.repositorio, cfg.github.issue) == ("dona/repo", 52)
    assert cfg.proxy_https == "http://10.0.0.1:9000" and cfg.pasta_logs == tmp_path / "meus logs"


def test_configuracao_para_avisar_usa_o_padrao_no_que_esta_invalido(tmp_path):
    env = tmp_path / ".env"
    env.write_text("NOTIFICACAO_GITHUB_TOKEN=t\nNOTIFICACAO_GITHUB_REPOSITORIO=nao vale\nHTTPS_PROXY=ftp://x\n"
                   "SSL_ESTRITO=talvez\n", encoding="utf-8")
    cfg = configuracao_para_avisar(env)
    assert cfg.github is None and cfg.proxy_https is None and cfg.ssl_estrito is True
    assert cfg.pasta_logs == RAIZ / "logs"


@pytest.mark.parametrize(("linhas", "trecho"), [
    ("NOTIFICACAO_GITHUB_REPOSITORIO=\n", "NOTIFICACAO_GITHUB_REPOSITORIO"),
    ("NOTIFICACAO_GITHUB_REPOSITORIO=https://github.com/dona/repo\n", "dono/nome"),
    ("NOTIFICACAO_GITHUB_REPOSITORIO=dona/repo\nNOTIFICACAO_GITHUB_ISSUE=abc\n", "NOTIFICACAO_GITHUB_ISSUE"),
    ("NOTIFICACAO_GITHUB_REPOSITORIO=dona/repo\nNOTIFICACAO_GITHUB_ISSUE=0\n", "--criar-issue"),
    ("NOTIFICACAO_GITHUB_REPOSITORIO=dona/repo\nNOTIFICACAO_GITHUB_ISSUE_ROTINA=x\n", "--criar-issue --rotina"),
    ("NOTIFICACAO_GITHUB_REPOSITORIO=dona/repo\nNOTIFICACAO_GITHUB_ISSUE_MANUAL=x\n", "--criar-issue --manual"),
])
def test_notificacao_github_invalida(tmp_path, linhas, trecho):
    env = tmp_path / ".env"
    env.write_text("NOTIFICACAO_GITHUB_TOKEN=t\n" + linhas, encoding="utf-8")
    with pytest.raises(ErroConfiguracao, match=trecho):
        carregar_configuracao(env)
