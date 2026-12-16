"""Comparação do texto de um decreto do caderno com o OCR do PDF da base (imagem ou texto
ilegível): que diferenças o OCR NÃO explica?

Em que etapa entra: fase 2 do plano do OCR (calibração, `ferramentas/medir_ocr.py`) e, depois,
etapa 3 (duplicidade) quando o PDF da base não tem texto (fase 5, docs/plano_ocr.md).

Por que não basta a similaridade (`comparacao.comparar_textos`): na calibração de 19/11/2026
(117 decretos de 2010 e 2020 com a base em imagem), o mesmo decreto deu de 61% a 99% de
similaridade por causa do ruído do OCR ("estímulo" -> "estimulo", "PRODEPE" -> "PRODEFE",
"IV" -> "[ V", "65ª" -> "65º"), e decretos DIFERENTES do mesmo modelo de texto chegaram a 93,7%
(95,4% de cobertura). Contar quanto difere não separa os dois casos; o que separa é o QUE
difere: no mesmo decreto, letras trocadas e números lidos com pouca confiança; em decretos
diferentes, número, data, empresa e CNPJ lidos com confiança.

Recebe o texto do decreto (do caderno) e as palavras do OCR da base com a confiança de cada uma;
devolve as diferenças não explicadas (e quantas foram explicadas). Regras, palavra a palavra,
depois de alinhar os dois textos:

  - normalização dos dois lados: sem acentos, minúsculas, "ª"/"°" como "º", "[", "]", "|" e
    "!" como "i" (o "I" lido como sinal: "IV" -> "[ V"), sem a outra pontuação;
    números seguidos ("11 . 675", "48 , 565") viram um número só ("11675");
  - texto que só está na base: ignorado (o recorte da página de 2010 traz o cabeçalho da
    página e o fim do decreto vizinho);
  - texto do caderno que falta na base: NÃO explicado, salvo letras soltas (o OCR perde "e",
    "a" isolados);
  - trecho trocado com número do lado do caderno: explicado só se o OCR leu esse trecho com
    confiança abaixo de `confianca_critica` e os dois são parecidos (`PARECIDO_COM_POUCA_CONFIANCA`);
    número lido com confiança alta e diferente é diferença de verdade;
  - trecho trocado só com letras (do lado do caderno): explicado se difere em uma letra só
    ("NBM" -> "NEM", "a" -> "2", "do" -> "de"), ou se, trocando as confusões típicas do OCR
    (`CONFUSOES`), os dois são muito parecidos (`PARECIDO`), ou parecidos e lidos com pouca
    confiança. Um número do lado do caderno nunca entra nesta regra: a republicação costuma
    mudar justamente um número.

Na dúvida, a diferença fica como não explicada: o decreto vai para "conferir duplicata"
(decisão humana), nunca para descarte. Só lê.

Releitura dos números (OCR_RELEITURA, decisão de 11/12/2026): com `releitor`, o número lido com
confiança e diferente do caderno é relido no recorte pelo RapidOCR (`leitura/releitura.py`; só
ele desde 16/12/2026, quando a medição de 2020 mostrou que as variantes do Tesseract repetiam o
erro da base). Se a releitura dá o número do caderno, a diferença é explicada; senão, continua
número lido com confiança (`NUMERO_COM_CONFIANCA`, ou `NUMERO_RELEITURA_DIVERGENTE` quando a
releitura dá um terceiro número, que vale o mesmo). A releitura só age quando dá o número do
caderno: a que discorda não rebaixa o número, para um decreto diferente não passar como "não
comparado" no período ruim.

Período de digitalização ruim (2018 a 2020, medição de 26/11/2026): o OCR troca algarismos e
quase nenhum decreto fica sem diferença. Ali vale `decidir_em_periodo_ruim`: sem diferença,
duplicata; com número diferente lido com confiança, conferir; só ruído, "não comparado" (como
a base em imagem sem OCR).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from dbf_cepe.pipeline.comparacao import palavras

# Semelhança de caracteres (0 a 1) a partir da qual uma troca só de letras é ruído do OCR.
PARECIDO = 0.75
# Semelhança mínima quando o OCR leu o trecho com pouca confiança (letras ou números).
PARECIDO_COM_POUCA_CONFIANCA = 0.5
# Confusões típicas do OCR entre letras e algarismos (aplicadas só na comparação de letras).
# "h" vale "ii": o "III" dos incisos lido como "HI".
CONFUSOES = str.maketrans({"l": "i", "1": "i", "0": "o", "6": "o", "5": "s", "8": "b", "h": "ii"})
# Ordinais num só; "[", "]", "|" e "!" são o "I" que o OCR lê como sinal ("IV" -> "[ V", "| V").
NUMERO_COM_CONFIANCA = "número diferente (lido com confiança)"
NUMERO_POUCO_CONFIAVEL = "número diferente"
NUMERO_RELEITURA_DIVERGENTE = "número diferente (lido com confiança; as releituras não concordam)"
# Motivos que contam como número lido com confiança (período ruim: vai para conferir).
NUMEROS_COM_CONFIANCA = (NUMERO_COM_CONFIANCA, NUMERO_RELEITURA_DIVERGENTE)
# Decisões no período de digitalização ruim (`decidir_em_periodo_ruim`).
DUPLICATA, CONFERIR, NAO_COMPARADO = "duplicata", "conferir", "não comparado"
_ORDINAIS = str.maketrans({"ª": "º", "°": "º", "[": "i", "]": "i", "|": "i", "!": "i"})


@dataclass(frozen=True)
class Diferenca:
    caderno: str  # trecho do caderno (vazio: só na base)
    base: str  # trecho do OCR da base (vazio: falta na base)
    motivo: str
    releituras: tuple[str, ...] = ()  # o que cada releitura leu (só se houve releitura)

    def __str__(self) -> str:
        texto = f"[caderno: {self.caderno or '(nada)'} | base: {self.base or '(nada)'}] {self.motivo}"
        if self.releituras:
            texto += f" (releituras: {' / '.join(r or '(nada)' for r in self.releituras)})"
        return texto


@dataclass(frozen=True)
class ResultadoOcr:
    nao_explicadas: tuple[Diferenca, ...]
    explicadas: int
    # Releitura dos números (só com `releitor`): quantos foram relidos e o que deu.
    relidos_conferem: int = 0  # as releituras deram o número do caderno (explicada)
    relidos_confirmam_a_base: int = 0  # deram o número que o OCR leu
    relidos_divergentes: int = 0  # deram outro número, nada ou discordam entre si
    # Cada número relido: (caderno, leitura do OCR, releituras), para medir cada releitura.
    relidos: tuple[tuple[str, str, tuple[str, ...]], ...] = ()

    @property
    def sem_diferenca_de_verdade(self) -> bool:
        return not self.nao_explicadas


@dataclass(frozen=True)
class _Token:
    normal: str
    original: str
    confianca: float  # 100 para o lado do caderno
    origens: tuple = ()  # de onde veio no PDF da base (releitura.Origem); vazio no caderno


# Quem relê um trecho da base: recebe as origens, devolve as leituras (ou None).
Releitor = Callable[[Sequence], "tuple[str, ...] | None"]


def normalizar(elemento: str) -> str:
    """Sem acentos, minúsculo, ordinal único, só letras e algarismos ('' = pontuação)."""
    # Os ordinais antes do NFKD, que transformaria "ª" em "a" e "º" em "o" (e "°" não).
    unificado = elemento.translate(_ORDINAIS)
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", unificado) if not unicodedata.combining(c))
    return "".join(c for c in sem_acento.casefold() if c.isalnum())


def _juntar_numeros(tokens: list[_Token]) -> list[_Token]:
    juntos: list[_Token] = []
    for token in tokens:
        if juntos and token.normal.isdigit() and juntos[-1].normal.isdigit():
            anterior = juntos[-1]
            origens = anterior.origens + tuple(o for o in token.origens if o not in anterior.origens)
            juntos[-1] = _Token(anterior.normal + token.normal, f"{anterior.original}.{token.original}",
                                min(anterior.confianca, token.confianca), origens)
        else:
            juntos.append(token)
    return juntos


def tokens_do_caderno(texto: str) -> list[_Token]:
    return _juntar_numeros([_Token(n, e, 100.0) for e in palavras(texto) if (n := normalizar(e))])


def tokens_do_ocr(palavras_ocr: Sequence[tuple]) -> list[_Token]:
    """`palavras_ocr`: (texto, confiança) ou (texto, confiança, origem) na ordem do OCR."""
    tokens: list[_Token] = []
    for palavra in palavras_ocr:
        texto, confianca = palavra[0], palavra[1]
        origens = (palavra[2],) if len(palavra) > 2 and palavra[2] is not None else ()
        tokens += [_Token(n, e, confianca, origens) for e in palavras(texto) if (n := normalizar(e))]
    return _juntar_numeros(tokens)


def _distancia(a: str, b: str) -> int:
    """Distância de edição (inserções, remoções e trocas de um caractere)."""
    anterior = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        atual = [i]
        for j, cb in enumerate(b, start=1):
            atual.append(min(anterior[j] + 1, atual[j - 1] + 1, anterior[j - 1] + (ca != cb)))
        anterior = atual
    return anterior[-1]


def _parecido(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _algarismos(texto: str) -> str:
    return "".join(c for c in texto if c.isdigit())


# Resultado da releitura de um número.
CONFERE, CONFIRMA_A_BASE, DIVERGENTE = "confere", "confirma a base", "divergente"


def julgar_releituras(leituras: Sequence[str], caderno: str, lido: str) -> str:
    """Comparando só os algarismos: CONFERE se as releituras (desde 16/12/2026, uma só: a do
    RapidOCR) dão o número do caderno; CONFIRMA_A_BASE se dão o que o OCR leu; senão DIVERGENTE
    (inclusive releitura vazia). Com mais de uma releitura, vale a unanimidade."""
    numeros = {_algarismos(leitura) for leitura in leituras}
    if numeros == {_algarismos(caderno)}:
        return CONFERE
    if numeros == {_algarismos(lido)}:
        return CONFIRMA_A_BASE
    return DIVERGENTE


def _explicar_troca(
    caderno: list[_Token], base: list[_Token], confianca_critica: float, releitor: Releitor | None = None
) -> tuple[str | None, str | None, tuple[str, ...]]:
    """(None se a troca é ruído do OCR, senão o motivo; o resultado da releitura, se houve; as
    releituras)."""
    a, b = "".join(t.normal for t in caderno), "".join(t.normal for t in base)
    if a == b:
        return None, None, ()
    pouca_confianca = min(t.confianca for t in base) < confianca_critica
    if any(c.isdigit() for c in a):
        if pouca_confianca and _parecido(a, b) >= PARECIDO_COM_POUCA_CONFIANCA:
            return None, None, ()
        if pouca_confianca:
            return NUMERO_POUCO_CONFIAVEL, None, ()
        origens = tuple(o for t in base for o in t.origens)
        leituras = releitor(origens) if releitor is not None and origens and _algarismos(b) else None
        if not leituras:
            return NUMERO_COM_CONFIANCA, None, ()
        leituras = tuple(leituras)
        julgamento = julgar_releituras(leituras, a, b)
        if julgamento == CONFERE:
            return None, CONFERE, leituras
        motivo = NUMERO_COM_CONFIANCA if julgamento == CONFIRMA_A_BASE else NUMERO_RELEITURA_DIVERGENTE
        return motivo, julgamento, leituras
    if min(_distancia(a, b), _distancia(a.translate(CONFUSOES), b.translate(CONFUSOES))) <= 1:
        return None, None, ()  # uma letra trocada: "NBM" -> "NEM", "a" -> "2", "do" -> "de" (calibração de 23/11/2026)
    semelhanca = _parecido(a.translate(CONFUSOES), b.translate(CONFUSOES))
    if semelhanca >= PARECIDO or (pouca_confianca and semelhanca >= PARECIDO_COM_POUCA_CONFIANCA):
        return None, None, ()
    return "palavra diferente", None, ()


def comparar_com_ocr(
    texto_ato: str, palavras_ocr: Sequence[tuple], confianca_critica: float = 90.0, releitor: Releitor | None = None
) -> ResultadoOcr:
    """Diferenças entre o texto do decreto e o OCR da base que o OCR não explica (ver o
    início do módulo). `palavras_ocr`: (texto, confiança 0 a 100) ou (texto, confiança, origem),
    na ordem do OCR; a origem só serve à releitura (`releitor`)."""
    caderno, base = tokens_do_caderno(texto_ato), tokens_do_ocr(palavras_ocr)
    operacoes = SequenceMatcher(None, [t.normal for t in caderno], [t.normal for t in base], autojunk=False)
    nao_explicadas: list[Diferenca] = []
    explicadas = 0
    julgamentos: list[str] = []
    relidos: list[tuple[str, str, tuple[str, ...]]] = []
    for etiqueta, i1, i2, j1, j2 in operacoes.get_opcodes():
        if etiqueta in ("equal", "insert"):  # "insert": texto que só está na base, ignorado
            continue
        trecho_caderno = " ".join(t.original for t in caderno[i1:i2])
        trecho_base = " ".join(t.original for t in base[j1:j2])
        if etiqueta == "delete":
            if all(len(t.normal) <= 1 and not t.normal.isdigit() for t in caderno[i1:i2]):
                explicadas += 1
            else:
                nao_explicadas.append(Diferenca(trecho_caderno, "", "falta na base"))
            continue
        motivo, julgamento, leituras = _explicar_troca(caderno[i1:i2], base[j1:j2], confianca_critica, releitor)
        if julgamento is not None:
            julgamentos.append(julgamento)
            relidos.append((trecho_caderno, trecho_base, leituras))
        if motivo is None:
            explicadas += 1
        else:
            nao_explicadas.append(Diferenca(trecho_caderno, trecho_base, motivo, leituras))
    return ResultadoOcr(
        tuple(nao_explicadas), explicadas, julgamentos.count(CONFERE), julgamentos.count(CONFIRMA_A_BASE),
        julgamentos.count(DIVERGENTE), tuple(relidos),
    )


def decidir_em_periodo_ruim(resultado: ResultadoOcr) -> str:
    """Regra (c) para as digitalizações ruins: DUPLICATA sem diferença não explicada; CONFERIR
    se alguma é um número diferente lido com confiança (a republicação que muda um número);
    senão NAO_COMPARADO (o OCR não decide; segue como base em imagem)."""
    if resultado.sem_diferenca_de_verdade:
        return DUPLICATA
    if any(d.motivo in NUMEROS_COM_CONFIANCA for d in resultado.nao_explicadas):
        return CONFERIR
    return NAO_COMPARADO
