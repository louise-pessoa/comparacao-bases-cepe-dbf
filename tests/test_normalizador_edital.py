"""Layout do edital normalizado (decisão de 30/11/2026: manter o formato da base): a parte
textual do PDF que o SDOE emite para o ato (tests/amostras/Edital 035-2026.pdf), sem o brasão,
o selo de certificação e a página de protocolo."""

from __future__ import annotations

from collections import Counter

import pymupdf
import pytest

from conftest import AMOSTRAS
from dbf_cepe.leitura.identificador import StatusIdentificacao, identificar
from dbf_cepe.leitura.reader import ler_pdf
from dbf_cepe.leitura.separador import separar_caderno, separar_texto
from dbf_cepe.pipeline import comparacao
from dbf_cepe.pipeline.exportador import gravar_pdf_do_ato
from dbf_cepe.pipeline.normalizador import Estilo, estruturar, gerar_pdf_normalizado
from dbf_cepe.regras import especies
from dbf_cepe.regras.especies import DECRETO, EDITAL

# Edital de 2010 como sai do caderno de 19/03/2010 (página 47): cabeçalho em três linhas.
EDITAL_2010 = (
    "EDITAL DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE\nPORTUÁRIA\nDBM Nº 01/2010\n"
    "A Diretoria de Benefícios Fiscais e Relações com os Municípios –\n"
    "DBM, nos termos do que dispõe as normas contidas na Lei nº\n"
    "13.942, de 04/12/2009 e no Decreto nº 34.560, de 05/02/2010, e\n"
    "alterações, que tratam do credenciamento de contribuintes com a\n"
    "finalidade de estimular a ampliação do volume das operações de\n"
    "importação, e de acordo com o despacho autorizativo para\n"
    "importação nº 01/2010, de 17/03/2010, resolve credenciar o\n"
    "contribuinte GRILLO LTDA, CACEPE nº 0296862-29, processo nº\n"
    "2010.000000580715-54, produzindo seus efeitos a partir de\n"
    "17/03/2010.\nRecife, 18 de março de 2010\nROBERTO DE ABREU E LIMA ALMEIDA\nDIRETOR\n"
)


@pytest.fixture
def edital_ativo(monkeypatch):
    monkeypatch.setattr(especies, "ESPECIES_ATIVAS", (DECRETO, EDITAL))


def _do_sdoe():
    (ato,) = separar_caderno(AMOSTRAS / "Edital 035-2026.pdf", (EDITAL,)).atos
    return ato


def test_estrutura_do_edital_de_2026():
    blocos = estruturar(_do_sdoe().texto, EDITAL).blocos
    assert [(b.estilo, b.texto) for b in blocos[:2]] == [
        (Estilo.TITULO, "EDITAL DBF Nº 035/2026"),
        (Estilo.TITULO, "CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA"),
    ]
    # O primeiro parágrafo junta as quatro linhas cheias do Diário.
    assert blocos[2].estilo is Estilo.CORPO
    assert blocos[2].texto.startswith("A Diretoria de Benefícios Fiscais - DBF")
    assert blocos[2].texto.endswith("conforme § 1º do art. 3º do anexo 27 do Decreto n° 44.650, de 2017.")
    # A tabela fica com uma célula por linha (decisão de 30/11/2026).
    textos = [b.texto for b in blocos]
    assert textos[textos.index("PROCESSO") : textos.index("PROCESSO") + 3] == ["PROCESSO", "NOME EMPRESARIAL", "CNPJ"]
    assert [(b.estilo, b.texto) for b in blocos[-3:]] == [
        (Estilo.ASSINATURA, "Recife, 03 de julho de 2026."),
        (Estilo.NOME_ASSINANTE, "Felipe de Moraes Chaves"),
        (Estilo.ASSINATURA, "Diretor"),
    ]


def test_estrutura_do_edital_de_2010_com_o_titulo_em_tres_linhas():
    blocos = estruturar(EDITAL_2010, EDITAL).blocos
    assert [b.texto for b in blocos if b.estilo is Estilo.TITULO] == [
        "EDITAL DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE", "PORTUÁRIA", "DBM Nº 01/2010",
    ]
    corpo = [b for b in blocos if b.estilo is Estilo.CORPO]
    assert len(corpo) == 1 and corpo[0].texto.endswith("produzindo seus efeitos a partir de 17/03/2010.")
    assert [b.estilo for b in blocos[-3:]] == [Estilo.ASSINATURA, Estilo.NOME_ASSINANTE, Estilo.ASSINATURA]


def test_pdf_do_edital_tem_as_medidas_do_sdoe_e_nada_da_certificacao(edital_ativo, tmp_path):
    pendente = gravar_pdf_do_ato(_do_sdoe(), tmp_path / "pendentes" / "Edital 035-2026.pdf")
    ident = identificar(ler_pdf(pendente).texto)
    gerado = gerar_pdf_normalizado(pendente, ident, tmp_path / "normalizados")
    assert gerado.name == "Edital 035-2026.pdf"
    with pymupdf.open(gerado) as doc:
        assert doc.page_count == 1 and (doc[0].rect.width, doc[0].rect.height) == (612, 792)  # Carta
        assert not doc[0].get_images()  # sem brasão
        linhas = [l for b in doc[0].get_text("dict")["blocks"] for l in b.get("lines", [])]
    # O fpdf2 grava a negrito como "LiberationSansBold" (o SDOE, "LiberationSans-Bold"): a mesma fonte.
    fontes = Counter((s["font"].replace("-", ""), round(s["size"], 1)) for l in linhas for s in l["spans"] if s["text"].strip())
    assert set(fontes) == {("LiberationSans", 9.5), ("LiberationSansBold", 9.5)}
    negrito = [s["text"].strip() for l in linhas for s in l["spans"] if "Bold" in s["font"]]
    assert negrito == ["EDITAL DBF Nº 035/2026", "CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA", "Felipe de Moraes Chaves"]
    assert min(l["bbox"][0] for l in linhas) == pytest.approx(20, abs=1)  # margem de 20 pt
    texto = ler_pdf(gerado).texto
    assert "CERTIFICADO" not in texto and "PROTOCOLO" not in texto and "verificação" not in texto
    # O texto do edital normalizado é o mesmo do arquivo da base.
    assert comparacao.comparar_com_base(texto, AMOSTRAS / "Edital 035-2026.pdf").identico


def test_pdf_do_edital_de_2010_e_identico_ao_word_da_base(edital_ativo, tmp_path):
    (ato,), _ = separar_texto(EDITAL_2010, especies=(EDITAL,))
    pendente = gravar_pdf_do_ato(ato, tmp_path / "pendentes" / "Edital 001-2010.pdf")
    ident = identificar(ler_pdf(pendente).texto)
    assert ident.status is StatusIdentificacao.IDENTIFICADO and ident.tipo.nome == "CREDENCIAMENTO"
    gerado = gerar_pdf_normalizado(pendente, ident, tmp_path / "normalizados")
    assert gerado.name == "Edital 001-2010.pdf"
    assert comparacao.comparar_com_base(ler_pdf(gerado).texto, AMOSTRAS / "Edital 001-2010 Peap.pdf").identico


def test_no_intermediario_do_edital_cada_linha_do_diario_e_uma_linha(edital_ativo, tmp_path):
    ato = _do_sdoe()
    pendente = gravar_pdf_do_ato(ato, tmp_path / "Edital 035-2026.pdf")
    linhas_do_pdf = [l for l in ler_pdf(pendente).texto.split("\n") if l.strip()]
    assert linhas_do_pdf == [l.strip() for l in ato.texto.split("\n") if l.strip()]


def test_linhas_do_edital_com_11_8_pt_sem_linha_em_branco(edital_ativo, tmp_path):
    pendente = gravar_pdf_do_ato(_do_sdoe(), tmp_path / "pendentes" / "Edital 035-2026.pdf")
    gerado = gerar_pdf_normalizado(pendente, identificar(ler_pdf(pendente).texto), tmp_path / "normalizados")
    with pymupdf.open(gerado) as doc:
        topos = sorted({round(l["bbox"][1], 1) for b in doc[0].get_text("dict")["blocks"] for l in b.get("lines", [])})
    passos = {round(b - a, 1) for a, b in zip(topos, topos[1:])}
    assert passos == {11.8}  # como no SDOE: nenhum salto de linha em branco


def test_no_intermediario_do_decreto_a_linha_longa_continua_quebrando(tmp_path):
    # Só o edital mantém a linha do Diário inteira: o layout do decreto já validado depende das
    # quebras do intermediário (pontilhado em linha própria).
    longa = "Art. 2º " + "texto do artigo " * 9 + "fim."  # uma vez e meia a largura: no edital, caberia encolhida
    (ato,), _ = separar_texto(
        "DECRETO Nº 60.001, DE 25 DE JUNHO DE 2026.\nDispõe sobre X.\nA GOVERNADORA DO ESTADO, no uso\n"
        f"DECRETA:\n{longa}\nIndependência do Brasil.\n",
        especies=(DECRETO,),
    )
    pendente = gravar_pdf_do_ato(ato, tmp_path / "Decreto 60001.pdf")
    linhas = [l for l in ler_pdf(pendente).texto.split("\n") if l.strip()]
    assert len(linhas) > len([l for l in ato.texto.split("\n") if l.strip()])
