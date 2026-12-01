"""Editais e erratas da base da DBF (tests/amostras), enviados pela responsável pelo projeto em
27/11/2026. A base guarda o edital em três formatos, conforme o ano:
  - 2025 em diante: o PDF que o SDOE da CEPE emite para o ato (cabeçalho do Diário, texto em
    LiberationSans e uma página de "PROTOCOLO DE ASSINATURAS") - Edital 035-2026, Edital
    064-2025 Errata;
  - 2019: um Word com a imagem da página do Diário, sem texto (só por OCR) - Edital 080-2019;
  - 2010: o texto redigitado no Word, com "SECRETARIA DA FAZENDA" no topo - Edital 001-2010 Peap.
A errata de decreto é o decreto da base com a errata no fim (Decreto 58509 Errata)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from dbf_cepe.config import Configuracao
from dbf_cepe.leitura.reader import StatusLeitura, ler_pdf
from dbf_cepe.leitura.separador import separar_caderno
from dbf_cepe.pipeline import comparacao
from dbf_cepe.regras.especies import DECRETO, EDITAL
from dbf_cepe.regras.regras_atos import identificar as identificar_atos

AMOSTRAS = Path(__file__).parent / "amostras"
TEM_TESSERACT = shutil.which("tesseract") is not None


def test_o_pdf_do_sdoe_separado_como_caderno_e_identico_a_si_mesmo_sem_a_moldura():
    # O próprio PDF do SDOE serve de "caderno": o edital separado dele é o texto do ato, e a
    # comparação com o mesmo PDF como base (com o topo do Diário e o protocolo) dá idêntico.
    pdf = AMOSTRAS / "Edital 035-2026.pdf"
    (ato,) = [a for a in separar_caderno(pdf, (EDITAL,)).atos]
    assert (ato.numero, ato.ano, ato.orgao, ato.nome_padrao) == ("035", "2026", "DBF", "Edital 035-2026.pdf")
    assert ato.texto.split("\n")[-3:] == ["Recife, 03 de julho de 2026.", "Felipe de Moraes Chaves", "Diretor"]
    assert comparacao.comparar_com_base(ato.texto, pdf).identico


def test_sem_moldura_deixa_so_o_ato_no_pdf_do_sdoe():
    texto = comparacao.sem_moldura_da_base(ler_pdf(AMOSTRAS / "Edital 035-2026.pdf").texto).strip()
    assert texto.startswith("EDITAL DBF Nº 035/2026")
    assert texto.endswith("Diretor")
    assert "PROTOCOLO DE ASSINATURAS" not in texto and "CERTIFICADO DIGITALMENTE" not in texto


def test_word_de_2010_sem_o_titulo_da_secao():
    texto = comparacao.sem_moldura_da_base(ler_pdf(AMOSTRAS / "Edital 001-2010 Peap.pdf").texto).strip()
    assert texto.startswith("EDITAL DE CREDENCIAMENTO DE ESTÍMULO À")
    # O arquivo da base tem sufixo, mas é do mesmo número que "DBM Nº 01/2010".
    assert EDITAL.e_da_familia("Edital 001-2010 Peap.pdf", "01", "2010")


def test_edital_de_2019_e_imagem():
    assert ler_pdf(AMOSTRAS / "Edital 080-2019.pdf").status is StatusLeitura.IMAGEM


@pytest.mark.ocr
@pytest.mark.skipif(not TEM_TESSERACT, reason="Tesseract não instalado")
def test_edital_de_2019_e_comparado_por_ocr(tmp_path):
    cfg = Configuracao(
        pasta_temp=tmp_path / "t", pasta_cadernos=tmp_path / "c", pasta_erros=tmp_path / "e",
        pasta_ocr=tmp_path / "o", pasta_normalizados=tmp_path / "n", pasta_logs=tmp_path / "l",
        pasta_dbf=AMOSTRAS,
    )
    # Texto do edital como sai do caderno de 21/05/2019 (página 11).
    diario = (
        "EDITAL DBF Nº 080/2019\n CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA\n"
        "A Diretoria de Controle e Acompanhamento de Benefícios Fiscais – DBF, considerando o disposto no art. 3º do "
        "Decreto nº 34.560, de\n5.2.2010, que trata do credenciamento previsto do inciso IV do § 3º do art. 2º do "
        "mencionado Decreto, que regulamenta o Programa de\nEstímulo à Atividade Portuária, e de acordo com o Despacho "
        "Autorizativo para Importação nº 106/2019, resolve credenciar o contribuinte\nLUA NOVA COMÉRCIO DE ELETRÔNICOS "
        "LTDA., inscrito no CACEPE sob o nº 0800250-99, processo Nº 2019.000002355905-35,\ntendo como termo inicial "
        "21.05.2019 e, como termo final, 20.05.2020. . Os efeitos deste edital ficam condicionados ao cumprimento dos\n"
        "requisitos previstos no Convênio ICMS nº 190, de 15 de dezembro de 2017.\nRecife, 20 de maio de 2019.\n"
        "Roberto Rodrigues Arraes\nDiretor\n"
    )
    resultado = comparacao.comparar_com_base(diario, AMOSTRAS / "Edital 080-2019.pdf", cfg)
    assert resultado.por_ocr and resultado.identico


def test_errata_de_edital_do_sdoe_aponta_o_edital_da_dbf():
    texto = ler_pdf(AMOSTRAS / "Edital 064-2025 Errata.pdf").texto
    (errata,) = [a for a in identificar_atos(texto) if a.especie == "Errata"]
    assert (errata.destino, errata.ref_numero, errata.ref_ano, errata.ref_orgao) == ("edital", "064", "2025", "DBF")
    assert EDITAL.nome_na_base(errata.ref_numero, errata.ref_ano) == "Edital 064-2025.pdf"


def test_errata_de_decreto_e_o_decreto_com_a_errata_no_fim():
    texto = ler_pdf(AMOSTRAS / "Decreto 58509 Errata.pdf").texto
    assert "(Vide errata no final do texto.)" in texto
    assert "(Publicada no Diário Oficial de 14 de maio de 2025, pág. 10, coluna 2.)" in texto
    assert texto.index("Governadora do Estado") < texto.index("ERRATA") < texto.index("Onde se lê")
    # A errata não é uma publicação do número: fica fora da família (regra de republicação).
    assert not DECRETO.e_da_familia("Decreto 58509 Errata.pdf", "58509")
    assert DECRETO.e_errata("Decreto 58509 Errata.pdf", "58509")
