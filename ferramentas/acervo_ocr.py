"""OCR das páginas do acervo digitalizado (ferramentas/acervo_sdoe.py) em duas fases e conferência
dos números que trazem dígito verificador (CNPJ e CACEPE).

Fase 1 (toda página, uma chamada do Tesseract): a página ampliada 2x vira o TSV, com o texto e
a posição de cada palavra. O PDF do dia é o JPEG original de cada página com o texto invisível
por cima, palavra por palavra na posição do TSV (pesquisável): ~0,75 MB por página (embutir a
imagem ampliada, como antes, dava ~4 MB). O PDF não vem do Tesseract: a saída em PDF dele
precisa de arquivos (configs/pdf, pdf.ttf) que a pasta de idiomas própria (OCR_TESSDATA, só com
o por.traineddata) não tem, e sem eles ele não grava o PDF e não dá erro (visto no Windows em
11/12/2026). O PyMuPDF não pode rodar em várias threads ao mesmo tempo: as threads do OCR só
chamam o Tesseract, e o PDF é montado sob `TRAVA_DO_PYMUPDF`.

Fase 2 (só nas páginas com título de decreto e na página seguinte): cada linha que traz um CNPJ
ou um CACEPE (ou o rótulo deles) é recortada da imagem e relida em `VARIANTES` (ampliações e
tratamentos diferentes). Teste de 10/12/2026 em 30/11/1999 (2 páginas de decreto, 10 números
conferidos na imagem): o OCR da fase 1 acertou 8; juntando as releituras, os 10, em ~1 s por
página. Recortar a página em colunas não serviu: anúncios de largura inteira e páginas de 4
colunas desfazem as colunas.

Conferência (por número, juntando a leitura da fase 1 e as releituras):
  - CNPJ: dois dígitos verificadores (módulo 11). Os de 1999 vinham com 15 algarismos (um 0 a
    mais na frente), tirado antes da conta;
  - CACEPE antigo de PE (14 algarismos, 18.1.040.0228422-7): pesos 5,4,3,2,1,9,8,7,6,5,4,3,2,
    resto por 11, dígito 0 se o resto for 0 ou 1, senão 11 - resto. Conferido em 12 de 13
    números lidos na imagem (o 13º, 18.1.090.010.3580-2, saiu impresso com um ponto a mais e
    pode ter erro de impressão). Um só dígito: um número errado passa por acaso 1 vez em 11;
  - "confere": a leitura da fase 1 passa no verificador e nenhuma outra leitura válida diverge;
    "corrigido": a fase 1 errou e uma releitura válida (para o CACEPE, repetida em pelo menos
    duas leituras) é a única válida; "revisar": nenhuma leitura válida, leituras válidas
    diferentes, ou CACEPE válido numa leitura só.

Conferência humana (decisão de 21/12/2026): o que fica em "revisar" é conferido na imagem, um
por um, pelo terminal (python -m ferramentas.conferir_acervo). Cada decisão vai para
conferencia_manual.json, na pasta do mês, e não para o CSV: o conferencia.csv é refeito a partir
dos .conferencia.json dos dias sempre que o OCR do mês roda, e o que se digitasse nele se perdia.
O CSV junta as decisões (situação "revisado", colunas conferido e nota). Uma decisão só vale para
o item com as mesmas leituras: se o OCR do dia for refeito e ler outra coisa, o item volta a
"revisar". O CSV mexido à mão (no Excel, por exemplo) não é sobrescrito sem cópia: antes de
refazê-lo, ele é guardado como conferencia_editado_AAAAMMDD-HHMMSS.csv.

Escopo da DBF (decisão de 22/12/2026): o decreto mais antigo da base da DBF é o 23.239, de
07/05/2001, do PRODEPE (Lei 11.675, de 11/10/1999). O item "revisar" de um decreto cujo cabeçalho
(do título ao "DECRETA:", no .txt do dia) não cita programa da DBF passa a "fora da DBF" e sai da
conferência humana; continua no CSV. A busca tolera os erros do OCR no número da lei e na sigla
(errar para o lado de "é da DBF" só manda o item para a conferência). Fica "revisar" na dúvida:
sem o "DECRETA" (texto embaralhado entre colunas, por exemplo) ou com o programa só no corpo.
O escopo sai do .txt na hora de montar o CSV e a fila: os dias já lidos não são refeitos.

Carimbo: as páginas foram autenticadas pela CEPE em 2005 com um carimbo em letra grande no pé,
impresso por cima das últimas linhas. Quando o texto de um decreto chega ao carimbo, o pé dele
pode estar ilegível (também na imagem): vai para "revisar".

O decreto de cada número é o último título "DECRETO Nº" antes dele na ordem de leitura do
Tesseract, na mesma página ou na anterior, desde que não haja um "PALÁCIO DO CAMPO DAS
PRINCESAS" (o fecho do decreto) entre os dois.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import tempfile
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path

AMPLIACAO = 2
DPI_DO_ACERVO = 140
# Releituras da fase 2: (ampliação, tratamento, modo de segmentação). 7: uma linha; 6: um bloco.
VARIANTES: tuple[tuple[int, str, int], ...] = (
    (2, "nenhum", 7), (3, "nenhum", 7), (4, "nenhum", 7), (3, "nitidez", 7), (3, "nenhum", 6), (2, "binarizar", 7),
)
TIMEOUT_POR_CHAMADA = 120
# A página que passa de TIMEOUT_POR_CHAMADA (no teste de 14/12/2026, a 994 de 1999-04, com as outras
# lidas em paralelo) é lida de novo no fim do mês com este limite (em paralelo, no limite de páginas
# por vez que o OCR tiver no fim: ferramentas/acervo_sdoe.py, _ocr_dos_dias). Falhando de novo, ela
# entra no PDF sem texto e vai para o conferencia.csv como página a revisar.
TIMEOUT_DA_NOVA_TENTATIVA = 300
# Mudou o que a conferência grava? Suba a versão: o dia é refeito em vez de reaproveitado.
VERSAO_DA_CONFERENCIA = 1
EDICAO_MAXIMA_NO_MESMO_NUMERO = 3  # algarismos diferentes entre leituras do mesmo número

# O PyMuPDF não suporta threads em paralelo: todo uso dele no OCR do acervo passa por esta trava.
TRAVA_DO_PYMUPDF = threading.Lock()

CONFERE, CORRIGIDO, REVISAR = "confere", "corrigido", "revisar"
REVISADO = "revisado"  # era "revisar" e alguém conferiu na imagem (conferencia_manual.json)
FORA_DA_DBF = "fora da DBF"  # era "revisar", mas o cabeçalho do decreto não cita programa da DBF
NOTA_FORA_DA_DBF = "o cabeçalho do decreto não cita programa da DBF (PRODEPE e outros)"
CNPJ, CACEPE, CARIMBO, PAGINA = "CNPJ", "CACEPE", "CARIMBO", "PÁGINA"
COLUNAS_DO_CSV = ("data", "pagina", "decreto", "tipo", "lido", "escolhido", "situacao", "motivo", "leituras",
                  "conferido", "nota")
NOME_DAS_DECISOES = "conferencia_manual.json"
VERSAO_DAS_DECISOES = 1


class ErroOcrDoAcervo(Exception):
    """O Tesseract não está disponível ou falhou."""


class TempoEsgotado(ErroOcrDoAcervo):
    """O Tesseract passou do tempo máximo numa chamada (a página pode dar certo sozinha)."""


def _tempo_esgotado(erro: BaseException) -> bool:
    # O pytesseract avisa o limite com RuntimeError("Tesseract process timeout").
    return isinstance(erro, RuntimeError) and "timeout" in str(erro).casefold()


# ----------------------------------------------------------------------------
# Dígitos verificadores
# ----------------------------------------------------------------------------

_PESOS_CNPJ = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
_PESOS_CACEPE = (5, 4, 3, 2, 1, 9, 8, 7, 6, 5, 4, 3, 2)


def _digito(algarismos: str, pesos: tuple[int, ...]) -> str:
    resto = sum(int(a) * p for a, p in zip(algarismos, pesos, strict=True)) % 11
    return "0" if resto < 2 else str(11 - resto)


def cnpj_valido(algarismos: str) -> bool:
    if len(algarismos) != 14 or not algarismos.isdigit() or len(set(algarismos)) == 1:
        return False
    primeiro = _digito(algarismos[:12], _PESOS_CNPJ)
    return algarismos[12:] == primeiro + _digito(algarismos[:12] + primeiro, (6, *_PESOS_CNPJ))


def cacepe_valido(algarismos: str) -> bool:
    if len(algarismos) != 14 or not algarismos.isdigit() or len(set(algarismos)) == 1:
        return False
    return algarismos[13] == _digito(algarismos[:13], _PESOS_CACEPE)


VALIDADORES = {CNPJ: cnpj_valido, CACEPE: cacepe_valido}


def formatar(tipo: str, algarismos: str) -> str:
    """O número no formato impresso; com outro tamanho, os algarismos como vieram."""
    if len(algarismos) != 14:
        return algarismos
    a = algarismos
    if tipo == CNPJ:
        return f"{a[:2]}.{a[2:5]}.{a[5:8]}/{a[8:12]}-{a[12:]}"
    return f"{a[:2]}.{a[2]}.{a[3:6]}.{a[6:13]}-{a[13]}"


# ----------------------------------------------------------------------------
# Números no texto do OCR
# ----------------------------------------------------------------------------

# Letras que o OCR põe no lugar de algarismos nesses números ("00C1" é tratado como inválido).
_ALGARISMO = r"[0-9OoQDCIl|SB$]"
_TROCAS = str.maketrans("OoQDCIl|SB$", "00000111585")
_SEP = r"\s?[.,]\s?"
_CNPJ = re.compile(
    rf"(?<![0-9]){_ALGARISMO}{{2,3}}{_SEP}{_ALGARISMO}{{3}}{_SEP}{_ALGARISMO}{{3}}\s?/\s?{_ALGARISMO}{{4}}"
    rf"\s?[-–.:,]?\s?{_ALGARISMO}{{2}}(?![0-9])"
)
_CACEPE = re.compile(
    rf"(?<![0-9])1[0-9]{_SEP}{_ALGARISMO}{_SEP}{_ALGARISMO}{{3}}{_SEP}(?:{_ALGARISMO}\s?[.,]?\s?){{7}}"
    rf"[-–:.,]?\s?{_ALGARISMO}(?![0-9])"
)
# Rótulos lidos com erro ("ONPJ", "CNPY", "GACEPE"); "CGC" é o nome antigo do CNPJ.
_ROTULO = re.compile(r"\b[CO]\W?N\W?P\W?[JY]\b|\b[CG]\W?A\W?[CÇG]\W?E\W?P\W?E\b|\bC\W?G\W?C\b", re.IGNORECASE)


@dataclass(frozen=True)
class NumeroLido:
    tipo: str
    algarismos: str
    bruto: str  # como saiu do OCR


def numeros_no_texto(texto: str) -> list[NumeroLido]:
    """Os CNPJs e CACEPEs do texto, na ordem em que aparecem."""
    achados: list[tuple[int, NumeroLido]] = []
    for tipo, padrao in ((CNPJ, _CNPJ), (CACEPE, _CACEPE)):
        for m in padrao.finditer(texto):
            bruto = m.group()
            algarismos = re.sub(r"\D", "", bruto.translate(_TROCAS))
            if sum(c.isdigit() for c in bruto) < 10:  # letras demais: não é um número
                continue
            if tipo == CNPJ and len(algarismos) == 15 and algarismos[0] == "0":
                algarismos = algarismos[1:]
            achados.append((m.start(), NumeroLido(tipo, algarismos, " ".join(bruto.split()))))
    return [n for _, n in sorted(achados, key=lambda x: x[0])]


# Título do decreto (em maiúsculas, no começo da linha), não o decreto citado no texto.
_DECRETO = re.compile(r"^\W{0,3}DECRETO\s+N\S{0,2}\s*([0-9][0-9.+]{3,7})", re.MULTILINE)
_COMECA_COM_DECRETO = re.compile(r"^\W{0,3}D\W?[EÉ]\W?C\W?R\W?E\W?T\W?O\b")
SEM_NUMERO = "?"  # título mal lido ("DECRETO Nº 2l.88S")
# Sem exigir o espaço: o OCR junta palavras ("DO CAMPO DASPRINCESAS", Decreto 21.961/1999) e lê
# o C com cedilha ("PRINÇESAS", Decreto 26.268/2003).
_FECHO = re.compile(r"PAL[ÁA]CIO\s*DO\s*CAMPO\s*DAS\s*PRIN[CÇ]ESAS", re.IGNORECASE)
_CARIMBO = re.compile(r"autenticidade|PROTOCOLO|certificado\s+digital", re.IGNORECASE)
CNPJ_DA_CEPE = "10921252000107"  # vem no carimbo de todas as páginas


def titulo_de_decreto(linha: str) -> str | None:
    """O número do decreto se a linha é um título ("DECRETO Nº 21.882, DE 29 DE NOVEMBRO DE
    1999."), `SEM_NUMERO` se é um título com o número ilegível, None se não é título. O título
    vem todo em maiúsculas; a citação no começo de uma linha ("DECRETO nº 14.876/91, todos os
    documentos...", num aviso da SEFAZ de 25/11/1999 com uma lista de CACEPEs) não é título."""
    if not _COMECA_COM_DECRETO.match(linha):
        return None
    letras = [c for c in linha if c.isalpha()]
    if sum(c.isupper() for c in letras) < 0.85 * len(letras):
        return None
    numero = _DECRETO.match(linha)
    return numero.group(1).rstrip(".") if numero else SEM_NUMERO


def decretos_no_texto(texto: str) -> list[str]:
    """Os números dos títulos de decreto no texto do OCR ("21.878"), na ordem, sem repetir. O
    OCR pode trocar dígitos ("2+.880"): é só uma pista de onde procurar na imagem."""
    vistos: list[str] = []
    for numero in (n.rstrip(".") for n in _DECRETO.findall(texto)):
        if numero not in vistos:
            vistos.append(numero)
    return vistos


# ----------------------------------------------------------------------------
# Leitura de uma página
# ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Linha:
    """Uma linha do OCR, na ordem de leitura, com a caixa em pixels da imagem original."""

    ordem: int
    x0: int
    y0: int
    x1: int
    y1: int
    texto: str

    @property
    def altura(self) -> int:
        return self.y1 - self.y0


@dataclass(frozen=True)
class Palavra:
    """Uma palavra do OCR com a caixa em pixels da imagem original."""

    x0: int
    y0: int
    x1: int
    y1: int
    texto: str


@dataclass(frozen=True)
class LeituraDaPagina:
    """Fase 1 de uma página: o texto, as linhas, as palavras e a imagem original (o JPEG e o
    tamanho dele em pixels)."""

    pagina: int
    texto: str
    linhas: tuple[Linha, ...]
    altura: int
    largura: int = 0
    imagem: Path | None = None
    palavras: tuple[Palavra, ...] = ()


def texto_do_tsv(tsv: str) -> str:
    """O texto do TSV do Tesseract, como o do OCR do projeto (linhas na ordem dele, blocos
    separados por uma linha em branco)."""
    from dbf_cepe.leitura import ocr

    colunas = ("text", "conf", "left", "top", "width", "height", "block_num", "par_num", "line_num")
    dados: dict[str, list] = {coluna: [] for coluna in colunas}
    for registro in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if registro.get("level") == "5":
            for coluna in colunas:
                dados[coluna].append(registro[coluna] or "")
    return ocr.montar_texto(dados)[0]


def palavras_do_tsv(tsv: str, escala: float = 1.0) -> tuple[Palavra, ...]:
    """As palavras do TSV do Tesseract, na ordem dele, com a caixa dividida por `escala`."""
    palavras = []
    for registro in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        texto = (registro.get("text") or "").strip()
        if registro.get("level") != "5" or not texto:
            continue
        x, y = int(registro["left"]), int(registro["top"])
        largura, altura = int(registro["width"]), int(registro["height"])
        palavras.append(Palavra(round(x / escala), round(y / escala), round((x + largura) / escala),
                                round((y + altura) / escala), texto))
    return tuple(palavras)


def linhas_do_tsv(tsv: str, escala: float = 1.0) -> tuple[Linha, ...]:
    """As linhas do TSV do Tesseract (nível 5, palavra), na ordem dele, com a caixa dividida por
    `escala` (a ampliação usada no OCR)."""
    caixas: dict[tuple[str, str, str, str], list] = {}
    for registro in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        texto = (registro.get("text") or "").strip()
        if registro.get("level") != "5" or not texto:
            continue
        chave = (registro["page_num"], registro["block_num"], registro["par_num"], registro["line_num"])
        x, y = int(registro["left"]), int(registro["top"])
        x1, y1 = x + int(registro["width"]), y + int(registro["height"])
        caixa = caixas.setdefault(chave, [x, y, x1, y1, []])
        caixa[0], caixa[1] = min(caixa[0], x), min(caixa[1], y)
        caixa[2], caixa[3] = max(caixa[2], x1), max(caixa[3], y1)
        caixa[4].append(texto)
    return tuple(
        Linha(i, round(c[0] / escala), round(c[1] / escala), round(c[2] / escala), round(c[3] / escala), " ".join(c[4]))
        for i, c in enumerate(caixas.values())
    )


def linhas_para_reler(leitura: LeituraDaPagina) -> list[Linha]:
    """As linhas com um CNPJ/CACEPE ou com o rótulo deles; com o rótulo no fim da linha, também a
    seguinte (o número pode ter ido para ela)."""
    escolhidas: list[Linha] = []
    carimbo = set(linhas_do_carimbo(leitura))
    for i, linha in enumerate(leitura.linhas):
        if linha in carimbo:
            continue
        rotulo = _ROTULO.search(linha.texto)
        if numeros_no_texto(linha.texto) or rotulo:
            escolhidas.append(linha)
        if rotulo and len(linha.texto) - rotulo.end() < 25 and i + 1 < len(leitura.linhas):
            escolhidas.append(leitura.linhas[i + 1])
    return list({linha.ordem: linha for linha in escolhidas}.values())


def paginas_da_fase_2(leituras: list[LeituraDaPagina]) -> dict[int, list[Linha]]:
    """Índice da página -> linhas a reler: as páginas com um título de decreto (mesmo mal lido)
    e a seguinte a cada uma delas."""
    com_decreto = {i for i, leitura in enumerate(leituras)
                   if any(titulo_de_decreto(linha.texto) for linha in leitura.linhas)}
    escolhidas = sorted(com_decreto | {i + 1 for i in com_decreto if i + 1 < len(leituras)})
    alvo = {i: linhas_para_reler(leituras[i]) for i in escolhidas}
    return {i: linhas for i, linhas in alvo.items() if linhas}


# ----------------------------------------------------------------------------
# Tesseract
# ----------------------------------------------------------------------------


class LeitorDoAcervo:
    """As duas fases do OCR com o Tesseract. Seguro para várias threads: cada chamada é um processo."""

    def __init__(self, executavel: Path, idioma: str = "por") -> None:
        from dbf_cepe.leitura import ocr

        self._pytesseract = ocr._pytesseract(executavel)
        self.idioma = idioma

    def fase_1(self, caminho: Path, pagina: int, timeout: int = TIMEOUT_POR_CHAMADA) -> LeituraDaPagina:
        from PIL import Image

        with Image.open(caminho) as original:
            cinza = original.convert("L")
        ampliada = cinza.resize((cinza.width * AMPLIACAO, cinza.height * AMPLIACAO), Image.LANCZOS)
        with tempfile.TemporaryDirectory(prefix="acervo_ocr_", ignore_cleanup_errors=True) as pasta:
            entrada, base = Path(pasta) / "pagina.png", Path(pasta) / "saida"
            ampliada.save(entrada)
            try:
                # Como o image_to_data do pytesseract: só o TSV, sem arquivo de configuração.
                self._pytesseract.pytesseract.run_tesseract(
                    str(entrada), str(base), "tsv", self.idioma,
                    config=f"--dpi {DPI_DO_ACERVO * AMPLIACAO} -c tessedit_create_tsv=1",
                    timeout=timeout)
                tsv = base.with_suffix(".tsv").read_text(encoding="utf-8")
            except (OSError, RuntimeError, self._pytesseract.TesseractError) as erro:
                tipo = TempoEsgotado if _tempo_esgotado(erro) else ErroOcrDoAcervo
                raise tipo(f"página {pagina}: o Tesseract falhou ({erro})") from erro
        return LeituraDaPagina(pagina, texto_do_tsv(tsv), linhas_do_tsv(tsv, AMPLIACAO), cinza.height, cinza.width,
                               caminho, palavras_do_tsv(tsv, AMPLIACAO))

    def fase_2(self, caminho: Path, linhas: list[Linha]) -> dict[int, list[str]]:
        """Ordem da linha -> o texto de cada releitura dela (uma por variante)."""
        from PIL import Image, ImageFilter

        from dbf_cepe.leitura import ocr

        with Image.open(caminho) as original:
            cinza = original.convert("L")
        releituras: dict[int, list[str]] = {}
        for linha in linhas:
            margem = max(3, linha.altura // 4)
            recorte = cinza.crop((max(0, linha.x0 - 6), max(0, linha.y0 - margem),
                                  min(cinza.width, linha.x1 + 6), min(cinza.height, linha.y1 + margem)))
            textos = []
            for ampliacao, tratamento, psm in VARIANTES:
                imagem = recorte.resize((recorte.width * ampliacao, recorte.height * ampliacao), Image.LANCZOS)
                if tratamento == "nitidez":
                    imagem = imagem.filter(ImageFilter.UnsharpMask(2, 150, 3))
                elif tratamento != "nenhum":
                    imagem = ocr.tratar_imagem(imagem, tratamento)
                try:
                    textos.append(self._pytesseract.image_to_string(
                        imagem, lang=self.idioma, config=f"--psm {psm} --dpi {DPI_DO_ACERVO * ampliacao}",
                        timeout=TIMEOUT_POR_CHAMADA))
                except (OSError, RuntimeError, self._pytesseract.TesseractError) as erro:
                    if _tempo_esgotado(erro):  # uma releitura a menos: o número pode ir para revisar
                        textos.append("")
                        continue
                    raise ErroOcrDoAcervo(f"releitura da linha {linha.ordem}: o Tesseract falhou ({erro})") from erro
            releituras[linha.ordem] = textos
        return releituras


@contextmanager
def abrir_leitor(cfg_ocr) -> Iterator[LeitorDoAcervo]:
    """O leitor com o Tesseract e a pasta de idiomas do .env, durante o bloco. OCR_ATIVO não vale
    aqui: ele liga o OCR da comparação com a base (o lote roda com OCR_ATIVO=nao desde 24/11/2026,
    ver docs/plano_ocr.md), e o acervo só tem imagens. O Tesseract é sempre procurado."""
    from dataclasses import replace

    from dbf_cepe.config import OCR_SIM
    from dbf_cepe.leitura import ocr

    try:
        executavel = ocr.localizar_tesseract(replace(cfg_ocr, ativo=OCR_SIM))
    except ocr.ErroOcr as erro:
        raise ErroOcrDoAcervo(f"{erro} Confira com python main.py --verificar-ocr (com OCR_ATIVO=nao no .env, ele "
                              "não procura o Tesseract: rode-o com OCR_ATIVO=auto).") from erro
    if executavel is None:  # não acontece com OCR_ATIVO=sim; por garantia
        raise ErroOcrDoAcervo("Tesseract não encontrado: informe TESSERACT_CMD no .env (ver docs/uso.md)")
    # Uma thread por chamada: com várias, o Tesseract fica muito mais lento com páginas em paralelo.
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    with ocr._tessdata(cfg_ocr):
        yield LeitorDoAcervo(executavel, cfg_ocr.idioma)


# ----------------------------------------------------------------------------
# Conferência de um dia
# ----------------------------------------------------------------------------


@dataclass(frozen=True)
class ItemDeConferencia:
    """Uma linha do conferencia.csv: um número conferido ou um pé de decreto sob o carimbo."""

    data: str
    pagina: int
    decreto: str
    tipo: str
    lido: str
    escolhido: str
    situacao: str
    motivo: str
    leituras: str = ""
    # A caixa da linha na imagem original (x0, y0, x1, y1, em pixels), para o recorte da
    # conferência pelo terminal. None nos dias lidos antes de 21/12/2026 e na página sem OCR.
    caixa: tuple[int, int, int, int] | None = None
    conferido: str = ""  # o que a conferência humana decidiu (só no CSV, de conferencia_manual.json)
    nota: str = ""

    @property
    def a_revisar(self) -> bool:
        return self.situacao == REVISAR


def _distancia(a: str, b: str) -> int:
    """Quantos algarismos mudam de uma leitura para a outra (troca, sobra ou falta)."""
    anterior = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        atual = [i]
        for j, cb in enumerate(b, 1):
            atual.append(min(anterior[j] + 1, atual[j - 1] + 1, anterior[j - 1] + (ca != cb)))
        anterior = atual
    return anterior[-1]


@dataclass
class _Grupo:
    """As leituras de um mesmo número numa linha: a da fase 1 (se houver) e as releituras."""

    tipo: str
    ordem: int
    fase_1: NumeroLido | None
    votos: Counter = field(default_factory=Counter)

    def representante(self) -> str:
        if self.fase_1 is not None:
            return self.fase_1.algarismos
        return self.votos.most_common(1)[0][0]


def _numeros(texto: str) -> list[NumeroLido]:
    """Os números do texto, menos o CNPJ da CEPE (do carimbo, quando ele vem colado no texto)."""
    return [n for n in numeros_no_texto(texto)
            if not (n.tipo == CNPJ and _distancia(n.algarismos, CNPJ_DA_CEPE) <= EDICAO_MAXIMA_NO_MESMO_NUMERO)]


def _agrupar(leitura: LeituraDaPagina, releituras: dict[int, list[str]]) -> list[_Grupo]:
    grupos: list[_Grupo] = []
    carimbo = set(linhas_do_carimbo(leitura))
    for linha in leitura.linhas:
        if linha in carimbo:
            continue
        da_linha = [_Grupo(n.tipo, linha.ordem, n, Counter([n.algarismos])) for n in _numeros(linha.texto)]
        for texto in releituras.get(linha.ordem, []):
            usados: set[int] = set()
            for numero in _numeros(texto):
                candidatos = [
                    (_distancia(numero.algarismos, g.representante()), k) for k, g in enumerate(da_linha)
                    if g.tipo == numero.tipo and k not in usados
                ]
                perto = min(candidatos, default=None)
                if perto is not None and perto[0] <= EDICAO_MAXIMA_NO_MESMO_NUMERO:
                    da_linha[perto[1]].votos[numero.algarismos] += 1
                    usados.add(perto[1])
                else:  # a fase 1 não achou este número na linha
                    da_linha.append(_Grupo(numero.tipo, linha.ordem, None, Counter([numero.algarismos])))
                    usados.add(len(da_linha) - 1)
        grupos.extend(da_linha)
    return grupos


def _decidir(grupo: _Grupo) -> tuple[str, str, str]:
    """(escolhido, situação, motivo) de um número."""
    valido = VALIDADORES[grupo.tipo]
    validos = {a: n for a, n in grupo.votos.items() if valido(a)}
    lido = grupo.fase_1.algarismos if grupo.fase_1 else None
    total = sum(grupo.votos.values())
    if not validos:
        mais_lido = grupo.votos.most_common(1)[0][0]
        return formatar(grupo.tipo, lido or mais_lido), REVISAR, \
            f"nenhuma das {total} leituras passa no dígito verificador; confira na imagem"
    if len(validos) > 1:
        lista = ", ".join(f"{formatar(grupo.tipo, a)} ({n}x)" for a, n in sorted(validos.items(), key=lambda x: -x[1]))
        return formatar(grupo.tipo, max(validos, key=validos.__getitem__)), REVISAR, \
            f"leituras diferentes passam no dígito verificador: {lista}"
    escolhido, votos = next(iter(validos.items()))
    if grupo.tipo == CACEPE and votos < 2:
        return formatar(grupo.tipo, escolhido), REVISAR, \
            "só uma leitura passa no dígito verificador (o do CACEPE erra 1 vez em 11); confira na imagem"
    if escolhido == lido:
        return formatar(grupo.tipo, escolhido), CONFERE, ""
    if lido is None:
        return formatar(grupo.tipo, escolhido), CORRIGIDO, "o OCR da página não achou o número; achado na releitura"
    return formatar(grupo.tipo, escolhido), CORRIGIDO, \
        f"o OCR da página leu {formatar(grupo.tipo, lido)}, que não passa no dígito verificador"


@dataclass(frozen=True)
class _Posicao:
    pagina: int  # índice no dia
    ordem: int


class _Decretos:
    """Os títulos e fechos do dia, para dizer de que decreto é uma linha."""

    def __init__(self, leituras: list[LeituraDaPagina]) -> None:
        self._marcas: list[tuple[_Posicao, str | None]] = []  # None: fecho
        for i, leitura in enumerate(leituras):
            for linha in leitura.linhas:
                titulo = titulo_de_decreto(linha.texto)
                if titulo:
                    self._marcas.append((_Posicao(i, linha.ordem), titulo))
                elif _FECHO.search(linha.texto):
                    self._marcas.append((_Posicao(i, linha.ordem), None))

    def de(self, pagina: int, ordem: int) -> str:
        """O decreto da linha ("?" se o título saiu ilegível), ou "" (fora de decreto, ou o título
        está mais de uma página antes)."""
        anteriores = [(p, n) for p, n in self._marcas if (p.pagina, p.ordem) <= (pagina, ordem)]
        if not anteriores:
            return ""
        posicao, numero = anteriores[-1]
        return numero if numero is not None and pagina - posicao.pagina <= 1 else ""


def _altura_comum(leitura: LeituraDaPagina) -> int:
    alturas = sorted(linha.altura for linha in leitura.linhas if linha.altura > 0)
    return alturas[len(alturas) // 2] if alturas else 0


def linhas_do_carimbo(leitura: LeituraDaPagina) -> list[Linha]:
    """As linhas do carimbo da CEPE, no último quinto da página: a que tem as palavras dele
    ("autenticidade", "PROTOCOLO") e as vizinhas na mesma letra grande (a primeira, com o CNPJ
    da CEPE, sai embaralhada no OCR). Sem essas palavras, as linhas em letra bem maior que a do
    texto."""
    pe = [linha for linha in leitura.linhas if linha.y0 > leitura.altura * 0.8]
    ancoras = [linha for linha in pe if _CARIMBO.search(linha.texto)]
    if ancoras:
        letra = max(linha.altura for linha in ancoras)
        inicio = min(linha.y0 for linha in ancoras) - 2.5 * letra
        return [linha for linha in pe if linha in ancoras or (linha.altura >= 0.7 * letra and linha.y0 >= inicio)]
    comum = _altura_comum(leitura)
    return [linha for linha in pe if linha.altura >= 1.6 * comum]


def _sob_o_carimbo(leitura: LeituraDaPagina) -> list[Linha]:
    """As linhas do texto que chegam ao carimbo (vazio sem carimbo)."""
    carimbo = linhas_do_carimbo(leitura)
    if not carimbo:
        return []
    comum, topo = _altura_comum(leitura), min(linha.y0 for linha in carimbo)
    return [linha for linha in leitura.linhas
            if linha not in carimbo and linha.y0 < topo + comum and linha.y1 > topo - 1.5 * comum]


def pagina_sem_ocr(caminho: Path, pagina: int) -> LeituraDaPagina:
    """A página cujo OCR falhou: só a imagem (entra no PDF do dia, sem texto)."""
    from PIL import Image

    with Image.open(caminho) as imagem:
        largura, altura = imagem.size
    return LeituraDaPagina(pagina, "", (), altura, largura, caminho)


def item_da_pagina_sem_ocr(data: str, pagina: int, erro: BaseException) -> ItemDeConferencia:
    return ItemDeConferencia(
        data, pagina, "", PAGINA, "", "", REVISAR,
        f"o OCR da página falhou duas vezes ({erro}); ela está no PDF do dia sem texto: confira na imagem")


def conferir_dia(data: str, leituras: list[LeituraDaPagina],
                 releituras: dict[int, dict[int, list[str]]]) -> list[ItemDeConferencia]:
    """Os itens do dia: cada número de decreto das páginas da fase 2 (`releituras`: índice da
    página -> releituras das linhas) e cada decreto com o pé sob o carimbo."""
    decretos = _Decretos(leituras)
    itens: list[ItemDeConferencia] = []
    for i in sorted(releituras):
        leitura = leituras[i]
        caixas = {linha.ordem: (linha.x0, linha.y0, linha.x1, linha.y1) for linha in leitura.linhas}
        for grupo in _agrupar(leitura, releituras[i]):
            decreto = decretos.de(i, grupo.ordem)
            if not decreto:  # número de outro ato (TATE, portaria): fora da base da DBF
                continue
            escolhido, situacao, motivo = _decidir(grupo)
            leituras_do_numero = "; ".join(
                f"{formatar(grupo.tipo, a)} ({n}x)" for a, n in grupo.votos.most_common())
            itens.append(ItemDeConferencia(
                data, leitura.pagina, decreto, grupo.tipo,
                grupo.fase_1.bruto if grupo.fase_1 else "", escolhido, situacao, motivo, leituras_do_numero,
                caixas.get(grupo.ordem)))
        vistos: set[str] = set()
        for linha in _sob_o_carimbo(leitura):
            decreto = decretos.de(i, linha.ordem)
            if decreto and decreto not in vistos:
                vistos.add(decreto)
                itens.append(ItemDeConferencia(
                    data, leitura.pagina, decreto, CARIMBO, linha.texto, "", REVISAR,
                    "o carimbo de autenticação da CEPE cobre o pé da página: as últimas linhas do decreto "
                    "podem estar ilegíveis (também na imagem)", caixa=caixas.get(linha.ordem)))
    return itens


# ----------------------------------------------------------------------------
# Arquivos do dia e do mês
# ----------------------------------------------------------------------------


def montar_pdf(leituras: list[LeituraDaPagina], destino_pdf: Path, destino_txt: Path) -> str:
    """O PDF pesquisável do dia (cada página: o JPEG original, sem recomprimir, e as palavras da
    fase 1 em texto invisível por cima, cada uma do tamanho da caixa dela) e o .txt; devolve o
    texto."""
    import pymupdf

    escala = 72 / DPI_DO_ACERVO  # pixel -> ponto
    parcial = destino_pdf.with_name(destino_pdf.name + ".part")
    with TRAVA_DO_PYMUPDF, pymupdf.open() as documento:
        fonte = pymupdf.Font("helv")
        for leitura in leituras:
            pagina = documento.new_page(width=leitura.largura * escala, height=leitura.altura * escala)
            if leitura.imagem is not None:
                pagina.insert_image(pagina.rect, filename=str(leitura.imagem))
            escrita = pymupdf.TextWriter(pagina.rect)
            for palavra in leitura.palavras:
                largura_unitaria = fonte.text_length(palavra.texto, fontsize=1)
                if largura_unitaria <= 0:
                    continue
                # Tamanho que ocupa a largura da caixa: a busca marca a palavra no lugar certo.
                tamanho = (palavra.x1 - palavra.x0) * escala / largura_unitaria
                escrita.append((palavra.x0 * escala, palavra.y1 * escala), palavra.texto, font=fonte, fontsize=tamanho)
            escrita.write_text(pagina, render_mode=3)  # 3: invisível
        documento.save(parcial, garbage=3, deflate=True)
    parcial.replace(destino_pdf)
    texto = "\n\f".join(leitura.texto for leitura in leituras)
    destino_txt.write_text(texto, encoding="utf-8")
    return texto


def gravar_conferencia_do_dia(itens: list[ItemDeConferencia], destino: Path) -> None:
    dados = {"versao": VERSAO_DA_CONFERENCIA, "itens": [asdict(item) for item in itens]}
    parcial = destino.with_name(destino.name + ".part")
    parcial.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    parcial.replace(destino)


def ler_conferencia_do_dia(origem: Path) -> list[ItemDeConferencia] | None:
    """Os itens gravados, ou None se o arquivo falta, está quebrado ou é de outra versão."""
    try:
        dados = json.loads(origem.read_text(encoding="utf-8"))
        if dados.get("versao") != VERSAO_DA_CONFERENCIA:
            return None
        itens = []
        for item in dados["itens"]:
            caixa = item.pop("caixa", None)
            itens.append(ItemDeConferencia(**item, caixa=tuple(int(v) for v in caixa) if caixa else None))
        return itens
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


# ----------------------------------------------------------------------------
# Escopo da DBF pelo texto do dia
# ----------------------------------------------------------------------------

DBF, FORA, INCERTO = "dbf", "fora", "incerto"
_DECRETA = re.compile(r"\bD\s?E\s?C\s?R\s?E\s?T\s?A\b")
# A lei e o decreto do PRODEPE (o único programa da DBF na época do acervo, até 2003), para a
# busca tolerante: o OCR troca algarismos ("11.675" -> "11.575", "11.G75").
NUMEROS_DOS_PROGRAMAS = ("11675", "21959")
# As trocas do CNPJ e mais G -> 6 e Z -> 2, que só valem aqui (no CNPJ, o padrão já é estrito).
_ALGARISMO_DE_LEI = r"[0-9OoQDCIl|SB$GZ]"
_TROCAS_DE_LEI = str.maketrans("OoQDCIl|SB$GZ", "0000011158562")
_NUMERO_DE_LEI = re.compile(rf"(?<![0-9]){_ALGARISMO_DE_LEI}{{2}}\s?[.,]?\s?{_ALGARISMO_DE_LEI}{{3}}(?![0-9])")
_PALAVRA = re.compile(r"\b[A-Za-zÉÊ0-9]{6,8}\b")


def cita_programa_da_dbf(texto: str) -> bool:
    """O texto cita um programa da DBF: os padrões do pipeline (regras/programas.py) ou, com os
    erros do OCR, o número da lei ou do decreto do PRODEPE ou a sigla com uma letra trocada."""
    from dbf_cepe.regras.programas import PROGRAMAS_DBF

    if any(programa.padrao.search(texto) for programa in PROGRAMAS_DBF):
        return True
    for achado in _NUMERO_DE_LEI.finditer(texto):
        bruto = achado.group()
        algarismos = re.sub(r"\D", "", bruto.translate(_TROCAS_DE_LEI))
        if sum(c.isdigit() for c in bruto) >= 3 and len(algarismos) == 5 and \
                any(_distancia(algarismos, n) <= 1 for n in NUMEROS_DOS_PROGRAMAS):
            return True
    return any(_distancia(p.upper().replace("0", "O").replace("3", "E").replace("É", "E"), "PRODEPE") <= 1
               for p in _PALAVRA.findall(texto))


def escopo_dos_decretos(texto: str) -> dict[str, str]:
    """Número do decreto -> DBF, FORA ou INCERTO, pelo texto do dia (o .txt, na ordem de leitura
    do OCR). O trecho de cada decreto vai do título até o próximo título ou o fecho; o cabeçalho,
    do título ao "DECRETA". DBF: o cabeçalho cita um programa (sem "DECRETA", o trecho todo);
    INCERTO: sem "DECRETA", ou o programa só no corpo; FORA: nenhum dos dois. O mesmo número
    duas vezes no dia (republicação) fica com o mais largo (DBF, depois INCERTO)."""
    linhas = texto.replace("\f", "\n").splitlines()
    titulos = [(k, numero) for k, linha in enumerate(linhas)
               if (numero := titulo_de_decreto(linha)) and numero != SEM_NUMERO]
    ordem = (FORA, INCERTO, DBF)
    resultado: dict[str, str] = {}
    for n, (inicio, numero) in enumerate(titulos):
        trecho = linhas[inicio:titulos[n + 1][0] if n + 1 < len(titulos) else len(linhas)]
        fecho = next((j for j, linha in enumerate(trecho) if j and _FECHO.search(linha)), None)
        if fecho is not None:
            trecho = trecho[:fecho + 1]
        decreta = next((j for j, linha in enumerate(trecho) if _DECRETA.search(linha)), None)
        cabecalho = trecho if decreta is None else trecho[:decreta + 1]
        if cita_programa_da_dbf("\n".join(cabecalho)):
            escopo = DBF
        elif decreta is None or cita_programa_da_dbf("\n".join(trecho)):
            escopo = INCERTO
        else:
            escopo = FORA
        anterior = resultado.get(numero, FORA)
        resultado[numero] = max(anterior, escopo, key=ordem.index)
    return resultado


def aplicar_escopo(itens: list[ItemDeConferencia], escopo: dict[str, str]) -> list[ItemDeConferencia]:
    """O item "revisar" de um decreto FORA da DBF passa a "fora da DBF" (sai da conferência)."""
    return [replace(item, situacao=FORA_DA_DBF, nota=NOTA_FORA_DA_DBF)
            if item.situacao == REVISAR and escopo.get(item.decreto) == FORA else item for item in itens]


def escopo_do_dia(conferencia: Path) -> dict[str, str]:
    """O escopo dos decretos pelo .txt ao lado da conferência do dia ({} sem ele)."""
    txt = conferencia.with_name(conferencia.name.removesuffix(".conferencia.json") + ".txt")
    try:
        return escopo_dos_decretos(txt.read_text(encoding="utf-8"))
    except OSError:
        return {}


# ----------------------------------------------------------------------------
# Conferência humana (conferencia_manual.json)
# ----------------------------------------------------------------------------


class ErroDecisoes(OSError):
    """O conferencia_manual.json está ilegível (editado à mão, por exemplo)."""


def chaves(itens: list[ItemDeConferencia]) -> list[str]:
    """A chave de cada item de um dia, para ligá-lo à decisão humana. Leva as leituras do OCR: se
    o dia for lido de novo e sair outra coisa, a decisão antiga não vale para o item novo. O
    último campo separa itens iguais no mesmo dia (o mesmo número duas vezes na página)."""
    vistos: Counter = Counter()
    resultado = []
    for item in itens:
        identidade = (item.data, item.pagina, item.decreto, item.tipo, item.lido, item.leituras)
        resultado.append(json.dumps([*identidade, vistos[identidade]], ensure_ascii=False))
        vistos[identidade] += 1
    return resultado


def ler_decisoes(pasta: Path) -> dict[str, dict[str, str]]:
    """As decisões da pasta do mês (chave -> conferido, nota, quando); {} sem o arquivo.
    Arquivo ilegível: ErroDecisoes (nunca é tratado como vazio, para não ser sobrescrito)."""
    arquivo = pasta / NOME_DAS_DECISOES
    if not arquivo.exists():
        return {}
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        if dados.get("versao") != VERSAO_DAS_DECISOES:
            raise ValueError(f"versão {dados.get('versao')!r}")
        decisoes = dados["decisoes"]
        if not all(isinstance(d, dict) and isinstance(d.get("conferido"), str) for d in decisoes.values()):
            raise ValueError("decisão sem o campo conferido")
        return decisoes
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as erro:
        raise ErroDecisoes(f"{arquivo} ilegível ({erro}): corrija-o (ou recupere uma cópia) antes de conferir; "
                           "ele não é sobrescrito enquanto estiver assim") from erro


def gravar_decisoes(pasta: Path, decisoes: dict[str, dict[str, str]]) -> None:
    arquivo = pasta / NOME_DAS_DECISOES
    parcial = arquivo.with_name(arquivo.name + ".part")
    parcial.write_text(json.dumps({"versao": VERSAO_DAS_DECISOES, "decisoes": decisoes}, ensure_ascii=False,
                                  indent=1), encoding="utf-8")
    parcial.replace(arquivo)


def aplicar_decisoes(itens: list[ItemDeConferencia], decisoes: dict[str, dict[str, str]]) -> list[ItemDeConferencia]:
    """Os itens de um dia com as decisões humanas: o decidido passa a "revisado"."""
    resultado = []
    for chave, item in zip(chaves(itens), itens, strict=True):
        decisao = decisoes.get(chave)
        if decisao is not None:
            item = replace(item, situacao=REVISADO, conferido=decisao["conferido"], nota=decisao.get("nota", ""))
        resultado.append(item)
    return resultado


# ----------------------------------------------------------------------------
# O CSV do mês
# ----------------------------------------------------------------------------


def _linhas_do_csv(itens: list[ItemDeConferencia]) -> list[list[str]]:
    return [[str(getattr(item, coluna)) for coluna in COLUNAS_DO_CSV] for item in itens]


def _editado_a_mao(destino: Path, cruas: list[list[str]]) -> bool:
    """O CSV que existe tem algo que o OCR dos dias não tem (`cruas`: as linhas sem as decisões):
    uma linha mudada ou apagada, ou uma coluna a mais (o que se digitou no Excel). Não contam as
    linhas novas (dias novos), as colunas que o CSV ganhou depois e o que veio das decisões (a
    linha "revisado" é comparada como era antes delas: "revisar", sem conferido e nota)."""
    try:
        with destino.open(encoding="utf-8-sig", newline="") as arquivo:
            antigas = list(csv.reader(arquivo, delimiter=";"))
    except FileNotFoundError:
        return False
    except (OSError, UnicodeDecodeError, csv.Error):  # salvo em outra codificação, por exemplo
        return True
    if not antigas:
        return False
    cabecalho, *antigas = antigas
    if not set(cabecalho) <= set(COLUNAS_DO_CSV):
        return True
    posicoes = [COLUNAS_DO_CSV.index(coluna) for coluna in cabecalho]
    projetadas = Counter(tuple(linha[p] for p in posicoes) for linha in cruas)
    for linha in antigas:
        valores = dict(zip(cabecalho, linha, strict=False))
        if valores.get("situacao") in (REVISADO, FORA_DA_DBF):  # vieram das decisões e do escopo
            valores.update(situacao=REVISAR, conferido="", nota="")
        chave = tuple(valores.get(coluna, "") for coluna in cabecalho)
        if len(linha) != len(cabecalho):
            return True
        if projetadas[chave] <= 0:
            return True
        projetadas[chave] -= 1
    return False


@dataclass(frozen=True)
class CsvDoMes:
    a_revisar: int
    revisados: int
    copia: Path | None = None  # o CSV editado à mão, guardado antes de ser refeito
    fora_da_dbf: int = 0


def gravar_csv_do_mes(pasta: Path, destino: Path, decisoes: dict[str, dict[str, str]] | None = None) -> CsvDoMes:
    """Junta os .conferencia.json da pasta (um por dia), com as decisões de conferencia_manual.json
    (`decisoes`; padrão: lidas da pasta, ErroDecisoes se ilegível), em `destino` (CSV com ";" e BOM,
    para o Excel). Se o CSV que existe foi mexido à mão, ele é guardado ao lado antes."""
    if decisoes is None:
        decisoes = ler_decisoes(pasta)
    arquivos = sorted(pasta.glob("*.conferencia.json"))
    dias = [ler_conferencia_do_dia(arquivo) or [] for arquivo in arquivos]
    itens = [item for arquivo, dia in zip(arquivos, dias, strict=True)
             for item in aplicar_decisoes(aplicar_escopo(dia, escopo_do_dia(arquivo)), decisoes)]
    linhas = _linhas_do_csv(itens)
    copia = None
    if _editado_a_mao(destino, _linhas_do_csv([item for dia in dias for item in dia])):
        copia = destino.with_name(f"{destino.stem}_editado_{datetime.now():%Y%m%d-%H%M%S}{destino.suffix}")
        destino.replace(copia)
    parcial = destino.with_name(destino.name + ".part")
    with parcial.open("w", encoding="utf-8-sig", newline="") as arquivo:
        escritor = csv.writer(arquivo, delimiter=";")
        escritor.writerow(COLUNAS_DO_CSV)
        escritor.writerows(linhas)
    parcial.replace(destino)
    return CsvDoMes(sum(item.a_revisar for item in itens), sum(item.situacao == REVISADO for item in itens), copia,
                    sum(item.situacao == FORA_DA_DBF for item in itens))
