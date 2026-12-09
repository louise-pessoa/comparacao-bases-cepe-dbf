"""Errata de decreto e de edital no pipeline (fase 5): separação (ato referido, página, coluna),
escopo, arquivo na base ("Decreto N Errata.pdf": o decreto da base com a errata no fim; "Edital
NNN-AAAA Errata.pdf": só a errata) e o caminho no lote. Os textos vêm das erratas reais do Decreto
58.509 (Diário de 14/05/2025) e do Edital DBF 064/2025 (29/07/2025), cujos arquivos da base estão
em tests/amostras."""

from __future__ import annotations

import logging

from datetime import date
from pathlib import Path

import pymupdf
import pytest

from conftest import AMOSTRAS, criar_pdf_imagem, criar_pdf_texto, texto_decreto
from dbf_cepe.config import Configuracao
from dbf_cepe.leitura.reader import ler_pdf
from dbf_cepe.leitura.separador import (
    ErrataSeparada, _fim_da_errata, coluna_na_pagina, separar_caderno, separar_erratas,
)
from dbf_cepe.pipeline import comparacao
from dbf_cepe.pipeline import errata as modulo_errata
from dbf_cepe.pipeline.exportador import gravar_pdf_do_ato
from dbf_cepe.pipeline.lote import Destino, executar
from dbf_cepe.pipeline.normalizador import (
    NOTA_VIDE_ERRATA, Estilo, estruturar_errata, gerar_pdf_da_errata, nota_da_publicacao,
)
from dbf_cepe.pipeline.publicacao import Publicacao
from dbf_cepe.pipeline.registro import Registro
from dbf_cepe.regras.especies import DECRETO, EDITAL

ERRATA_58509 = (
    "ERRATA\n"
    "No art. 1º do Decreto nº 58.509, de 29.4.2025, que autoriza a utilização do incentivo fiscal previsto no Anexo 33 do Decreto nº 44.650, de \n"
    "30 de junho de 2017, que dispõe sobre o PROIND pelo contribuinte ASSUNÇÃO DISTRIBUIDORA LTDA:\n"
    "Onde se lê:\n"
    "“Art. 1º O contribuinte ASSUNÇÃO DISTRIBUIDORA LTDA., estabelecido na Av. José Mário Bezerra de Araújo Leite, \n"
    "Gl. 4, Bl. A B C D E, Distrito Industrial, Escada /PE, com CNPJ/MF nº 05.892.612/0001-50 e CACEPE nº 0374114-11, Processo nº \n"
    "0060600912004803/2024-71, fica autorizado a utilizar o incentivo fiscal previsto no Anexo 33 do Decreto nº 44.650, de 30 de junho de \n"
    "2017, que dispõe sobre o Programa de Estímulo à Indústria do Estado de Pernambuco – PROIND, relativamente aos fatos geradores \n"
    "ocorridos a partir do período fiscal subsequente ao da publicação do presente Decreto.”\n"
    "Leia-se:\n"
    "“Art. 1º O contribuinte ASSUNÇÃO DISTRIBUIDORA LTDA., estabelecido na Av. José Mário Bezerra de Araújo Leite, \n"
    "Gl. 4, Bl. A B C D E, Distrito Industrial, Escada /PE, com CNPJ/MF nº 05.892.612/0002-30 e CACEPE nº 0374114-11, Processo nº \n"
    "0060600912004803/2024-71, fica autorizado a utilizar o incentivo fiscal previsto no Anexo 33 do Decreto nº 44.650, de 30 de junho de \n"
    "2017, que dispõe sobre o Programa de Estímulo à Indústria do Estado de Pernambuco – PROIND, relativamente aos fatos geradores \n"
    "ocorridos a partir do período fiscal subsequente ao da publicação do presente Decreto.”"
)
ERRATA_064 = (
    "ERRATA\n"
    "No EDITAL DBF Nº 064/2025, de RENOVAÇÃO DO CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA\n"
    "Onde se lê: “... Termos Inicial/Final 19.07.2025/18.07.2025”.\n"
    "Leia-se: “... Termos Inicial/Final 19.07.2025/18.07.2026”.\n"
    "Recife, 28 de julho de 2025.\nFabiano Pinheiro Gomes\nDiretor em exercício"
)
NOTA_58509 = "(Publicada no Diário Oficial de 14 de maio de 2025, pág. 10, coluna 2.)"


def _decreto_58509_da_base() -> str:
    """O decreto, como está na base: a parte de cima do arquivo de errata da base, sem a nota."""
    texto = ler_pdf(AMOSTRAS / "Decreto 58509 Errata.pdf").texto
    return texto[: texto.index("\nERRATA")].replace(NOTA_VIDE_ERRATA, "")


# ---------------------------------------------------------------------------
# Nomes e família
# ---------------------------------------------------------------------------


def test_nome_da_errata_e_fora_da_familia_do_numero():
    assert DECRETO.nome_da_errata("58509") == "Decreto 58509 Errata.pdf"
    assert EDITAL.nome_da_errata("64", "2025") == "Edital 064-2025 Errata.pdf"
    assert DECRETO.e_errata("Decreto 58509 Errata 2.pdf", "58509")
    assert not DECRETO.e_errata("Decreto 58509 Erratas.pdf", "58509")
    assert not DECRETO.e_da_familia("Decreto 58509 Errata.pdf", "58509")
    assert DECRETO.e_da_familia("Decreto 58509 (republicação).pdf", "58509")


# ---------------------------------------------------------------------------
# Separação: fim, coluna e o cabeçalho repetido
# ---------------------------------------------------------------------------


def _caderno_em_duas_colunas(caminho: Path, esquerda: str, direita: str, data: str = "20250514") -> Path:
    """Página do Diário em duas colunas, como a do caderno de 14/05/2025."""
    doc = pymupdf.open()
    pagina = doc.new_page(width=794, height=1123)
    pagina.insert_textbox(pymupdf.Rect(30, 60, 390, 1100), esquerda, fontsize=7)
    pagina.insert_textbox(pymupdf.Rect(403, 60, 763, 1100), direita, fontsize=7)
    destino = caminho / f"{data}_ResumoDiario.pdf"
    doc.save(destino)
    return destino


def test_coluna_pela_posicao_na_pagina(tmp_path):
    pdf = _caderno_em_duas_colunas(tmp_path, "Texto\nda coluna 1\n" * 5, "Texto\nda coluna 2\n" * 5)
    with pymupdf.open(pdf) as doc:
        assert coluna_na_pagina(doc[0], 35) == 1
        assert coluna_na_pagina(doc[0], 410) == 2
        assert coluna_na_pagina(doc[0], 395) is None  # na calha entre as colunas


def test_separar_caderno_traz_a_errata_com_o_ato_referido_e_a_coluna(tmp_path):
    esquerda = texto_decreto("58.333", "Abre crédito suplementar.") + "\nIndependência do Brasil.\n"
    pdf = _caderno_em_duas_colunas(tmp_path, esquerda, ERRATA_58509.replace(" \n", "\n"))
    (errata,) = separar_caderno(pdf).erratas
    assert (errata.especie, errata.numero, errata.nome_padrao, errata.coluna) == (
        DECRETO, "58509", "Decreto 58509 Errata.pdf", 2,
    )
    assert (errata.data_publicacao, errata.caderno, errata.pagina_inicial) == (date(2025, 5, 14), pdf.name, 1)


def test_erratas_que_comecam_igual_na_mesma_pagina_tem_cada_uma_a_sua_coluna(tmp_path):
    # 11/02/2020: quatro erratas na mesma página começam com "No inciso VI do art. 1º do Decreto nº 48".
    def errata(numero: str) -> str:
        return (
            f"ERRATA\nNo inciso VI do art. 1º do Decreto nº {numero}, de 25 de outubro de 2019, que concede\n"
            "estímulo do PRODEPE, onde se lê: X, leia-se: Y.\n"
        )

    pdf = _caderno_em_duas_colunas(tmp_path, errata("48.143"), errata("48.166"), data="20200211")
    assert [(e.numero, e.coluna) for e in separar_caderno(pdf).erratas] == [("48143", 1), ("48166", 2)]


def test_errata_de_edital_termina_no_cargo_e_a_de_decreto_antes_do_titulo_seguinte():
    assert _fim_da_errata(ERRATA_064 + "\nDIRETORIA GERAL DE OPERAÇÕES ESTRATÉGICAS - DOE", EDITAL).endswith(
        "Diretor em exercício"
    )
    assert _fim_da_errata(ERRATA_58509 + "\nSECRETARIA DA FAZENDA", DECRETO).endswith("presente Decreto.”")


def test_errata_de_portaria_nao_e_separada():
    texto = "ERRATA\nNa Portaria SF nº 200, de 20.10.2026, onde se lê X, leia-se Y.\n"
    assert separar_erratas(texto, [0], (DECRETO, EDITAL)) == []


def test_cabecalho_do_edital_repetido_na_errata_nao_vira_edital(tmp_path):
    errata = "ERRATA\n\nEDITAL DBF Nº 016/2020\nOnde se lê: “... 31.12.2021.”\nLeia-se: “... 31.01.2021.”\n"
    pdf = _caderno_em_duas_colunas(tmp_path, "Texto anterior.\n", errata, data="20200214")
    resultado = separar_caderno(pdf)
    assert resultado.atos == () and [e.nome_padrao for e in resultado.erratas] == ["Edital 016-2020 Errata.pdf"]


# ---------------------------------------------------------------------------
# Escopo
# ---------------------------------------------------------------------------


def _referido(especie=DECRETO, numero="58509", ano="2025", orgao=None):
    return modulo_errata.AtoReferido(especie, numero, ano, orgao)


@pytest.mark.parametrize(
    ("referido", "nomes", "no_lote", "texto", "entra"),
    [
        (_referido(), {"Decreto 58509.pdf"}, set(), "ERRATA\nNo art. 1º", True),  # original na base
        (_referido(), set(), {("Decreto", "58509", None)}, "ERRATA\nNo art. 1º", True),  # no lote
        (_referido(), set(), set(), ERRATA_58509, True),  # cita o PROIND
        (_referido(), {"Decreto 58509 Errata.pdf"}, set(), "ERRATA\nNo art. 1º", False),  # só a errata
        (_referido(EDITAL, "014", "2020", "DPC"), {"Edital 014-2020.pdf"}, set(), "ERRATA", False),  # outro órgão
        (_referido(EDITAL, "064", None, "DBF"), set(), set(), "ERRATA", False),  # sem ano
        (_referido(EDITAL, "064", "2025", "DBF"), {"Edital 064-2025.pdf"}, set(), "ERRATA", True),
        # Sem o órgão junto do número: só com sinal da DBF no texto (decisão de 07/12/2026). A
        # errata de 11/11/2011 é de uma seleção pública e a base tem editais 003/2011 da DBF.
        (_referido(EDITAL, "003", "2011"), {"Edital 003-2011 Peap.pdf"}, set(),
         "ERRATA\nNa publicação do dia 10/11/2011, referente ao PROCESSO Nº 034/2011 – EDITAL DE SELEÇÃO "
         "Nº 003/2011, onde se lê: Data final para recebimento das propostas", False),
        (_referido(EDITAL, "003", "2011"), {"Edital 003-2011 Peap.pdf"}, set(),
         "ERRATA\nNo Edital nº 003/2011 da Diretoria de Benefícios Fiscais, onde se lê", True),
        (_referido(EDITAL, "003", "2011"), {"Edital 003-2011 Peap.pdf"}, set(),
         "ERRATA\nNo Edital nº 003/2011, referente ao CACEPE nº 0293387-00, onde se lê", True),
        (_referido(EDITAL, "003", "2011"), set(), set(),
         "ERRATA\nNo Edital nº 003/2011 do PRODEAUTO, onde se lê", True),
    ],
)
def test_escopo_da_errata(referido, nomes, no_lote, texto, entra):
    assert modulo_errata.escopo(referido, texto, nomes, no_lote)[0] is entra


# ---------------------------------------------------------------------------
# Arquivo da errata (normalizador)
# ---------------------------------------------------------------------------


def test_nota_da_publicacao():
    assert nota_da_publicacao(date(2025, 5, 14), 10, 2) == NOTA_58509
    assert nota_da_publicacao(date(2025, 3, 4), 3, 1).startswith("(Publicada no Diário Oficial de 4 de março de 2025")


def test_estrutura_da_errata_de_decreto():
    blocos = estruturar_errata(ERRATA_58509, DECRETO, NOTA_58509, _decreto_58509_da_base()).blocos
    assert (blocos[0].estilo, blocos[0].texto) == (Estilo.TITULO, "DECRETO Nº 58.509, DE 29 DE ABRIL DE 2025.")
    assert (blocos[1].estilo, blocos[1].texto) == (Estilo.CORPO, NOTA_VIDE_ERRATA)
    inicio = next(i for i, b in enumerate(blocos) if b.texto == "ERRATA")
    assert [(b.estilo, b.texto[:20]) for b in blocos[inicio:]] == [
        (Estilo.TITULO, "ERRATA"), (Estilo.ASSINATURA, NOTA_58509[:20]),
        (Estilo.CORPO, "No art. 1º do Decret"), (Estilo.CORPO, "Onde se lê:"),
        (Estilo.CORPO, "“Art. 1º O contribui"), (Estilo.CORPO, "Leia-se:"), (Estilo.CORPO, "“Art. 1º O contribui"),
    ]


def test_errata_de_decreto_gerada_e_identica_a_da_base(tmp_path):
    gerado = gerar_pdf_da_errata(ERRATA_58509, DECRETO, tmp_path, "Decreto 58509 Errata.pdf", NOTA_58509,
                                 _decreto_58509_da_base())
    assert comparacao.comparar_com_base(ler_pdf(gerado).texto, AMOSTRAS / "Decreto 58509 Errata.pdf").identico
    with pymupdf.open(gerado) as doc:
        negrito = [s["text"].strip() for p in doc for b in p.get_text("dict")["blocks"] for l in b.get("lines", [])
                   for s in l["spans"] if "Bold" in s["font"]]
    assert negrito == ["DECRETO Nº 58.509, DE 29 DE ABRIL DE 2025.", "ERRATA"]  # como na base


def test_errata_de_edital_gerada_e_identica_a_da_base(tmp_path):
    gerado = gerar_pdf_da_errata(ERRATA_064, EDITAL, tmp_path, "Edital 064-2025 Errata.pdf", "")
    assert comparacao.comparar_com_base(ler_pdf(gerado).texto, AMOSTRAS / "Edital 064-2025 Errata.pdf").identico
    blocos = estruturar_errata(ERRATA_064, EDITAL, "").blocos
    assert [b.estilo for b in blocos] == [
        Estilo.TITULO, Estilo.CORPO, Estilo.CORPO, Estilo.CORPO, Estilo.ASSINATURA, Estilo.NOME_ASSINANTE,
        Estilo.ASSINATURA,
    ]


def test_contem_a_errata():
    base = ler_pdf(AMOSTRAS / "Decreto 58509 Errata.pdf").texto
    assert modulo_errata.contem_a_errata(base, ERRATA_58509)
    assert not modulo_errata.contem_a_errata(base, ERRATA_58509.replace("0002-30", "0003-30"))


def test_publicacao_leva_a_coluna_nos_metadados():
    publicacao = Publicacao(date(2025, 5, 14), "20250514_ResumoDiario.pdf", 10, coluna=2)
    assert Publicacao.de_dict(publicacao.para_dict()) == publicacao
    with pytest.raises(ValueError, match="coluna"):
        Publicacao.de_dict({**publicacao.para_dict(), "coluna": 0})


# ---------------------------------------------------------------------------
# Lote
# ---------------------------------------------------------------------------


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


def _errata_em_pendentes(
    cfg, texto=ERRATA_58509, especie=DECRETO, numero="58509", ano="2025", coluna=2, dia=date(2025, 5, 14)
) -> Path:
    caderno = f"{dia:%Y%m%d}_ResumoDiario.pdf"
    errata = ErrataSeparada(especie, numero, ano, None, texto, 10, 10, coluna, data_publicacao=dia, caderno=caderno)
    return gravar_pdf_do_ato(errata, cfg.pasta_temp / f"{errata.rotulo} - {caderno[:-4]} p10.pdf")


def _base_com_o_decreto(cfg) -> None:
    criar_pdf_texto(cfg.pasta_dbf / "Decreto 58509.pdf", _decreto_58509_da_base())


def test_lote_grava_a_errata_de_decreto_e_mantem_o_original(cfg):
    _base_com_o_decreto(cfg)
    original = (cfg.pasta_dbf / "Decreto 58509.pdf").read_bytes()
    _errata_em_pendentes(cfg)
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    assert (cfg.pasta_dbf / "Decreto 58509.pdf").read_bytes() == original
    gravado = ler_pdf(cfg.pasta_dbf / "Decreto 58509 Errata.pdf").texto
    assert NOTA_VIDE_ERRATA in gravado and "pág. 10, coluna 2" in " ".join(gravado.split())
    (entrada,) = Registro.carregar(cfg.registro).entradas
    assert (entrada.especie, entrada.numero, entrada.arquivo) == ("Decreto Errata", "58509", "Decreto 58509 Errata.pdf")
    # A mesma errata de novo: já registrada.
    _errata_em_pendentes(cfg)
    assert executar(cfg) == {Destino.DESCARTADO_DUPLICADO: 1}


def test_lote_grava_a_errata_de_edital_sem_precisar_do_original(cfg):
    (cfg.pasta_dbf / "Decreto 1.pdf").write_bytes(b"base nao vazia")
    _errata_em_pendentes(cfg, ERRATA_064, EDITAL, "064", "2025")
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    gravado = ler_pdf(cfg.pasta_dbf / "Edital 064-2025 Errata.pdf").texto
    assert comparacao.comparar_textos(gravado, comparacao.sem_moldura_da_base(
        ler_pdf(AMOSTRAS / "Edital 064-2025 Errata.pdf").texto)).identico


@pytest.mark.parametrize(
    ("preparar", "motivo"),
    [
        (lambda cfg: (cfg.pasta_dbf / "Decreto 1.pdf").write_bytes(b"x"), "não está na base"),
        (lambda cfg: (cfg.pasta_dbf / "Decreto 58509.pdf").write_bytes(b"%PDF-1.4 quebrado"), "não tem texto legível"),
    ],
)
def test_lote_manda_para_revisao_sem_o_original_legivel(cfg, caplog, preparar, motivo):
    preparar(cfg)
    _errata_em_pendentes(cfg)
    assert executar(cfg) == {Destino.ENVIADO_ERROS: 1}
    assert any(motivo in r.getMessage() for r in caplog.records)


def test_original_em_imagem_a_errata_vem_depois_das_paginas_do_original(cfg):
    # Decisão de 09/12/2026 (Decreto 32.020/2008, cuja base é imagem): o arquivo da errata copia
    # as páginas do original e acrescenta as da errata, sem a nota "vide errata".
    criar_pdf_imagem(cfg.pasta_dbf / "Decreto 58509.pdf")
    _errata_em_pendentes(cfg)
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    gravado = cfg.pasta_dbf / "Decreto 58509 Errata.pdf"
    with pymupdf.open(gravado) as doc:
        assert doc.page_count >= 2
        assert not doc[0].get_text().strip() and doc[0].get_images()  # a página do original
        final = " ".join(doc[1].get_text().split())
    assert final.startswith("ERRATA") and "pág. 10, coluna 2" in final and "0002-30" in final
    assert NOTA_VIDE_ERRATA not in ler_pdf(gravado).texto
    # A mesma errata noutra publicação: o arquivo juntado é lido pelas páginas da errata.
    _errata_em_pendentes(cfg, dia=date(2025, 5, 16))
    assert executar(cfg) == {Destino.DESCARTADO_DUPLICADO: 1}
    # Outra errata: "Errata 2", também depois das páginas do original.
    _errata_em_pendentes(cfg, ERRATA_58509.replace("0002-30", "0003-30"), dia=date(2025, 6, 2))
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    texto = " ".join(ler_pdf(cfg.pasta_dbf / "Decreto 58509 Errata 2.pdf").texto.split())
    assert "0003-30" in texto and "0002-30" not in texto


@pytest.mark.parametrize("original_em_imagem", [False, True])
def test_simulacao_compara_a_segunda_errata_com_a_simulada(cfg, original_em_imagem):
    # Na simulação a primeira errata não é escrita; a segunda do mesmo decreto é comparada com
    # o texto dela (antes ia para revisão: "não tem texto legível").
    if original_em_imagem:
        criar_pdf_imagem(cfg.pasta_dbf / "Decreto 58509.pdf")
    else:
        _base_com_o_decreto(cfg)
    _errata_em_pendentes(cfg)
    _errata_em_pendentes(cfg, dia=date(2025, 5, 16))
    _errata_em_pendentes(cfg, ERRATA_58509.replace("0002-30", "0003-30"), dia=date(2025, 6, 2))
    assert executar(cfg, simular=True) == {Destino.CONCLUIDO: 2, Destino.DESCARTADO_DUPLICADO: 1}
    assert not (cfg.pasta_dbf / "Decreto 58509 Errata.pdf").exists()


def test_errata_da_base_so_em_imagem_continua_em_revisao(cfg, caplog):
    _base_com_o_decreto(cfg)
    criar_pdf_imagem(cfg.pasta_dbf / "Decreto 58509 Errata.pdf")
    _errata_em_pendentes(cfg)
    assert executar(cfg) == {Destino.ENVIADO_ERROS: 1}
    assert any("confira se é esta errata" in r.getMessage() for r in caplog.records)


def test_lote_sem_a_coluna_manda_para_revisao(cfg, caplog):
    _base_com_o_decreto(cfg)
    _errata_em_pendentes(cfg, coluna=None)
    assert executar(cfg) == {Destino.ENVIADO_ERROS: 1}
    assert any("coluna" in r.getMessage() for r in caplog.records)


def test_errata_ja_na_base_igual_e_descartada_e_outra_vira_errata_2(cfg, caplog):
    _base_com_o_decreto(cfg)
    gerar_pdf_da_errata(ERRATA_58509, DECRETO, cfg.pasta_dbf, "Decreto 58509 Errata.pdf", NOTA_58509,
                        _decreto_58509_da_base())
    _errata_em_pendentes(cfg)
    assert executar(cfg) == {Destino.DESCARTADO_DUPLICADO: 1}
    # Outra publicação, com outro texto: a segunda errata do decreto (decisão de 01/12/2026).
    segunda = ERRATA_58509.replace("0002-30", "0003-30")
    _errata_em_pendentes(cfg, segunda, dia=date(2025, 6, 2))
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    texto = " ".join(ler_pdf(cfg.pasta_dbf / "Decreto 58509 Errata 2.pdf").texto.split())
    assert "0003-30" in texto and "0002-30" not in texto  # só a segunda errata, com o decreto da base
    assert "(Publicada no Diário Oficial de 2 de junho de 2025, pág. 10, coluna 2.)" in texto
    # A segunda de novo, em outra publicação: já está na "Errata 2". Uma terceira vira "Errata 3".
    _errata_em_pendentes(cfg, segunda, dia=date(2025, 6, 3))
    assert executar(cfg) == {Destino.DESCARTADO_DUPLICADO: 1}
    _errata_em_pendentes(cfg, ERRATA_58509.replace("0002-30", "0004-30"), dia=date(2025, 6, 4))
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    assert sorted(p.name for p in cfg.pasta_dbf.iterdir() if "Errata" in p.name) == [
        "Decreto 58509 Errata 2.pdf", "Decreto 58509 Errata 3.pdf", "Decreto 58509 Errata.pdf",
    ]
    arquivos = [e.arquivo for e in Registro.carregar(cfg.registro).entradas if e.arquivo]
    assert arquivos == ["Decreto 58509 Errata 2.pdf", "Decreto 58509 Errata 3.pdf"]


def test_segunda_errata_de_edital(cfg):
    (cfg.pasta_dbf / "Decreto 1.pdf").write_bytes(b"base nao vazia")
    gerar_pdf_da_errata(ERRATA_064, EDITAL, cfg.pasta_dbf, "Edital 064-2025 Errata.pdf", "")
    _errata_em_pendentes(cfg, ERRATA_064.replace("18.07.2026", "17.07.2026"), EDITAL, "064", "2025")
    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    assert "17.07.2026" in ler_pdf(cfg.pasta_dbf / "Edital 064-2025 Errata 2.pdf").texto


def test_errata_da_base_sem_texto_vai_para_revisao(cfg, caplog):
    _base_com_o_decreto(cfg)
    criar_pdf_imagem(cfg.pasta_dbf / "Decreto 58509 Errata.pdf")
    _errata_em_pendentes(cfg)
    assert executar(cfg) == {Destino.ENVIADO_ERROS: 1}
    assert any("Decreto 58509 Errata.pdf da base não tem texto legível" in r.getMessage() for r in caplog.records)


def test_nome_e_ordem_da_errata():
    assert DECRETO.nome_da_errata("58509", ordem=2) == "Decreto 58509 Errata 2.pdf"
    assert EDITAL.nome_da_errata("64", "2025", 3) == "Edital 064-2025 Errata 3.pdf"
    assert [DECRETO.ordem_da_errata(n, "58509") for n in (
        "Decreto 58509 Errata.pdf", "decreto 58509 errata 2.pdf", "Decreto 58509 Errata 12.pdf",
        "Decreto 58509 Errata 1.pdf", "Decreto 58509 Errata x.pdf", "Decreto 58509.pdf",
    )] == [1, 2, 12, None, None, None]
    with pytest.raises(ValueError):
        DECRETO.nome_da_errata("58509", ordem=0)
    nomes = {"Decreto 58509.pdf", "Decreto 58509 Errata.pdf", "Decreto 58509 Errata 3.pdf", "Decreto 585090 Errata.pdf"}
    assert modulo_errata.erratas_na_base(DECRETO, "58509", None, nomes) == [
        "Decreto 58509 Errata.pdf", "Decreto 58509 Errata 3.pdf",
    ]
    assert modulo_errata.proxima_errata(DECRETO, "58509", None, nomes) == "Decreto 58509 Errata 4.pdf"
    assert modulo_errata.proxima_errata(DECRETO, "60000", None, nomes) == "Decreto 60000 Errata.pdf"


def test_separar_gravar_lote_e_limpeza_com_a_errata(cfg, caplog):
    from dbf_cepe import captura
    from dbf_cepe.pipeline.limpeza import avaliar
    from dbf_cepe.pipeline.relatorio import relatorio_dos_cadernos

    caplog.set_level(logging.INFO, logger="pipeline")
    cfg.pasta_cadernos.mkdir()
    _base_com_o_decreto(cfg)
    fora = (
        "ERRATA\nNo Preâmbulo, do Decreto nº 58.333, de 26 de março de 2025, que abre ao Orçamento Fiscal, "
        "onde se lê: X, leia-se: Y.\n"
    )
    pdf = _caderno_em_duas_colunas(cfg.pasta_cadernos, fora, ERRATA_58509.replace(" \n", "\n"))
    captura.gravar_manifesto(cfg.pasta_cadernos, {pdf.name: {"url": "x", "bytes": 1, "sha256": "x", "baixado_em": "x"}})

    relatorio_dos_cadernos(cfg, cfg.pasta_cadernos, gravar=True)

    linhas = [r.getMessage() for r in caplog.records]
    assert any("Decreto 58509 Errata.pdf | p. 1, coluna 2" in m and "ERRATA (gravada em pendentes: "
               "Decreto 58509.pdf está na base)" in m for m in linhas)
    assert any("Decreto 58333 Errata.pdf" in m and "fora do escopo da DBF" in m for m in linhas)
    assert [p.name for p in cfg.pasta_temp.iterdir()] == ["Decreto 58509 Errata - 20250514_ResumoDiario p1.pdf"]
    anotado = captura.ler_manifesto(cfg.pasta_cadernos)[pdf.name]["processamento"]["decretos_dbf"]
    assert anotado == [
        {"numero": "58509", "pagina": 1, "situacao": "ERRATA", "especie": "Decreto Errata", "ano": None}
    ]
    hoje = date(2026, 12, 1)
    (antes,) = avaliar(cfg, cfg.pasta_cadernos, hoje=hoje)
    assert any("pendentes" in m for m in antes.motivos)  # o lote ainda não rodou
    # Sem o PDF em pendentes e sem o registro, a errata anotada no manifesto ainda segura o caderno.
    (pendente,) = cfg.pasta_temp.iterdir()
    conteudo = pendente.read_bytes()
    pendente.unlink()
    (sem_pendente,) = avaliar(cfg, cfg.pasta_cadernos, hoje=hoje)
    assert sem_pendente.motivos == [
        "Decreto 58509 Errata não está no registro de publicações (o lote ainda não o processou)"
    ]
    pendente.write_bytes(conteudo)

    assert executar(cfg) == {Destino.CONCLUIDO: 1}
    assert ler_pdf(cfg.pasta_dbf / "Decreto 58509 Errata.pdf").texto.count("pág. 1, coluna 2") == 1
    (depois,) = avaliar(cfg, cfg.pasta_cadernos, hoje=hoje)
    assert depois.motivos == []


@pytest.mark.parametrize(
    ("na_base", "situacao"),
    [
        (ERRATA_58509, "já existe na DBF (Decreto 58509 Errata.pdf traz esta errata)"),
        (ERRATA_58509.replace("0002-30", "0009-30"), "ERRATA (gravada em pendentes: Decreto 58509.pdf está na base)"),
    ],
)
def test_separar_com_uma_errata_do_ato_ja_na_base(cfg, caplog, na_base, situacao):
    from dbf_cepe.pipeline.relatorio import relatorio_dos_cadernos

    # Aspas retas e hífen: a fonte do PDF sintético não tem as aspas curvas nem o travessão
    # (sairiam como "?" no caderno).
    def retas(texto: str) -> str:
        return texto.replace("“", '"').replace("”", '"').replace("–", "-")

    caplog.set_level(logging.INFO, logger="pipeline")
    cfg.pasta_cadernos.mkdir()
    _base_com_o_decreto(cfg)
    gerar_pdf_da_errata(retas(na_base), DECRETO, cfg.pasta_dbf, "Decreto 58509 Errata.pdf", NOTA_58509,
                        _decreto_58509_da_base())
    # Várias linhas na coluna da esquerda: com uma só, os blocos das duas colunas se juntam.
    esquerda = "Texto da coluna da esquerda,\ncom várias linhas,\npara a página ter duas colunas.\n" * 3
    _caderno_em_duas_colunas(cfg.pasta_cadernos, esquerda, retas(ERRATA_58509).replace(" \n", "\n"))
    relatorio_dos_cadernos(cfg, cfg.pasta_cadernos, gravar=True)
    assert any("Decreto 58509 Errata.pdf | p. 1, coluna 2" in r.getMessage() and situacao in r.getMessage()
               for r in caplog.records)
