"""Editais de mesmo número e ano em séries diferentes (pipeline/serie.py): o nome ganha a série
só quando colide com outro edital da base; nada da base é renomeado."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import pymupdf
import pytest

from conftest import criar_pdf_imagem, criar_pdf_texto
from dbf_cepe.config import Configuracao
from dbf_cepe.leitura.separador import AtoSeparado, ErrataSeparada
from dbf_cepe.pipeline.exportador import gravar_pdf_do_ato
from dbf_cepe.pipeline.lote import Destino, executar
from dbf_cepe.pipeline.registro import Registro
from dbf_cepe.pipeline.serie import resolver, serie_do_texto, serie_no_nome
from dbf_cepe.regras.especies import DECRETO, EDITAL

LEI_PEAP = "nos termos da Lei nº 13.942, de 04/12/2009 e do Decreto nº 34.560, de 05/02/2010,"
LEI_PRODEAUTO = "nos termos da Lei nº 13.484, de 29/06/2008,"


def _edital(titulo: str, numero: str, lei: str, empresa: str, efeito: str, cacepe: str = "0288717-74") -> str:
    return (
        f"{titulo}\nDBM Nº {numero}/2011\n"
        f"A Diretoria de Benefícios Fiscais e Relações com os Municípios – DBM, {lei} dá ciência que o "
        f"credenciamento do contribuinte {empresa}, CACEPE nº {cacepe}, {efeito}.\n"
        "Recife, 30 de setembro de 2011\nCosme Maranhão Pessoa da Costa\nDiretor\n"
    )


CRED_041 = _edital("EDITAL DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA", "041", LEI_PEAP,
                   "NORDESTE MÁQUINAS LTDA.", "fica deferido conforme despacho 106/2011")
REN_041 = _edital("EDITAL DE RENOVAÇÃO DO CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA", "041", LEI_PEAP,
                  "ANTUNES PALMEIRA LTDA.", "fica renovado pelo período de 01 (um) ano")
REN_007 = _edital("EDITAL DE RENOVAÇÂO DO CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA", "007", LEI_PEAP,
                  "INTERNATIONAL COMMERCE RECIFE LTDA.", "fica renovado pelo período de 01 (um) ano")
PRODEAUTO_007 = _edital("EDITAL DE CREDENCIAMENTO PRODEAUTO", "007", LEI_PRODEAUTO,
                        "TIMBRO COMERCIO EXTERIOR LTDA.", "fica credenciado", cacepe="0454092-18")


# ----------------------------------------------------------------------------
# Série pelo texto e pelo nome
# ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "serie"),
    [
        (CRED_041, "PEAP"),
        (REN_041, "PEAP Renovacao"),
        (REN_007, "PEAP Renovacao"),  # "RENOVAÇÂO", como no Diário
        (PRODEAUTO_007, "PRODEAUTO"),
        ("EDITAL DBF Nº 112/2014 RENOVAÇÃO DO CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA\n"
         f"A Diretoria, {LEI_PEAP} renova.", "PEAP Renovacao"),  # título depois do número (2014+)
        ("EDITAL DE DESCREDENCIAMENTO PRODEAUTO DBM Nº 1/2011", "PRODEAUTO Descredenciamento"),
        (f"EDITAL DE REVOGAÇÃO DBM Nº 001/2011 - CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA\n{LEI_PEAP}",
         "PEAP Revogacao"),  # 26/11/2011
        ("EDITAL DE CREDENCIAMENTO DBM Nº 9/2011\nA Diretoria resolve credenciar.", None),  # sem programa
        (f"EDITAL DE INTIMAÇÃO Nº 9/2011\n{LEI_PEAP}", None),  # sem tipo de credenciamento no título
    ],
)
def test_serie_do_texto(texto, serie):
    assert serie_do_texto(texto, EDITAL) == serie


@pytest.mark.parametrize(
    ("nome", "serie"),
    [
        ("Edital 016-2011 PEAP.pdf", "PEAP"),
        ("Edital 016-2011 PRODEAUTO.pdf", "PRODEAUTO"),
        ("edital 016-2011 peap renovação.pdf", "PEAP Renovacao"),
        ("Edital 016-2011 PEAP Renovacao (republicação).pdf", "PEAP Renovacao"),
        ("Edital 016-2011 PEAP Errata.pdf", "PEAP"),
        ("Edital 016-2011.pdf", None),
        ("Edital 016-2011 (republicação).pdf", None),
        ("Edital 016-2011 PEAPX.pdf", None),
        ("Edital 017-2011 PEAP.pdf", None),  # outro número
    ],
)
def test_serie_no_nome(nome, serie):
    assert serie_no_nome(nome, EDITAL, "016", "2011") == serie


# ----------------------------------------------------------------------------
# Resolução
# ----------------------------------------------------------------------------


def _resolver(texto, nomes, series_dos_arquivos=None, numero="041", especie=EDITAL, ano="2011"):
    lidos: list[str] = []

    def serie_do_arquivo(nome):
        lidos.append(nome)
        return (series_dos_arquivos or {}).get(nome)

    return resolver(especie, numero, ano, texto, set(nomes), serie_do_arquivo), lidos


def test_sem_arquivo_do_numero_na_base_fica_o_nome_padrao_e_nada_e_lido():
    resolucao, lidos = _resolver(REN_041, {"Edital 040-2011.pdf", "Edital 0410-2011.pdf"})
    assert (resolucao.ano, resolucao.aviso, resolucao.erro, lidos) == ("2011", None, None, [])


def test_numero_da_base_em_outra_serie_ganha_o_sufixo_e_a_base_nao_muda():
    """O caso de 2011-10: a renovação 041 do PEAP e o credenciamento 041 da base."""
    resolucao, lidos = _resolver(REN_041, {"Edital 041-2011.pdf", "Decreto 1.pdf"}, {"Edital 041-2011.pdf": "PEAP"})
    assert resolucao.ano == "2011 PEAP Renovacao" and resolucao.erro is None
    assert EDITAL.nome_arquivo("041", resolucao.ano) == "Edital 041-2011 PEAP Renovacao.pdf"
    assert resolucao.nomes == {"Decreto 1.pdf"}  # o 041 da base não entra na republicação
    assert "Edital 041-2011.pdf (PEAP)" in resolucao.aviso and lidos == ["Edital 041-2011.pdf"]


def test_o_mesmo_edital_da_base_fica_com_o_nome_padrao():
    nomes = {"Edital 041-2011.pdf", "Edital 041-2011 PEAP Renovacao.pdf"}
    resolucao, _ = _resolver(CRED_041, nomes, {"Edital 041-2011.pdf": "PEAP"})
    assert (resolucao.ano, resolucao.aviso, resolucao.erro) == ("2011", None, None)
    assert resolucao.nomes == {"Edital 041-2011.pdf"}  # sem a renovação, que é outra série


def test_a_renovacao_ja_gravada_com_o_sufixo_e_reconhecida():
    nomes = {"Edital 041-2011.pdf", "Edital 041-2011 PEAP Renovacao.pdf"}
    resolucao, _ = _resolver(REN_041, nomes, {"Edital 041-2011.pdf": "PEAP"})
    assert resolucao.ano == "2011 PEAP Renovacao"
    assert resolucao.nomes == {"Edital 041-2011 PEAP Renovacao.pdf"}


def test_os_dois_com_sufixo_na_base_como_o_016():
    nomes = {"Edital 016-2011 PEAP.pdf", "Edital 016-2011 PRODEAUTO.pdf"}
    resolucao, lidos = _resolver(PRODEAUTO_007.replace("007", "016"), nomes, numero="016")
    assert resolucao.ano == "2011 PRODEAUTO" and resolucao.nomes == {"Edital 016-2011 PRODEAUTO.pdf"}
    assert lidos == []  # o nome já diz a série
    # Só o do próprio edital com sufixo na base: o nome segue o da base, não o padrão.
    resolucao, _ = _resolver(CRED_041.replace("041", "016"), {"Edital 016-2011 PEAP.pdf"}, numero="016")
    assert resolucao.ano == "2011 PEAP" and resolucao.nomes == {"Edital 016-2011 PEAP.pdf"}


@pytest.mark.parametrize(
    ("texto", "series", "trecho"),
    [
        # A série deste edital não é reconhecida (sem programa): não dá para escolher o nome.
        ("EDITAL DE CREDENCIAMENTO DBM Nº 041/2011\nA Diretoria resolve credenciar.", {"Edital 041-2011.pdf": "PEAP"},
         "série deste edital"),
        # Colisão com a série de um arquivo sem sufixo que não deu para ler (imagem).
        (REN_041, {"Edital 041-2011 PRODEAUTO.pdf": None}, "sem texto legível"),
    ],
)
def test_colisao_sem_como_decidir_vai_para_revisao(texto, series, trecho):
    nomes = {"Edital 041-2011.pdf", "Edital 041-2011 PRODEAUTO.pdf"} if None in series.values() else set(series)
    resolucao, _ = _resolver(texto, nomes, {"Edital 041-2011.pdf": None} if None in series.values() else series)
    assert resolucao.erro is not None and trecho in resolucao.erro and resolucao.ano == "2011"


def test_arquivo_sem_texto_legivel_sem_colisao_segue_a_regra_de_sempre():
    resolucao, _ = _resolver(REN_041, {"Edital 041-2011.pdf"}, {"Edital 041-2011.pdf": None})
    assert (resolucao.ano, resolucao.erro) == ("2011", None)
    assert resolucao.nomes == {"Edital 041-2011.pdf"}  # a republicação compara e decide (conferir)


def test_decreto_nao_tem_serie():
    resolucao, lidos = _resolver("DECRETO", {"Decreto 61055.pdf"}, numero="61055", especie=DECRETO, ano=None)
    assert (resolucao.ano, lidos) == (None, [])


# ----------------------------------------------------------------------------
# Lote (etapas 2 a 5) e separação com gravação
# ----------------------------------------------------------------------------


@pytest.fixture
def cfg(tmp_path):
    c = Configuracao(
        pasta_temp=tmp_path / "pendentes", pasta_cadernos=tmp_path / "cadernos", pasta_erros=tmp_path / "erros",
        pasta_ocr=tmp_path / "ocr", pasta_normalizados=tmp_path / "normalizados", pasta_logs=tmp_path / "logs",
        pasta_dbf=tmp_path / "dbf",
    )
    c.pasta_temp.mkdir()
    c.pasta_dbf.mkdir()
    return c


def _em_pendentes(cfg, texto: str, numero: str, dia=date(2011, 10, 1), pagina=10, sufixo="") -> Path:
    caderno = f"{dia:%Y%m%d}_PoderExecutivo.pdf"
    ato = AtoSeparado(EDITAL, numero, f"DBM Nº {numero}/2011", texto, pagina, pagina,
                      data_publicacao=dia, caderno=caderno, ano="2011", orgao="DBM")
    return gravar_pdf_do_ato(ato, cfg.pasta_temp / f"Edital {numero}-2011 - {caderno[:-4]} p{pagina}{sufixo}.pdf")


def _nomes(pasta: Path) -> list[str]:
    return sorted(p.name for p in pasta.iterdir())


def test_lote_grava_a_renovacao_com_a_serie_e_nao_mexe_no_041_da_base(cfg, caplog):
    caplog.set_level(logging.INFO, logger="pipeline")
    criar_pdf_texto(cfg.pasta_dbf / "Edital 041-2011.pdf", CRED_041)
    original = (cfg.pasta_dbf / "Edital 041-2011.pdf").read_bytes()
    _em_pendentes(cfg, REN_041, "041")

    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    assert _nomes(cfg.pasta_dbf) == ["Edital 041-2011 PEAP Renovacao.pdf", "Edital 041-2011.pdf"]
    assert (cfg.pasta_dbf / "Edital 041-2011.pdf").read_bytes() == original
    assert any("este edital (PEAP Renovacao) fica como Edital 041-2011 PEAP Renovacao.pdf" in r.getMessage()
               for r in caplog.records)
    (entrada,) = Registro.carregar(cfg.registro).entradas
    assert (entrada.numero, entrada.ano, entrada.arquivo) == ("041", "2011 PEAP Renovacao",
                                                             "Edital 041-2011 PEAP Renovacao.pdf")
    # O mesmo PDF de novo: publicação já registrada (a chave com a série é a mesma).
    _em_pendentes(cfg, REN_041, "041")
    assert executar(cfg) == {Destino.DESCARTADO_DUPLICADO: 1}
    # O credenciamento 041 de novo: é comparado com o arquivo sem sufixo da base, e não com a
    # renovação (o PDF sintético da base difere no layout, por isso vai para conferir).
    caplog.clear()
    _em_pendentes(cfg, CRED_041, "041", pagina=11)
    assert executar(cfg) == {Destino.ENVIADO_CONFERIR: 1}
    assert any("a base tem Edital 041-2011.pdf sem registro" in r.getMessage() for r in caplog.records)
    assert len(_nomes(cfg.pasta_dbf)) == 2


def test_lote_com_a_base_em_imagem_e_colisao_manda_para_revisao(cfg, caplog):
    criar_pdf_imagem(cfg.pasta_dbf / "Edital 041-2011.pdf")
    criar_pdf_texto(cfg.pasta_dbf / "Edital 041-2011 PRODEAUTO.pdf", PRODEAUTO_007.replace("007", "041"))
    _em_pendentes(cfg, REN_041, "041")
    assert executar(cfg) == {Destino.ENVIADO_ERROS: 1}
    assert any("sem texto legível" in r.getMessage() for r in caplog.records)


def test_lote_errata_de_numero_com_series_na_base_vai_para_revisao(cfg, caplog):
    criar_pdf_texto(cfg.pasta_dbf / "Edital 016-2011 PEAP.pdf", CRED_041.replace("041", "016"))
    criar_pdf_texto(cfg.pasta_dbf / "Edital 016-2011 PRODEAUTO.pdf", PRODEAUTO_007.replace("007", "016"))
    dia = date(2011, 10, 20)
    caderno = f"{dia:%Y%m%d}_PoderExecutivo.pdf"
    texto = "ERRATA\nNo EDITAL DBM Nº 016/2011, onde se lê: X, leia-se: Y.\nRecife, 19 de outubro de 2011\nFulano\nDiretor\n"
    errata = ErrataSeparada(EDITAL, "016", "2011", "DBM", texto, 10, 10, 2, data_publicacao=dia, caderno=caderno)
    gravar_pdf_do_ato(errata, cfg.pasta_temp / f"{errata.rotulo} - {caderno[:-4]} p10.pdf")
    assert executar(cfg) == {Destino.ENVIADO_ERROS: 1}
    assert any("mais de uma série" in r.getMessage() for r in caplog.records)


def _caderno(pasta: Path, *textos: str, data: str = "20110614") -> Path:
    pasta.mkdir(exist_ok=True)
    caminho = pasta / f"{data}_PoderExecutivo.pdf"
    doc = pymupdf.open()
    pagina = doc.new_page()
    y = 40
    for texto in textos:
        pagina.insert_textbox(pymupdf.Rect(40, y, 560, y + 260), texto, fontsize=8)
        y += 270
    doc.save(caminho)
    return caminho


def test_dois_editais_007_na_mesma_pagina_chegam_os_dois_a_base(cfg, caplog):
    """Caderno de 14/06/2011, p. 15: renovação do PEAP e credenciamento do PRODEAUTO, ambos 007/2011.
    Nenhum na base: o primeiro gravado fica com o nome padrão e o segundo ganha a série."""
    from dbf_cepe import captura
    from dbf_cepe.pipeline.limpeza import avaliar
    from dbf_cepe.pipeline.relatorio import relatorio_dos_cadernos

    caplog.set_level(logging.INFO, logger="pipeline")
    (cfg.pasta_dbf / "Decreto 1.pdf").write_bytes(b"base nao vazia")
    pdf = _caderno(cfg.pasta_cadernos, REN_007, PRODEAUTO_007)
    captura.gravar_manifesto(cfg.pasta_cadernos, {pdf.name: {"url": "x", "bytes": 1, "sha256": "x", "baixado_em": "x"}})

    relatorio_dos_cadernos(cfg, cfg.pasta_cadernos, gravar=True)
    assert len(_nomes(cfg.pasta_temp)) == 2  # o segundo não some como "já está em pendentes"

    # A simulação (o lote_historico roda antes do --executar) vê o mesmo: o primeiro "gravado" só
    # em memória já conta como colisão para o segundo.
    assert executar(cfg, simular=True) == {Destino.CONCLUIDO: 2}
    assert any("fica como Edital 007-2011 " in r.getMessage() for r in caplog.records)
    assert executar(cfg) == {Destino.CONCLUIDO: 2}
    editais = [n for n in _nomes(cfg.pasta_dbf) if n.startswith("Edital")]
    assert len(editais) == 2 and "Edital 007-2011.pdf" in editais
    (com_serie,) = set(editais) - {"Edital 007-2011.pdf"}
    assert com_serie in ("Edital 007-2011 PEAP Renovacao.pdf", "Edital 007-2011 PRODEAUTO.pdf")
    # A limpeza reconhece os dois no registro, mesmo com a série na chave de um deles.
    (avaliacao,) = avaliar(cfg, cfg.pasta_cadernos, hoje=date(2026, 12, 3))
    assert not any("registro" in m for m in avaliacao.motivos)


def test_separar_compara_com_o_arquivo_da_mesma_serie(cfg, caplog):
    """2011-10: a renovação 041 era comparada com o credenciamento 041 da base (52%) e parava o lote."""
    from dbf_cepe.pipeline.relatorio import relatorio_dos_cadernos

    caplog.set_level(logging.INFO, logger="pipeline")
    criar_pdf_texto(cfg.pasta_dbf / "Edital 041-2011.pdf", CRED_041)
    pdf = _caderno(cfg.pasta_cadernos, REN_041, data="20111001")
    resumo = relatorio_dos_cadernos(cfg, pdf, comparar=True)
    assert resumo.comparacoes == []
    assert any("Edital 041-2011 PEAP Renovacao.pdf | p. 1" in r.getMessage() and "INÉDITO" in r.getMessage()
               for r in caplog.records)


def test_lote_historico_para_no_edital_de_serie_a_conferir():
    from ferramentas.lote_historico import motivos_de_parada_na_separacao
    from dbf_cepe.pipeline.relatorio import ResumoRelatorio

    resumo = ResumoRelatorio(series_a_conferir=["Edital 041-2011.pdf (c.pdf, p. 1): motivo"])
    assert motivos_de_parada_na_separacao(resumo) == [
        "edital da DBF com número repetido na base em outra série, a conferir: Edital 041-2011.pdf (c.pdf, p. 1): motivo"
    ]


def test_separar_gravar_sem_como_decidir_a_serie_nao_grava_e_para_o_lote(cfg, caplog):
    from dbf_cepe.pipeline.relatorio import relatorio_dos_cadernos

    caplog.set_level(logging.INFO, logger="pipeline")
    criar_pdf_imagem(cfg.pasta_dbf / "Edital 041-2011.pdf")
    criar_pdf_texto(cfg.pasta_dbf / "Edital 041-2011 PRODEAUTO.pdf", PRODEAUTO_007.replace("007", "041"))
    pdf = _caderno(cfg.pasta_cadernos, REN_041, data="20111001")
    resumo = relatorio_dos_cadernos(cfg, pdf, gravar=True)
    assert _nomes(cfg.pasta_temp) == []
    assert len(resumo.series_a_conferir) == 1 and "sem texto legível" in resumo.series_a_conferir[0]
    assert any("REVISÃO MANUAL (o número colide na base" in r.getMessage() for r in caplog.records)



# ----------------------------------------------------------------------------
# Errata: o nome segue o do edital que ela corrige (decisão de 04/12/2026)
# ----------------------------------------------------------------------------

PEAP_016 = CRED_041.replace("041", "016")
PRODEAUTO_016 = PRODEAUTO_007.replace("007", "016")
BASE_016 = {"Edital 016-2011 PEAP.pdf": PEAP_016, "Edital 016-2011 PRODEAUTO.pdf": PRODEAUTO_016}


def _errata(corpo: str) -> str:
    return f"ERRATA\n{corpo}\nRecife, 19 de outubro de 2011\nFulano\nDiretor\n"


def _alvo(texto, base=BASE_016, numero="016"):
    from dbf_cepe.pipeline.serie import alvo_da_errata

    return alvo_da_errata(EDITAL, numero, "2011", texto, set(base) | {"Decreto 1.pdf"},
                          lambda n: serie_do_texto(base[n], EDITAL), base.get)


@pytest.mark.parametrize(
    ("corpo", "ano"),
    [
        # A errata diz a série no título.
        ("No EDITAL DE CREDENCIAMENTO PRODEAUTO DBM Nº 016/2011, onde se lê: 11/10/2011, leia-se: 12/10/2011.",
         "2011 PRODEAUTO"),
        # Só o trecho corrigido aponta o edital: está no texto de um deles só.
        ("No EDITAL DBM Nº 016/2011, onde se lê: NORDESTE MÁQUINAS LTDA., leia-se: NORDESTE MÁQUINAS S.A.",
         "2011 PEAP"),
        # Só o CACEPE aponta o edital.
        ("No EDITAL DBM Nº 016/2011, referente ao CACEPE nº 0454092-18, onde se lê: 2011, leia-se: 2012.",
         "2011 PRODEAUTO"),
    ],
)
def test_errata_vai_para_o_edital_que_ela_corrige(corpo, ano):
    alvo = _alvo(_errata(corpo))
    assert (alvo.ano, alvo.erro) == (ano, None)
    assert EDITAL.nome_da_errata("016", alvo.ano) == f"Edital 016-{ano} Errata.pdf"


def test_errata_sem_pista_de_qual_edital_vai_para_revisao():
    alvo = _alvo(_errata("No EDITAL DBM Nº 016/2011, onde se lê: 2011, leia-se: 2012."))  # "2011" está nos dois
    assert alvo.erro is not None and "não diz de qual é" in alvo.erro


def test_errata_do_edital_sem_sufixo_tambem_leva_a_serie_na_colisao():
    base = {"Edital 041-2011.pdf": CRED_041, "Edital 041-2011 PEAP Renovacao.pdf": REN_041}
    alvo = _alvo(_errata("No EDITAL DBM Nº 041/2011, onde se lê: NORDESTE, leia-se: NORTE."), base, "041")
    assert (alvo.ano, alvo.erro) == ("2011 PEAP", None)  # "Edital 041-2011 PEAP Errata.pdf"
    alvo = _alvo(_errata("No EDITAL DBM Nº 041/2011, onde se lê: ANTUNES PALMEIRA, leia-se: ANTUNES."), base, "041")
    assert alvo.ano == "2011 PEAP Renovacao"


def test_errata_com_um_edital_so_segue_o_nome_dele():
    corpo = "No EDITAL DBM Nº 016/2011, onde se lê: 2011, leia-se: 2012."
    assert _alvo(_errata(corpo), {"Edital 016-2011 PEAP.pdf": PEAP_016}).ano == "2011 PEAP"
    assert _alvo(_errata(corpo), {"Edital 016-2011.pdf": PEAP_016}).ano == "2011"
    assert _alvo(_errata(corpo), {}).ano == "2011"


def test_erratas_do_numero():
    from dbf_cepe.pipeline.serie import erratas_do_numero

    nomes = ["Edital 016-2011 Errata.pdf", "Edital 016-2011 PEAP Errata 2.pdf", "Edital 016-2011 PRODEAUTO Errata.pdf",
             "Edital 016-2011 PEAP.pdf", "Edital 016-2011.pdf", "Edital 017-2011 Errata.pdf"]
    assert erratas_do_numero(EDITAL, "016", "2011", nomes) == [
        "Edital 016-2011 Errata.pdf", "Edital 016-2011 PEAP Errata 2.pdf", "Edital 016-2011 PRODEAUTO Errata.pdf",
    ]


def _errata_em_pendentes(cfg, corpo: str, dia=date(2011, 10, 20), pagina=10) -> Path:
    caderno = f"{dia:%Y%m%d}_PoderExecutivo.pdf"
    errata = ErrataSeparada(EDITAL, "016", "2011", "DBM", _errata(corpo), pagina, pagina, 2,
                            data_publicacao=dia, caderno=caderno)
    return gravar_pdf_do_ato(errata, cfg.pasta_temp / f"{errata.rotulo} - {caderno[:-4]} p{pagina}.pdf")


def test_lote_grava_a_errata_de_cada_edital_016_com_o_programa_no_nome(cfg, caplog):
    caplog.set_level(logging.INFO, logger="pipeline")
    for nome, texto in BASE_016.items():
        criar_pdf_texto(cfg.pasta_dbf / nome, texto)
    _errata_em_pendentes(cfg, "No EDITAL DBM Nº 016/2011, referente ao CACEPE nº 0454092-18, onde se lê: A, leia-se: B.")
    _errata_em_pendentes(cfg, "No EDITAL DBM Nº 016/2011, onde se lê: NORDESTE MÁQUINAS LTDA., leia-se: NORDESTE S.A.",
                         pagina=11)
    assert executar(cfg) == {Destino.CONCLUIDO: 2}
    assert "Edital 016-2011 PRODEAUTO Errata.pdf" in _nomes(cfg.pasta_dbf)
    assert "Edital 016-2011 PEAP Errata.pdf" in _nomes(cfg.pasta_dbf)
    anos = sorted(e.ano for e in Registro.carregar(cfg.registro).entradas)
    assert anos == ["2011 PEAP", "2011 PRODEAUTO"]
    # A mesma errata de novo: já registrada.
    _errata_em_pendentes(cfg, "No EDITAL DBM Nº 016/2011, referente ao CACEPE nº 0454092-18, onde se lê: A, leia-se: B.")
    assert executar(cfg) == {Destino.DESCARTADO_DUPLICADO: 1}


def test_lote_errata_ja_na_base_com_o_nome_sem_programa_e_descartada(cfg):
    """A base tem "Edital 016-2011 Errata.pdf", posto à mão, sem dizer de qual 016 é."""
    for nome, texto in BASE_016.items():
        criar_pdf_texto(cfg.pasta_dbf / nome, texto)
    corpo = "No EDITAL DBM Nº 016/2011, onde se lê: 2011, leia-se: 2012."  # não diz de qual é
    criar_pdf_texto(cfg.pasta_dbf / "Edital 016-2011 Errata.pdf", _errata(corpo))
    _errata_em_pendentes(cfg, corpo)
    assert executar(cfg) == {Destino.DESCARTADO_DUPLICADO: 1}


def test_separar_reconhece_a_errata_ja_na_base_com_o_programa_no_nome(cfg, caplog):
    from dbf_cepe.leitura.separador import separar_caderno
    from dbf_cepe.pipeline.relatorio import relatorio_dos_cadernos

    caplog.set_level(logging.INFO, logger="pipeline")
    for nome, texto in BASE_016.items():
        criar_pdf_texto(cfg.pasta_dbf / nome, texto)
    corpo = "No EDITAL DBM Nº 016/2011, referente ao CACEPE nº 0454092-18, onde se lê: A, leia-se: B."
    pdf = _caderno(cfg.pasta_cadernos, _errata(corpo), data="20111020")
    (errata,) = separar_caderno(pdf).erratas
    gravar_pdf_do_ato(errata, cfg.pasta_dbf / "Edital 016-2011 PRODEAUTO Errata.pdf")
    relatorio_dos_cadernos(cfg, pdf, gravar=True)
    assert any("já existe na DBF (Edital 016-2011 PRODEAUTO Errata.pdf traz esta errata)" in r.getMessage()
               for r in caplog.records)
    assert _nomes(cfg.pasta_temp) == []


# ----------------------------------------------------------------------------
# Erratas antigas sem a série no nome: renomeadas na colisão (decisão de 04/12/2026)
# ----------------------------------------------------------------------------

CORPO_PEAP_1 = "No EDITAL DBM Nº 016/2011, onde se lê: NORDESTE MÁQUINAS LTDA., leia-se: NORDESTE S.A."
CORPO_PEAP_2 = "No EDITAL DE CREDENCIAMENTO PEAP DBM Nº 016/2011, onde se lê: 11/10/2011, leia-se: 12/10/2011."
CORPO_PRODEAUTO = "No EDITAL DBM Nº 016/2011, referente ao CACEPE nº 0454092-18, onde se lê: A, leia-se: B."


def _renomear(base: dict[str, str]):
    from dbf_cepe.pipeline.serie import erratas_a_renomear

    textos = {n: t for n, t in base.items()}
    return erratas_a_renomear(EDITAL, "016", "2011", set(base),
                              lambda n: serie_do_texto(textos[n], EDITAL), textos.get)


def test_erratas_a_renomear():
    base = {**BASE_016, "Edital 016-2011 Errata.pdf": _errata(CORPO_PEAP_1),
            "Edital 016-2011 Errata 2.pdf": _errata(CORPO_PRODEAUTO),
            "Edital 016-2011 Errata 3.pdf": _errata(CORPO_PEAP_2)}
    r = _renomear(base)
    assert r.problemas == []
    assert r.pares == [
        ("Edital 016-2011 Errata.pdf", "Edital 016-2011 PEAP Errata.pdf", "2011 PEAP"),
        ("Edital 016-2011 Errata 3.pdf", "Edital 016-2011 PEAP Errata 2.pdf", "2011 PEAP"),
        ("Edital 016-2011 Errata 2.pdf", "Edital 016-2011 PRODEAUTO Errata.pdf", "2011 PRODEAUTO"),
    ]
    # Depois de uma que já tem a série: vem em seguida.
    base = {**BASE_016, "Edital 016-2011 PEAP Errata.pdf": _errata(CORPO_PEAP_2),
            "Edital 016-2011 Errata.pdf": _errata(CORPO_PEAP_1)}
    assert _renomear(base).pares == [("Edital 016-2011 Errata.pdf", "Edital 016-2011 PEAP Errata 2.pdf", "2011 PEAP")]


def test_erratas_a_renomear_sem_colisao_ou_sem_pista():
    so_um = {"Edital 016-2011.pdf": PEAP_016, "Edital 016-2011 Errata.pdf": _errata(CORPO_PEAP_1)}
    assert _renomear(so_um).pares == [] and _renomear(so_um).problemas == []
    sem_pista = {**BASE_016, "Edital 016-2011 Errata.pdf": _errata("No EDITAL DBM Nº 016/2011, onde se lê: 2011, leia-se: 2012.")}
    r = _renomear(sem_pista)
    assert r.pares == [] and "Edital 016-2011 Errata.pdf" in r.problemas[0]


def _base(cfg, base: dict[str, str]) -> None:
    for nome, texto in base.items():
        criar_pdf_texto(cfg.pasta_dbf / nome, texto)


def test_lote_segunda_errata_do_peap_renomeia_a_primeira_e_vira_errata_2(cfg, caplog):
    caplog.set_level(logging.INFO, logger="pipeline")
    _base(cfg, {"Edital 016-2011.pdf": PEAP_016, "Edital 016-2011 PRODEAUTO.pdf": PRODEAUTO_016,
                "Edital 016-2011 Errata.pdf": _errata(CORPO_PEAP_1)})
    _errata_em_pendentes(cfg, CORPO_PEAP_2)
    assert executar(cfg, simular=True) == {Destino.CONCLUIDO: 1}
    assert "Edital 016-2011 Errata.pdf" in _nomes(cfg.pasta_dbf)  # a simulação não mexe na base
    assert any("Edital 016-2011 Errata.pdf -> Edital 016-2011 PEAP Errata.pdf" in r.getMessage()
               for r in caplog.records)
    assert any("Edital 016-2011 PEAP Errata 2.pdf" in r.getMessage() for r in caplog.records)

    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    assert _nomes(cfg.pasta_dbf) == [
        "Edital 016-2011 PEAP Errata 2.pdf", "Edital 016-2011 PEAP Errata.pdf", "Edital 016-2011 PRODEAUTO.pdf",
        "Edital 016-2011.pdf",
    ]
    (entrada,) = Registro.carregar(cfg.registro).entradas
    assert (entrada.ano, entrada.arquivo) == ("2011 PEAP", "Edital 016-2011 PEAP Errata 2.pdf")
    # A primeira errata de novo: reconhecida pelo nome novo.
    _errata_em_pendentes(cfg, CORPO_PEAP_1, pagina=12)
    assert executar(cfg) == {Destino.DESCARTADO_DUPLICADO: 1}


def test_lote_errata_gravada_pelo_lote_e_renomeada_no_registro(cfg):
    _base(cfg, {"Edital 016-2011.pdf": PEAP_016})
    _errata_em_pendentes(cfg, CORPO_PEAP_1)
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    assert "Edital 016-2011 Errata.pdf" in _nomes(cfg.pasta_dbf)  # sem colisão: sem a série
    _base(cfg, {"Edital 016-2011 PRODEAUTO.pdf": PRODEAUTO_016})
    _errata_em_pendentes(cfg, CORPO_PEAP_2, pagina=11)
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    entradas = {e.arquivo: e.ano for e in Registro.carregar(cfg.registro).entradas}
    assert entradas == {"Edital 016-2011 PEAP Errata.pdf": "2011 PEAP", "Edital 016-2011 PEAP Errata 2.pdf": "2011 PEAP"}


def test_lote_edital_que_cria_a_colisao_da_a_serie_a_errata_antiga(cfg, caplog):
    caplog.set_level(logging.INFO, logger="pipeline")
    _base(cfg, {"Edital 041-2011.pdf": CRED_041,
                "Edital 041-2011 Errata.pdf": _errata("No EDITAL DBM Nº 041/2011, onde se lê: NORDESTE, leia-se: NORTE.")})
    _em_pendentes(cfg, REN_041, "041")
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    assert _nomes(cfg.pasta_dbf) == ["Edital 041-2011 PEAP Errata.pdf", "Edital 041-2011 PEAP Renovacao.pdf",
                                     "Edital 041-2011.pdf"]


def test_lote_errata_antiga_sem_pista_manda_a_nova_para_revisao(cfg, caplog):
    _base(cfg, {**BASE_016, "Edital 016-2011 Errata.pdf": _errata("No EDITAL DBM Nº 016/2011, onde se lê: 2011, leia-se: 2012.")})
    _errata_em_pendentes(cfg, CORPO_PEAP_2)
    assert executar(cfg) == {Destino.ENVIADO_ERROS: 1}
    assert any("renomeie-as à mão" in r.getMessage() for r in caplog.records)
    assert "Edital 016-2011 Errata.pdf" in _nomes(cfg.pasta_dbf)


REVOGACAO_001 = ("EDITAL DE REVOGAÇÃO DBM Nº 001/2011 -\nCREDENCIAMENTO DE ESTÍMULO À\nATIVIDADE PORTUÁRIA\n"
                 f"A Diretoria ..., {LEI_PEAP} dá ciência que ficam revogados ...")


def test_maquinas_pesadas_no_nome_e_outra_serie():
    """Base real (07/12/2026): "Edital 001-2011 Máquinas Pesadas.pdf", em imagem, é o "EDITAL DE
    CREDENCIAMENTO MÁQUINAS PESADAS DBM Nº 001/2011" (23/07/2011); o novo 001 é a revogação do PEAP."""
    nomes = ["Edital 001-2011 Peap.pdf", "Edital 001-2011 Prodeauto.pdf", "Edital 001-2011 Máquinas Pesadas.pdf"]
    resolucao, lidos = _resolver(REVOGACAO_001, nomes, numero="001")
    assert (resolucao.ano, resolucao.erro, lidos) == ("2011 PEAP Revogacao", None, [])


def test_sufixo_desconhecido_sem_texto_vai_para_revisao_com_o_que_fazer():
    """Sufixo que não é série conhecida, em imagem: revisão manual (escolha da DBF), com a dica."""
    nomes = ["Edital 001-2011 Peap.pdf", "Edital 001-2011 Outra Coisa.pdf"]
    resolucao, _ = _resolver(REVOGACAO_001, nomes, {"Edital 001-2011 Outra Coisa.pdf": None}, numero="001")
    assert resolucao.erro is not None
    assert "Edital 001-2011 Outra Coisa.pdf tem um sufixo que não é série conhecida" in resolucao.erro
    assert "renomeie-o à mão com a série" in resolucao.erro
