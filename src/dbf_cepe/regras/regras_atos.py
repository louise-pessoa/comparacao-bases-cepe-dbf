"""Regras para reconhecer atos no texto do Diário Oficial de Pernambuco.

É a fonte única das expressões regulares do projeto: o que é específico de cada espécie
em `especies.py` (cabeçalho, abertura, fecho e tipos do decreto) vem daqui, e o separador,
o identificador, o catálogo e as ferramentas usam estas regras. Reconhece, em texto já
extraído do PDF de um caderno, estas espécies:

    Decreto, Edital, Portaria      -> cabeçalho, número, ano, órgão, tipo, data do ato
    Despacho (presumido)           -> idem, só com número no cabeçalho
    Errata                         -> ato referido (espécie, número, ano) e destino

Edital e despacho que tiram o efeito de outro edital ("torna sem efeito o Edital DBF nº
142/2022") trazem esse edital em `ato_referido`.
    Republicação                   -> marcador "(REPUBLICADO ...)" ligado ao ato certo

Uso mínimo:

    from dbf_cepe.regras.regras_atos import identificar
    for achado in identificar(texto_do_caderno):
        print(achado.especie, achado.numero, achado.tipo, achado.data_do_ato)

A tabela de exemplos (entrada -> resultado esperado) fica em tests/test_regras_atos.py.

O que o código pressupõe sobre o texto (ver `limpar_texto`):
  - uma linha do Diário por linha do texto (as quebras do PDF são mantidas);
  - ligaduras "ﬁ", "ﬂ"... já convertidas (o Diário as traz seguidas de um espaço
    espúrio: "beneﬁ ciário"), e os códigos de controle 0x80 a 0x9F trocados pelo caractere
    do cp1252 ("€", aspas, travessão);
  - o cabeçalho do ato está no INÍCIO de uma linha e em MAIÚSCULAS. Citações no
    corpo do texto ("o Decreto nº 21.959, de ...") nunca contam.

Casos de borda tratados (viram `avisos` do achado, nunca descarte em silêncio):
  - cabeçalho sem número ("EDITAL DE CONVOCAÇÃO", "PORTARIA SEE/SEGP DE 20 DE ...");
  - cabeçalho que parece citação quebrada em duas linhas ("... designada, por
    meio da" + "PORTARIA Nº 2224/2026, de 29 de julho de 2026, para compor ...");
  - data do ato que não está no cabeçalho (lida da linha "Recife, 22 de abril de
    2026." do fecho) ou que não existe;
  - órgão que não está no cabeçalho ("EDITAL Nº 43/2026"): o título em MAIÚSCULAS logo
    acima ("SECRETARIA DE ADMINISTRAÇÃO") vira `orgao_do_titulo`, uma pista de baixa
    confiança que só entra em `sefaz`, nunca em `orgao`;
  - marcador de republicação que não se liga a nenhum ato conhecido;
  - cabeçalho de edital quebrado em até 3 linhas ("EDITAL DE CREDENCIAMENTO DE ESTÍMULO À
    ATIVIDADE PORTUÁRIA" / "DBM Nº 054/2010", setembro de 2010);
  - errata que repete o cabeçalho do ato corrigido ("ERRATA" / "EDITAL DBF Nº 016/2020"):
    o cabeçalho é da errata, não um edital a mais.

Evidência de cada padrão (mesma convenção do projeto): "amostra" = conferido em
caderno real; "publicado" = conferido em ato publicado, sem caderno versionado;
"presumido" = deduzido, falta amostra. Os tipos de edital e portaria nasceram
dos cadernos de 25/04, 26/06, 15/07, 21/10 e 22/10/2026.

Histórico: até 11/11/2026 este arquivo era mantido só com a biblioteca padrão, para poder
ser enviado sozinho à equipe da CEPE. Não há mais envio (decisão de 11/11/2026).
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from datetime import date

EVIDENCIA_AMOSTRA = "amostra"
EVIDENCIA_PUBLICADO = "publicado"
EVIDENCIA_PRESUMIDO = "presumido"

# ----------------------------------------------------------------------------
# 1. Limpeza de texto
# ----------------------------------------------------------------------------

_LIGADURAS = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"}
# Ligadura + espaço espúrio (cada ligadura do Diário vem seguida de um espaço).
_LIGADURA_COM_ESPACO = re.compile("([" + "".join(_LIGADURAS) + "]) ")
_ESPACOS_ESTRANHOS = str.maketrans({" ": " ", " ": " ", " ": " ", "﻿": " "})
_ESPACOS = re.compile(r"\s+")


def _de_cp1252(codigo: int) -> str:
    try:
        return bytes([codigo]).decode("cp1252")
    except UnicodeDecodeError:  # 0x81, 0x8D, 0x8F, 0x90 e 0x9D não existem no cp1252
        return chr(codigo)


# Códigos de controle C1 (0x80 a 0x9F) que a fonte do PDF entrega no lugar do caractere da
# codificação do Windows (cp1252): 0x80 é o "€", 0x93/0x94 são aspas etc. Caso real:
# Decreto 35.237/2010, "vinho tinto, acima de 8 € a garrafa", com o € gravado como 0x80 e
# sem desenho na fonte (o Diário mostra um espaço). Decisão de 16/11/2026: converter.
# Um caractere vira um caractere, então as posições no texto não mudam.
_CONTROLES_DO_CP1252 = str.maketrans({chr(c): _de_cp1252(c) for c in range(0x80, 0xA0)})


def limpar_ligaduras(texto: str) -> str:
    """'beneﬁ ciário' -> 'beneficiário'; ligadura sem espaço também é convertida. Também
    converte os códigos de controle C1 que vêm no lugar de caracteres do cp1252 (0x80 -> €)."""
    texto = texto.translate(_CONTROLES_DO_CP1252)
    texto = _LIGADURA_COM_ESPACO.sub(lambda m: _LIGADURAS[m.group(1)], texto)
    for ligadura, letras in _LIGADURAS.items():
        texto = texto.replace(ligadura, letras)
    return texto


def limpar_texto(texto: str) -> str:
    """Ligaduras convertidas e espaços estranhos (não separável etc.) trocados
    por espaço comum. Mantém as quebras de linha. Em texto já limpo não muda
    nada, então as posições calculadas antes e depois coincidem."""
    return limpar_ligaduras(texto).translate(_ESPACOS_ESTRANHOS)


def juntar_linhas(trecho: str) -> str:
    """Uma linha só, espaços colapsados. O texto justificado do Diário chega com
    palavras separadas por quebra de linha ('Na \\npublicação \\nreferente')."""
    return _ESPACOS.sub(" ", trecho).strip()


# ----------------------------------------------------------------------------
# 2. Peças reutilizadas
# ----------------------------------------------------------------------------

# "ﬁ" seguido de espaço espúrio ("modiﬁ cações"): um PDF avulso pode chegar assim.
_FI = r"(?:fi|ﬁ\s?)"
# "ção" ou "ções" (a, depois o plural), com ou sem acento.
_CAO = r"(?:[çc][ãa]o|[çc][õo]es)"
# "Dispõe sobre a(s) <assunto>": o Diário usa o plural quando o decreto trata de
# mais de um ato (ex.: "Dispõe sobre as prorrogações dos prazos..."); às vezes, sem o artigo
# ("Dispõe sobre renovação do prazo de fruição", Decreto 37.202/2011).
_DISPOE_SOBRE_A = r"Disp[õo]e\s+sobre\s+(?:(?:a|as)\s+)?"
# "Decreto nº" com as variantes de grafia do "nº".
_DECRETO_N = r"Decreto\s+n\s*\.?\s*[ºo°]\.?\s*"
# Decretos que regulamentam os programas da DBF: PRODEPE (21.959/1999), PEAP
# (34.560/2010), RICMS-PE (44.650/2017) e PROIND (44.766/2017, incluído em 11/11/2026:
# Decreto 48.526/2020, "Modifica o Decreto nº 44.766 [...] relativamente a condições para
# fruição do benefício fiscal"). Alterar um deles é alterar a NORMA, não o ato de uma
# empresa.
_DECRETOS_DE_PROGRAMA = rf"{_DECRETO_N}(?:21\.?959|34\.?560|44\.?650|44\.?766)\b"
# Norma de programa sem número de decreto conhecido (ver ALTERACAO_NORMA em TIPOS_DECRETO):
# verbo de norma no início ("Dispõe sobre" só se não for prorrogação, renovação, concessão,
# transferência, revogação, fruição ou migração, que são atos de empresa); nenhuma empresa específica
# ("à empresa X", "pela empresa X"; "empresa(s) beneficiária(s)" é genérico e não conta) nem
# incentivo concedido ("que concede", "concedidos à"; "concedidos a estabelecimentos" é
# genérico: 37.653/2011, "Reduz o prazo de utilização dos incentivos fiscais do PRODEPE
# concedidos a estabelecimentos importadores de pescado"); e o programa citado na ementa. Nos
# decretos fora da DBF (ex.: "Modifica o Decreto nº 38.438 [...] Programa de Jornada Extra de
# Segurança"), o tipo é só informativo (catálogo): o escopo vem de regras/programas.py.
_NORMA_DE_PROGRAMA = (
    rf"(?:Introduz\s+(?:altera[çc][õo]es|modi{_FI}ca[çc][õo]es)|Altera|Modi{_FI}ca|D[áa]\s+nova\s+reda[çc][ãa]o"
    r"|Regulamenta|Reduz|Estabelece|Disp[õo]e\s+sobre\s+(?!(?:(?:a|as|o|os)\s+)?(?:segund[ao]s?\s+|2\S*\s+)?"
    r"(?:prorroga|renova|concess|transfer|revoga|frui|migra)))\b"
    r"(?!.*\b(?:[àa]s?|pela|pelas|da|das|na|nas)\s+empresas?\b(?!\s+benefici[áa]ri))"
    r"(?!.*\b(?:que\s+conced(?:e|eu)|concedid[oa]s?\s+[àa](?!\s+estabelecimentos\b))\b)"
    r"(?=.*?(?:\bPrograma\b|\bPRODEPE\b|\bPROIND\b|\bPEAP\b|\bsistem[áa]tica\s+de\s+tributa[çc][ãa]o\b))"
)

# "Nº", "N°", "N.º", "Nº." e também "n°" (minúsculo). Sem letra colada antes
# ("PE" + "Nº" colados valem só com o símbolo º/°) nem depois ("NOTIFICAÇÃO" não é "No").
_ORDINAL = (
    r"(?:(?<![A-Za-zÀ-ú])[Nn]\s*\.?\s*[º°o](?![A-Za-zÀ-ú])"
    r"|[Nn]\s*\.?\s*[º°])\.?"
)
# Número do ato: "60.929" (com ponto de milhar), "017", "56" ou código composto
# "4050.2025.0021.SES" / "0014.2026.PNE" (edital de credenciamento).
_COMPOSTO = r"\d{2,4}\.\d{4}\.(?:\d{4}\.)?[A-Z]{2,}"
_NUMERO = rf"(?:{_COMPOSTO}|\d{{1,3}}(?:\.\d{{3}})+|\d+)"

# ----------------------------------------------------------------------------
# 3. Decreto
# ----------------------------------------------------------------------------

# Cabeçalho em MAIÚSCULAS, ex.: "DECRETO Nº 60.929, DE 25 DE JUNHO DE 2026".
# Propositalmente sensível a maiúsculas: as citações no corpo do texto ("Decreto
# nº 21.959, de 27 de dezembro de 1999") não podem ser confundidas com o
# cabeçalho. Tolera "N°", "N.º", "Nº", número sem ponto de milhar, vírgula
# ausente antes de "DE" e dia "1º".
CABECALHO_DECRETO = re.compile(
    r"(?<![A-Za-zÀ-ú])DECRETO\s+N\s*\.?\s*[º°o]\.?\s*"
    r"(?P<numero>\d{1,3}(?:\.\d{3})+|\d+)\s*,?\s*"
    r"DE\s+\d{1,2}\s*[º°o]?\s+DE\s+[A-ZÇÃÕÁÀÂÉÊÍÓÔÚ]+\s+DE\s+(?P<ano>\d{4})"
)

# Início de QUALQUER decreto (palavra em maiúsculas no começo da linha), inclusive o
# que não casa com o cabeçalho completo (sem data, número ilegível...): sai com aviso.
INICIO_DECRETO = re.compile(r"(?m)^[ \t]*DECRETO\b")

# Primeira frase depois da ementa: delimita a ementa e confirma que o cabeçalho
# abre um ato e não é uma citação. Quem substitui o titular abre com o próprio cargo
# ("A VICE GOVERNADORA, NO EXERCÍCIO DO CARGO DE GOVERNADORA DO ESTADO", "O PRESIDENTE
# DA ASSEMBLÉIA LEGISLATIVA ..., NO EXERCÍCIO DO CARGO DE GOVERNADOR DO ESTADO"); a
# abertura começa no artigo ("A"/"O") desse cargo. Decisão de 09/11/2026.
ABERTURA_DO_CORPO_DECRETO = re.compile(
    r"\b(?:A GOVERNADORA|O GOVERNADOR"
    r"|[AO]\s+[A-ZÀ-Ú][A-ZÀ-Ú\s,.-]{0,150}?NO\s+EXERC[ÍI]CIO\s+DO\s+CARGO\s+DE\s+GOVERNADORA?)\b"
)
# "... e a Independência do Brasil." encerra o texto do decreto, antes das assinaturas.
FECHO_DECRETO = re.compile(r"Independência\s+do\s+Brasil\.", re.IGNORECASE)
# Fecho dos decretos até 2010 (a troca foi entre set/2010 e mar/2012), sem a menção à
# Independência: "PALÁCIO DO CAMPO DAS PRINCESAS, em 18 de março de 2010.".
FECHO_ANTIGO_DECRETO = re.compile(
    r"PAL[ÁA]CIO\s+DO\s+CAMPO\s+DAS\s+PRINCESAS,\s+em\s+\d{1,2}\s*[º°o]?\s+de\s+[a-zç]+\s+de\s+\d{4}\.",
    re.IGNORECASE,
)


def _inicio(expressao: str) -> re.Pattern[str]:
    return re.compile(expressao, re.IGNORECASE)


# A classificação olha só o INÍCIO da ementa (aplicada com .match()). Buscar a
# palavra no texto todo erraria: a ementa de uma revogação pode citar
# "prorrogação", e o corpo da renovação cita "prorrogação" e "prorrogados".
# A ORDEM IMPORTA: as variantes mais específicas vêm antes das gerais (segunda
# prorrogação antes de prorrogação; alteração da norma antes da alteração de
# empresa). O credenciamento no PEAP é feito por EDITAL, não por decreto.
# Formato: (nome, padrão, evidência).
TIPOS_DECRETO: tuple[tuple[str, re.Pattern[str], str], ...] = (
    # Concessão do estímulo a uma empresa. Amostra: 60929 e os 28 do caderno de 26/06/2026.
    (
        "CONCESSAO",
        # "Dispõe sobre a fruição de estímulo ... PRODEPE" (2010, Decreto 34.733: o art. 1º
        # concede o estímulo) também é concessão. Decisão de 06/11/2026. Também "fruição do
        # estímulo" (32.997/2009).
        _inicio(
            r"(?:Concede\b|Disp[õo]e\s+sobre\s+a\s+concess[ãa]o\b"
            r"|Disp[õo]e\s+sobre\s+a\s+frui[çc][ãa]o\s+d[eo]\s+est[íi]mulo\b)"
        ),
        EVIDENCIA_AMOSTRA,
    ),
    # Alteração da NORMA do programa (não é ato de empresa). Publicado: "Introduz
    # modificações no Decreto nº 21.959", "Altera o Decreto nº 21.959", "Modifica o
    # Decreto nº 44.650 ...". O discriminador é o decreto citado.
    # Ou, de forma geral (decisão de 13/11/2026, `_NORMA_DE_PROGRAMA`), a ementa que altera,
    # regulamenta ou dispõe sobre um programa sem nomear uma empresa. Publicado, 2010: 34.560
    # ("Regulamenta a Lei nº 13.942 [...], que institui o Programa de Estímulo à Atividade
    # Portuária"), 34.566 e 35.691 (modificam o Decreto nº 30.403, do programa de calçados),
    # 35.092 ("Dispõe sobre a taxa de administração devida por empresa beneficiária do
    # Programa [...] Automotivo") e 36.043 (modifica o Decreto nº 28.800, sobre as "empresas
    # beneficiárias do PRODEPE").
    # "Estabelece termo final para apresentação de projeto relativo a fruição de incentivo do PRODEPE,
    # concedido pelos Decretos nº 30.686 [...]" (32.994/2009): norma sem empresa (decisão de 09/12/2026).
    (
        "ALTERACAO_NORMA",
        _inicio(
            rf"(?:(?:Introduz\s+(?:altera[çc][õo]es|modi{_FI}ca[çc][õo]es)|"
            rf"Altera|Modi{_FI}ca|D[áa]\s+nova\s+reda[çc][ãa]o)\b"
            rf"(?=.{{0,400}}?{_DECRETOS_DE_PROGRAMA})"
            rf"|{_NORMA_DE_PROGRAMA})"
        ),
        EVIDENCIA_PUBLICADO,
    ),
    # Alteração do decreto de uma empresa. Amostra: 60951 (plural); 60.134/2025 usa o singular.
    # "Introduz modificações no Decreto nº 30.159 [...], que concede incentivo do PRODEPE
    # à empresa ..." (2010) também é alteração de empresa. Decisão de 06/11/2026. E também
    # "Introduz modificações nos Decretos nº 29.674 [...] e nº 35.334 [...], que dispõem sobre
    # incentivos do PRODEPE concedidos à empresa ..." (35.947/2010). Decisão de 13/11/2026. E
    # "Introduz modificações no Decreto nº 19.891 [...], que dispõe sobre a fruição do incentivo
    # do PRODEPE à empresa ..." (32.999/2009).
    (
        "ALTERACAO",
        _inicio(
            rf"Introduz\s+(?:altera[çc][õo]es\b"
            rf"|modi{_FI}ca[çc][õo]es\b(?=.{{0,300}}?\b(?:que\s+conced(?:e|eu)\s+(?:o\s+)?(?:incentivo|est[íi]mulo)"
            rf"|concedid[oa]s?\s+[àa]\s+empresa\b|que\s+disp[õo]e\s+sobre\s+a\s+frui[çc][ãa]o\b)))"
        ),
        EVIDENCIA_AMOSTRA,
    ),
    # Segunda prorrogação / renovação: sem amostra real, padrão presumido.
    (
        "SEGUNDA_PRORROGACAO",
        _inicio(rf"{_DISPOE_SOBRE_A}(?:segunda|2\s*[ªa°º]?)\s+prorroga{_CAO}\b"),
        EVIDENCIA_PRESUMIDO,
    ),
    (
        "SEGUNDA_RENOVACAO",
        _inicio(rf"{_DISPOE_SOBRE_A}(?:segunda|2\s*[ªa°º]?)\s+renova{_CAO}\b"),
        EVIDENCIA_PRESUMIDO,
    ),
    # Prorrogação e renovação. Amostra: 60950 e 60945; publicado o plural em 58.817/2025.
    ("PRORROGACAO", _inicio(rf"{_DISPOE_SOBRE_A}prorroga{_CAO}\b"), EVIDENCIA_AMOSTRA),
    ("RENOVACAO", _inicio(rf"{_DISPOE_SOBRE_A}renova{_CAO}\b"), EVIDENCIA_AMOSTRA),
    # Transferência do estímulo para outra empresa. Amostra: 60505. "Transfere" é presumido.
    (
        "TRANSFERENCIA",
        _inicio(rf"(?:{_DISPOE_SOBRE_A}transfer[êe]ncias?\b|Transfere\b)"),
        EVIDENCIA_AMOSTRA,
    ),
    # Migração do estímulo de uma empresa (mudança de estabelecimento, inciso I do § 2º do art.
    # 23 do Decreto nº 21.959). Publicado: 37.240/2011 ("Dispõe sobre a migração de estímulo do
    # PRODEPE concedido à empresa ..."). Decisão de 02/12/2026: tipo próprio, sem modelo.
    ("MIGRACAO", _inicio(rf"{_DISPOE_SOBRE_A}migra{_CAO}\b"), EVIDENCIA_PUBLICADO),
    # PROIND. Amostra: 60.903 e 60.913 (caderno de 26/06/2026).
    (
        "AUTORIZACAO_PROIND",
        _inicio(r"Autoriza\s+a\s+utiliza[çc][ãa]o\s+do\s+(?:incentivo|benef[íi]cio)\b"),
        EVIDENCIA_AMOSTRA,
    ),
    # Revogação. Publicado: 39.773/2013. "Torna sem efeito" e "Dispõe sobre a revogação": presumidos.
    (
        "REVOGACAO",
        _inicio(
            r"(?:Revoga\b|Torna\s+sem\s+efeito\b|Disp[õo]e\s+sobre\s+a\s+revoga[çc][ãa]o\b)"
        ),
        EVIDENCIA_PUBLICADO,
    ),
    # Terceirização da industrialização. Amostra: 60233.
    ("TERCEIRIZACAO", _inicio(r"Autoriza\s+a\s+terceiriza[çc][ãa]o\b"), EVIDENCIA_AMOSTRA),
)

# ----------------------------------------------------------------------------
# 4. Edital
# ----------------------------------------------------------------------------

# Início de QUALQUER edital: a palavra em maiúsculas no começo da linha.
INICIO_EDITAL = re.compile(r"(?m)^[ \t]*EDITAL\b")

# Cabeçalho com número. O "qualificador" (entre EDITAL e o número, na mesma
# linha, sem dígitos) é o órgão ("DBF", "FACEPE/SECTI") ou o tipo ("DE
# CREDENCIAMENTO"); quem separa os dois é `_qualificador`. Formatos vistos:
#   EDITAL DBF Nº 017 /2026                 EDITAL DE INTIMAÇÃO Nº 005/2026
#   EDITAL Nº 43/2026                       EDITAL FACEPE 35/2026 - PBPG ...
#   EDITAL DE CREDENCIAMENTO Nº. 4050.2025.0021.SES.     EDITAL DE CREDENCIAMENTO N° 0014.2026.PNE
CABECALHO_EDITAL = re.compile(
    r"(?m)^[ \t]*EDITAL\b"
    r"(?P<qualificador>[^\n\d]{0,70}?)"
    rf"(?:\s*{_ORDINAL}\s*|\s+(?=\d+\s*/\s*\d{{4}}))"
    rf"(?P<numero>{_NUMERO})"
    r"(?:\s*/\s*(?P<ano>\d{4}))?"
)

# Cabeçalho de edital quebrado em até 3 linhas, com o "Nº" obrigatório. Só vale quando
# `CABECALHO_EDITAL` não casa e TODAS as linhas antes do número estão em maiúsculas
# (`_cabecalho_edital_em_linhas`). Formatos vistos em 2010:
#   EDITAL DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA / DBM Nº 054/2010
#   EDITAL DE CREDENCIAMENTO DA SISTEMÁTICA DE / TRIBUTAÇÃO RELATIVA A PRODUTOS FARMACÊUTICOS Nº / 0004/2010
# A primeira linha precisa trazer o título, e o número não pode ser de processo ("EDITAL DE
# NOTIFICAÇÃO" / "PROCESSO SIGEPE Nº 0217330-7/2017" não vale).
CABECALHO_EDITAL_EM_LINHAS = re.compile(
    r"(?m)^[ \t]*EDITAL\b"
    r"(?P<qualificador>[^\n\d]{0,90}(?:\n[^\n\d]{0,90}){1,2}?)"
    rf"\s*{_ORDINAL}\s*"
    rf"(?P<numero>{_NUMERO})"
    r"(?:\s*/\s*(?P<ano>\d{4}))?"
)

# Tipo = início do título (qualificador "DE <tipo>" ou a linha seguinte ao cabeçalho).
# Aplicado com .match(). Amostra: dbf (credenciamento), SES/SAD/FUNDARPE, FACEPE etc.
TIPOS_EDITAL: tuple[tuple[str, re.Pattern[str], str], ...] = (
    # "resolve descredenciar" apareceu em edital da DPC; falta um da DBF: presumido.
    ("DESCREDENCIAMENTO", _inicio(r"(?:Descredenciamento|Descredenciar)\b"), EVIDENCIA_PRESUMIDO),
    # Edital que tira o efeito de outro edital (decisão de 21/12/2026). A DBF não publica
    # despacho para isso: publica outro edital, com o título no cabeçalho ou na linha de baixo.
    # Amostra (cadernos de 2012 a 2024): "EDITAL DBF 148/2022" / "CANCELAMENTO DE EDITAL" / "A
    # Diretoria [...] – DBF torna sem efeito o Edital DBF nº 142/2022 [...]" (também 161/2022,
    # 005/2023, 158/2023); "EDITAL DBF Nº 130/2014" / "CANCELAMENTO"; "CANCELAMENTO DE EDITAL DE
    # CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA" (068/2014); "CANCELAMENTO DE
    # CREDENCIAMENTO ..." (249/2024); "EDITAL DE CANCELAMENTO DBM Nº 001/2012". Vem antes de
    # CREDENCIAMENTO, mas o .match() no início já separa os dois.
    ("CANCELAMENTO", _inicio(r"Cancelamento\b"), EVIDENCIA_AMOSTRA),
    # "EDITAL DE REVOGAÇÃO DBM Nº 001/2011 - CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA"
    # (26/11/2011; também 002/2011, 27/12/2011) e "EDITAL DBF Nº 075/2015" / "REVOGAÇÃO DO
    # CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA" (07/08/2015).
    ("REVOGACAO", _inicio(r"Revoga[çc][ãâa]o\b"), EVIDENCIA_AMOSTRA),
    ("CREDENCIAMENTO", _inicio(r"Credenciamento\b"), EVIDENCIA_AMOSTRA),
    # "RENOVAÇÃO DO CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA" (Edital DBF 016/2020) e
    # "PRORROGAÇÃO DO CREDENCIAMENTO ..." (017/2020). O Diário às vezes traz "RENOVAÇÂO".
    ("RENOVACAO", _inicio(r"Renova[çc][ãâa]o\b"), EVIDENCIA_AMOSTRA),
    ("PRORROGACAO", _inicio(r"Prorroga[çc][ãâa]o\b"), EVIDENCIA_AMOSTRA),
    ("INTIMACAO", _inicio(r"Intima[çc][ãa]o\b"), EVIDENCIA_AMOSTRA),
    ("CONVOCACAO", _inicio(r"Convoca[çc][ãa]o\b"), EVIDENCIA_AMOSTRA),
    ("CHAMAMENTO_PUBLICO", _inicio(r"Chamamento\s*P[úu]blico\b"), EVIDENCIA_AMOSTRA),
    ("CONCURSO_PUBLICO", _inicio(r"Concurso\s+P[úu]blico\b"), EVIDENCIA_AMOSTRA),
    ("NAO_CONCORRENCIA", _inicio(r"N[ãa]o\s+Concorr[êe]ncia\b"), EVIDENCIA_AMOSTRA),
    ("DIVULGACAO", _inicio(r"Divulga[çc][ãa]o\b"), EVIDENCIA_AMOSTRA),
    ("NOTIFICACAO", _inicio(r"Notifica[çc][ãa]o\b"), EVIDENCIA_AMOSTRA),
)

# Fecho do edital: a linha "Recife, 03 de julho de 2026." (todos os 48 editais da DBF/DBM dos
# cadernos de 2010, 2019, 2020, 2025 e 2026 terminam assim, seguidos do nome e do cargo).
FECHO_EDITAL = re.compile(
    r"(?m)^[ \t]*Recife,?\s*\d{1,2}\s*[º°]?\s+de\s+[A-Za-zçÇ]{3,9}\s+de\s+\d{4}\.?[ \t]*$"
)
# Cargo de quem assina o edital, em linha própria: "Diretor", "DIRETOR", "Diretor em exercício".
CARGO_ASSINANTE_EDITAL = re.compile(r"^(?:Diretora?|DIRETORA?)(?:\s+(?:em\s+exerc[íi]cio|EM\s+EXERC[ÍI]CIO))?$")

# Órgãos que contam como SEFAZ/DBF no escopo deste projeto. DBM foi informado pelo
# responsável do projeto como outro nome válido da DBF ("Diretoria de Benefícios Fiscais e
# Relações com os Municípios"); aparece nos editais de credenciamento do PEAP de setembro de
# 2010 ("EDITAL DE CREDENCIAMENTO DE ESTÍMULO À ATIVIDADE PORTUÁRIA" / "DBM Nº 054/2010").
ORGAOS_EDITAL_SEFAZ = frozenset({"DBF", "DBM"})
# Órgãos da própria Fazenda que o responsável pelo projeto EXCLUIU da demanda (a DPC não
# faz parte): reconhecidos, mas sempre fora do escopo.
ORGAOS_FORA_DA_DEMANDA = frozenset({"DPC"})

# Ato que tira o efeito de um edital: verbo operativo e, logo depois (sem ponto nem
# ponto e vírgula no meio), o edital com o número. Serve ao edital de cancelamento ou
# revogação da DBF e ao despacho. Formatos vistos nos cadernos de 2011 a 2024:
#   torna sem efeito o Edital DBF nº 142/2022              resolve CANCELAR o Edital DBF nº 244/2024
#   e cancelar o Edital DBF nº 128/2014                     fica cancelado o edital do PROINFRA nº ...
#   ficam revogados o edital de credenciamento nº 105/2011
#   Fica revogado, a partir da data de publicação deste edital, o Edital DBF nº 066 ...
# O substantivo não conta ("considerando o cancelamento do Edital DBF n° 034/2021", no
# credenciamento que o substitui): "cancela" e "revoga" exigem o fim da palavra.
ANULACAO_DE_EDITAL = re.compile(
    r"\b(?:torna(?:r)?\s+sem\s+efeito|cancela(?:r)?|revoga(?:r)?|(?:cancelad|revogad)[oa]s?)\b"
    r"[^.;]{0,80}?\bedita(?:l|is)\b"
    r"(?P<qualificador>[^.;\d]{0,60}?)"
    rf"\s*{_ORDINAL}\s*"
    rf"(?P<numero>{_NUMERO})"
    r"(?:\s*/\s*(?P<ano>\d{4}))?",
    re.IGNORECASE,
)
# Até onde, desde o cabeçalho, a anulação é procurada (o edital de cancelamento a traz na
# primeira frase; mais longe, é outra coisa citada no corpo).
_JANELA_DA_ANULACAO = 1200

# ----------------------------------------------------------------------------
# 5. Portaria
# ----------------------------------------------------------------------------

INICIO_PORTARIA = re.compile(r"(?m)^[ \t]*PORTARIA\b")

# Formatos vistos (todos com "Nº"):
#   PORTARIA SF Nº 76, DE 24.04.2026          PORTARIA FUNASE Nº 396/2026, de 25 de junho de 2026.
#   PORTARIA SEE Nº 3669DE 25 DE JUNHO DE 2026   PORTARIA CONJUNTA SAD/UPE Nº 126 DO DIA 24 DE ABRIL DE 2026
#   PORTARIA Nº 937/2026 de 22.04.2026        PORTARIA DO COMANDO-GERAL Nº 340/DGP3, de 22 de abril de 2026.
#   PORTARIA ADMINISTRATIVA nº 56 / 2026 - CBMPE - DGP - DA, DE 19 de junho de 2026.
CABECALHO_PORTARIA = re.compile(
    r"(?m)^[ \t]*PORTARIA\b"
    r"(?P<qualificador>[^\n\d]{0,70}?)"
    rf"\s*{_ORDINAL}\s*"
    rf"(?P<numero>{_NUMERO})"
    r"(?:\s*/\s*(?P<ano>\d{4}))?"
)

# Tipo = primeiro verbo operativo do ato (depois de "RESOLVE:" quando houver).
# Formato: (nome, padrão, evidência). Procurado em qualquer ponto da janela.
TIPOS_PORTARIA: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("DESIGNACAO", _inicio(r"\bDesignar\b"), EVIDENCIA_AMOSTRA),
    ("DISPENSA", _inicio(r"\bDispensar\b"), EVIDENCIA_AMOSTRA),
    ("EXONERACAO", _inicio(r"\bExonerar\b"), EVIDENCIA_AMOSTRA),
    ("CONCESSAO", _inicio(r"\bConceder\b"), EVIDENCIA_AMOSTRA),
    ("PRORROGACAO", _inicio(r"\bProrrogar\b"), EVIDENCIA_AMOSTRA),
    ("SUBSTITUICAO", _inicio(r"\bProceder\s+à\s+substitui[çc][ãa]o\b"), EVIDENCIA_AMOSTRA),
    # SF 128/2026: "A Portaria SF nº 002 ... passa a vigorar com as seguintes modificações".
    ("ALTERACAO", _inicio(r"\bpassa\s+a\s+vigorar\b"), EVIDENCIA_AMOSTRA),
    # SF 200/2026: "Declarar a perda por renúncia ao incentivo do PRODEPE".
    ("PERDA_INCENTIVO", _inicio(r"\bDeclarar\s+a\s+perda\b"), EVIDENCIA_AMOSTRA),
)
_RESOLVE = re.compile(r"\bRESOLVE\s*:?")
_JANELA_TIPO_PORTARIA = 900  # caracteres depois do cabeçalho

# Portaria da SEFAZ: órgão "SF" no cabeçalho (PORTARIA SF Nº 76, DE 24.04.2026).
ORGAOS_PORTARIA_SEFAZ = frozenset({"SF"})

# ----------------------------------------------------------------------------
# 5b. Despacho (PRESUMIDO)
# ----------------------------------------------------------------------------

# Pedido de 21/12/2026: reconhecer o despacho da DBF que tira o efeito de um edital
# ("DESPACHO DBF Nº X" / "torna sem efeito o Edital Nº Y"). Nos cadernos do Poder Executivo de
# 2010 a 2026 (cerca de 4.200 baixados) não há nenhum despacho da DBF/DBM: ela faz isso por
# edital (tipos CANCELAMENTO e REVOGACAO em TIPOS_EDITAL). Por isso tudo aqui é presumido, com
# o formato copiado do edital da DBF. Os despachos dos cadernos são de outros órgãos: "DESPACHO
# HOMOLOGATÓRIO Nº 38, DO DIA ...", "DESPACHO N° 01/2026. PROCESSO N° ... CONSULENTE: ...",
# "DESPACHO CREDITO EXPORTAÇÃO Nº 001/2026" e centenas de despachos de pessoal sem número.
INICIO_DESPACHO = re.compile(r"(?m)^[ \t]*DESPACHO\b")

# Só o cabeçalho COM número conta (não há aviso de "sem número", ao contrário do edital): os
# despachos de pessoal sem número ("DESPACHO DA DIRETORIA DE RECURSOS HUMANOS") são centenas
# por ano e encheriam o catálogo de linhas a conferir. Mesmo formato do edital:
#   DESPACHO DBF Nº 001/2026 (presumido)    DESPACHO HOMOLOGATÓRIO Nº 38, DO DIA 23 DE JANEIRO 2026
#   DESPACHO N° 01/2026. PROCESSO N° ...    DESPACHO CREDITO EXPORTAÇÃO Nº 001/2026
CABECALHO_DESPACHO = re.compile(
    r"(?m)^[ \t]*DESPACHO\b"
    r"(?P<qualificador>[^\n\d]{0,70}?)"
    rf"(?:\s*{_ORDINAL}\s*|\s+(?=\d+\s*/\s*\d{{4}}))"
    rf"(?P<numero>{_NUMERO})"
    r"(?:\s*/\s*(?P<ano>\d{4}))?"
)

# Tipo = primeiro verbo operativo do despacho (procurado em qualquer ponto da janela, como na
# portaria). Todos presumidos: nenhum despacho da DBF nos cadernos.
TIPOS_DESPACHO: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("TORNA_SEM_EFEITO", _inicio(r"\btorna(?:r)?\s+sem\s+efeito\b"), EVIDENCIA_PRESUMIDO),
    ("CANCELAMENTO", _inicio(r"\b(?:cancela(?:r)?|fica(?:m)?\s+cancelad[oa]s?)\b"), EVIDENCIA_PRESUMIDO),
    ("REVOGACAO", _inicio(r"\b(?:revoga(?:r)?|fica(?:m)?\s+revogad[oa]s?)\b"), EVIDENCIA_PRESUMIDO),
)
_JANELA_TIPO_DESPACHO = 900  # caracteres depois do cabeçalho

# Despacho da SEFAZ/DBF: os mesmos órgãos do edital (DBF e DBM).
ORGAOS_DESPACHO_SEFAZ = ORGAOS_EDITAL_SEFAZ

# ----------------------------------------------------------------------------
# 6. Errata, retificação e republicação
# ----------------------------------------------------------------------------

# Errata: linha que começa com "ERRATA" ou "Errata" (não tem número próprio; a
# chave é o ato referido).
ERRATA_LINHA = re.compile(r"(?m)^[ \t]*(?:ERRATA|Errata)\b")

# Marcador de republicação. "republicado no DOE" dentro de texto normativo
# ("o Decreto nº 56.378, republicado no DOE de 06/06/2024") e a "Revolução
# Republicana" do fecho dos decretos NÃO são republicação.
REPUBLICACAO_MARCADOR = re.compile(
    r"republicad[oa]s?\s+por\s+haver(?:em)?\s+sa[ií]d[oa]s?"
    r"|republicad[oa]s?\s+por\s+(?:haver\s+)?(?:incorre[çc][ãa]o|inconsist[êe]ncia)"
    r"|\d[ªº]\s*republica[çc][ãa]o"
    r"|aviso\s+de\s+republica[çc][ãa]o"
    r"|republica[çc][ãa]o\s+d[oe]s?\s+edital",
    re.IGNORECASE,
)

# Espécies que uma errata pode corrigir (as três primeiras são as de interesse;
# as demais viram destino "outro").
ESPECIES_REFERIDAS = (
    "Decreto", "Portaria", "Edital", "Despacho", "Resolução", "Lei Complementar", "Lei",
    "Instrução Normativa", "Termo de Fomento", "Contrato", "Aviso", "Ato",
)
ATO_REFERIDO = re.compile(
    r"\b(" + "|".join(sorted(map(re.escape, ESPECIES_REFERIDAS), key=len, reverse=True)) + r")\b"
    r"(?:[^\n.;:]{0,80}?\bn[ºo°]\.?\s*(\d[\d./-]*))?",
    re.IGNORECASE,
)
DESTINOS_ERRATA = {"decreto": "decreto", "edital": "edital", "portaria": "portaria"}

# ----------------------------------------------------------------------------
# 7. Datas
# ----------------------------------------------------------------------------

_MESES = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "março": 3, "abril": 4, "maio": 5,
    "junho": 6, "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10,
    "novembro": 11, "dezembro": 12,
}
# "24.04.2026", "25/06/2026", "13.4.2016"
_DATA_NUMERICA = re.compile(r"(?<![\d.])(\d{1,2})[./](\d{1,2})[./](\d{4})(?!\d)")
# "25 DE JUNHO DE 2026", "1º de julho de 2026", "DE22 DE ABRIL DE 2026"
_DATA_EXTENSO = re.compile(
    r"(?<!\d)(\d{1,2})\s*[º°]?\s*(?:de|do)\s*([A-Za-zçÇãÃ]{3,9})\s*(?:de|do)\s*(\d{4})(?!\d)",
    re.IGNORECASE,
)
# Fecho do edital e de algumas portarias: "Recife, 22 de abril de 2026."
_DATA_DO_FECHO = re.compile(
    r"Recife,?\s*(?P<data>\d{1,2}\s*[º°]?\s*de\s+[A-Za-zçÇãÃ]{3,9}\s+de\s+\d{4})", re.IGNORECASE
)


def _montar_data(dia: str, mes: int | None, ano: str) -> str | None:
    if mes is None:
        return None
    try:
        return date(int(ano), mes, int(dia)).isoformat()
    except ValueError:
        return None


def data_no_texto(texto: str) -> str | None:
    """Primeira data do trecho, como AAAA-MM-DD; None se não houver data válida."""
    candidatas: list[tuple[int, str | None]] = []
    for m in _DATA_NUMERICA.finditer(texto):
        candidatas.append((m.start(), _montar_data(m.group(1), int(m.group(2)), m.group(3))))
    for m in _DATA_EXTENSO.finditer(texto):
        mes = _MESES.get(m.group(2).casefold())
        candidatas.append((m.start(), _montar_data(m.group(1), mes, m.group(3))))
    validas = sorted((pos, data) for pos, data in candidatas if data)
    return validas[0][1] if validas else None


# ----------------------------------------------------------------------------
# 8. Marcadores de início de ato (onde o trecho de um ato termina)
# ----------------------------------------------------------------------------

# Quando o documento COMEÇA por uma destas espécies, é outro tipo de ato.
NOMES_OUTRAS_ESPECIES: tuple[str, ...] = (
    "LEI COMPLEMENTAR",
    "LEI",
    "PORTARIA",
    "EDITAL",
    "ERRATA",
    "RESOLUÇÃO",
    "INSTRUÇÃO NORMATIVA",
    "COMUNICADO",
    "DECISÃO",
    "RETIFICAÇÃO",
    "DELIBERAÇÃO",
    "ORDEM DE SERVIÇO",
)
# Nomes que, no começo da linha, abrem um ato (usado também pelo separador do projeto).
NOMES_DE_MARCADOR = frozenset(
    set(NOMES_OUTRAS_ESPECIES)
    | {"DECRETO", "ATOS DO DIA", "ATO DO DIA", "EXTRATO", "AVISO", "DESPACHO"}
)
# Nome seguido de " / " é cabeçalho de tabela, não ato ("Nº PROCESSO / CONTRIBUINTE / CACEPE /" +
# "DESPACHO / DATA.", no Edital PRODEAUTO DBM 005/2012 de 17/04/2012).
NAO_E_CABECALHO_DE_TABELA = r"(?![ \t]+/)"
MARCADOR_DE_ATO = re.compile(
    r"(?m)^[ \t]*(?:"
    + "|".join(re.escape(n) for n in sorted(NOMES_DE_MARCADOR, key=len, reverse=True))
    + r"|Errata)\b" + NAO_E_CABECALHO_DE_TABELA
)

# Linha que continua uma frase quebrada: termina em vírgula ou em preposição/
# artigo minúsculos ("... designada, por meio da" + "PORTARIA Nº 2224/2026"). Um
# cabeçalho precedido por ela é provavelmente uma citação, não um ato.
_CONTINUA_FRASE = re.compile(
    r"(?:,|\b(?:da|de|do|das|dos|a|o|as|os|e|ou|em|no|na|nos|nas|ao|aos|à|às|por|"
    r"para|com|que|pela|pelo|pelas|pelos|conforme|nº|n°))\s*$"
)

# Linha de assinatura/cargo: curta, sem dígitos nem pontuação final ("Secretário
# da Fazenda", "RAQUEL TEIXEIRA LYRA LUCENA", "Diretor").
_PONTUACAO_FINAL = (".", ":", ";", ",")
_MAX_PALAVRAS_ASSINATURA = 12

# Linha que fecha o ato (usada para dizer se a republicação veio logo após o fecho).
_FECHO_POR_ESPECIE = {
    "Decreto": FECHO_DECRETO,
    "Portaria": re.compile(r"\bentra(?:r[áa])?\s+em\s+vigor\b|\bRESOLVE\b|\bPublique-se\b", re.IGNORECASE),
    "Edital": re.compile(r"Recife,?\s*\d", re.IGNORECASE),
    "Despacho": re.compile(r"Recife,?\s*\d", re.IGNORECASE),
}

_LIMITE_DATA_DO_FECHO = 3000  # caracteres do ato em que se procura "Recife, <data>"

# Título da seção: quando o cabeçalho do edital/portaria não traz o órgão ("EDITAL Nº
# 43/2026"), o Diário costuma trazê-lo numa linha em MAIÚSCULAS logo acima ("DIRETORIA
# GERAL DE PLANEJAMENTO E CONTROLE DA AÇÃO FISCAL – DPC"; "SECRETARIA DE ADMINISTRAÇÃO").
# É uma pista de BAIXA confiança: só serve ao escopo e nunca esconde um ato que cite programa
# da DBF (isso é checado em catalogo.py). Fica em `Achado.orgao_do_titulo`, nunca em `orgao`.
_LINHAS_PARA_TRAS_DO_TITULO = 8  # linhas não vazias olhadas antes do cabeçalho
_INICIO_DE_TITULO = re.compile(
    r"^(?:SECRETARIA|DIRETORIA|UNIVERSIDADE|AG[ÊE]NCIA|FUNDA[ÇC][ÃA]O|FUND\b|PROCURADORIA|"
    r"DEPARTAMENTO|COMPANHIA|INSTITUTO|POL[ÍI]CIA|CORPO DE BOMBEIROS|TRIBUNAL|CONTROLADORIA|"
    r"JUNTA|SUPERINTEND[ÊE]NCIA|GABINETE|HOSPITAL|AUTARQUIA|CASA CIVIL|CASA MILITAR)\b"
)
# Linhas em maiúsculas que NÃO continuam o nome do órgão: são o assunto da publicação.
_NAO_CONTINUA_O_TITULO = re.compile(
    r"^(?:AVISO|ATO\b|EXTRATO|EDITAL|PORTARIA|DECRETO|ERRATA|RETIFICA|RESULTADO|RESOLU|DESPACHO|COORDENA)"
)
# O nome do órgão já está completo quando termina em "- SIGLA" ("... DE PE-FUNDARPE"): a linha
# seguinte em maiúsculas é o assunto, não parte do nome.
_TITULO_COMPLETO = re.compile(r"[-–—]\s*[A-ZÀ-Ú/]{2,12}\s*$")
# Órgão da Fazenda, por PALAVRA inteira ("FISCALIZAÇÃO" da ADAGRO não é "FISCAL").
_ORGAO_DA_FAZENDA = re.compile(r"\bFAZENDA\b|\bFISCAL\b|\bSEFAZ\b|BENEF[ÍI]CIOS\s+FISCAIS")


# ----------------------------------------------------------------------------
# 9. Resultado
# ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Achado:
    """Um ato (ou errata, ou republicação sem ato) reconhecido no texto."""

    especie: str  # "Decreto" | "Edital" | "Portaria" | "Despacho" | "Errata" | "Republicação"
    numero: str | None  # sem separador de milhar ("60929"); None = sem número no cabeçalho
    ano: str | None
    orgao: str | None  # "DBF", "SF", "SEE/SEGP"; None = o cabeçalho não traz órgão
    tipo: str | None  # None = nenhum tipo conhecido casou ("a confirmar")
    data_do_ato: str | None  # AAAA-MM-DD
    posicao: int  # início do cabeçalho no texto
    fim: int  # fim do trecho do ato (próximo marcador de ato)
    trecho: str  # começo do ato, em uma linha
    sefaz: bool | None = None  # no escopo SEFAZ/DBF? None = não se aplica ou a confirmar
    republicacao: str = ""  # "" | "sim" (logo após o fecho / antes do cabeçalho) | "provavel"
    destino: str | None = None  # errata: "decreto" | "edital" | "portaria" | "outro"
    # Errata: o ato que ela corrige. Edital e despacho: o edital de que tiram o efeito
    # ("Edital DBF 142/2022", `ANULACAO_DE_EDITAL`), quando há.
    ato_referido: str | None = None  # "Decreto 61.560", "Despacho", "?"
    ref_numero: str | None = None  # número do ato referido, sem milhar
    ref_ano: str | None = None  # ano do ato referido, quando consta
    ref_orgao: str | None = None  # órgão do ato referido ("DPC"), quando consta
    pagina: int | None = None  # base 1, se `inicios_de_pagina` foi passado
    # Órgão lido do título em maiúsculas acima do cabeçalho, quando o cabeçalho não o traz.
    # Pista de baixa confiança: só entra em `sefaz`, nunca em `orgao`.
    orgao_do_titulo: str | None = None
    avisos: tuple[str, ...] = field(default=())


def _compactar(texto: str, limite: int = 160) -> str:
    return juntar_linhas(texto)[:limite]


# ----------------------------------------------------------------------------
# 10. Reconhecimento
# ----------------------------------------------------------------------------


def _qualificador(bruto: str, especie: str = "Edital", *, antes_do_numero: bool = True) -> tuple[str | None, str | None]:
    """Separa o texto entre ESPÉCIE e número em (órgão, tipo_do_titulo).

    Edital: "DE CREDENCIAMENTO" -> (None, "CREDENCIAMENTO"); "DBF" -> ("DBF", None).
    Portaria: "DO COMANDO-GERAL" -> ("COMANDO-GERAL", None); "SF" -> ("SF", None)
    (o "DO/DA/DE" só introduz o nome do órgão; a portaria não traz tipo no cabeçalho).
    Edital: "DE ADITAMENTO DBM" -> ("DBM", "ADITAMENTO"), só com `antes_do_numero` (a sigla
    colada no "Nº"; num cabeçalho sem número, a última palavra é só onde o texto foi cortado)."""
    texto = juntar_linhas(bruto)
    if not texto:
        return None, None
    m = re.match(r"(?:DE|DO|DA)\s+(.+)$", texto)
    if m:
        if especie in ("Portaria", "Despacho"):
            return m.group(1), None
        # "DE ADITAMENTO DBM" / "DE CREDENCIAMENTO ... PORTUÁRIA DBM" (2010): a sigla do órgão
        # vem no fim, depois do tipo.
        sigla = _sigla_no_fim(m.group(1)) if antes_do_numero else None
        if sigla and m.group(1) != sigla:
            return sigla, m.group(1)[: -len(sigla)].rstrip(" -–—")
        return None, m.group(1)
    if especie == "Edital" and _classificar(TIPOS_EDITAL, texto, inicio=True):
        # "EDITAL CREDENCIAMENTO DO CRÉDITO PRESUMIDO / AÇOS PLANOS Nº 001/2010": é o tipo, sem "DE".
        return (_sigla_no_fim(texto) if antes_do_numero else None), texto
    return texto, None


# Sigla de órgão: 2 a 5 letras maiúsculas sem acento ("DBF", "DPC", "SF", "SEE/SEGP"). As
# preposições e os tributos ("EDITAL DE INTIMAÇÃO ICD Nº 4/2018", "... IPVA Nº 001/2020") não
# contam; palavras maiores ("PLANOS", "EDITAL") também não.
_SIGLA_NO_FIM = re.compile(r"(?:^|[\s(-])([A-Z]{2,5}(?:/[A-Z]{2,5})*)\s*$")
_NAO_E_SIGLA = frozenset({
    "DE", "DO", "DA", "DOS", "DAS", "NO", "NA", "NOS", "NAS", "AO", "AOS", "EM", "E", "OU",
    "PARA", "POR", "PELO", "PELA", "COM", "SEM", "QUE", "LEI",
    "ICMS", "IPVA", "ICD", "ITCMD", "ISS", "TAXA",
})


def _sigla_no_fim(texto: str) -> str | None:
    """Sigla de órgão no fim do texto ("... PORTUÁRIA DBM" -> "DBM"), ou None."""
    m = _SIGLA_NO_FIM.search(texto.strip())
    return m.group(1) if m and m.group(1) not in _NAO_E_SIGLA else None


_NUMERO_DE_PROCESSO = re.compile(r"\bPROC(?:ESSO|\.)")


def _cabecalho_edital_em_linhas(texto: str, posicao: int) -> re.Match[str] | None:
    """`CABECALHO_EDITAL_EM_LINHAS` em `posicao`, só se o título até o número estiver todo em
    maiúsculas (um parágrafo do corpo, com minúsculas, nunca vira parte do cabeçalho)."""
    m = CABECALHO_EDITAL_EM_LINHAS.match(texto, posicao)
    if not m or any(c.islower() for c in m["qualificador"]):
        return None
    if not m["qualificador"].split("\n", 1)[0].strip() or _NUMERO_DE_PROCESSO.search(m["qualificador"]):
        # "EDITAL" sozinho na linha, ou "PROCESSO SEI Nº 2300000212..." / "PROC. Nº 037.2017" antes
        # do número: o número é de outra coisa.
        return None
    return m


def cabecalhos_de_edital_em_linhas(texto: str) -> list[re.Match[str]]:
    """Os cabeçalhos de edital quebrados em linhas (`CABECALHO_EDITAL_EM_LINHAS`) que passam
    nas mesmas regras do catálogo e que `CABECALHO_EDITAL` não reconhece no mesmo ponto. Serve
    ao separador e ao identificador (`Especie.cabecalhos_em_linhas`)."""
    achados = []
    for inicio in INICIO_EDITAL.finditer(texto):
        if CABECALHO_EDITAL.match(texto, inicio.start()):
            continue
        m = _cabecalho_edital_em_linhas(texto, inicio.start())
        if m:
            achados.append(m)
    return achados


def numero_e_ano_do_cabecalho(cabecalho: re.Match[str]) -> tuple[str, str | None]:
    """Número (sem separador de milhar; código composto fica como está) e ano (do grupo "ano"
    ou do código composto "4050.2025.0021.SES") de um cabeçalho de qualquer espécie."""
    bruto = cabecalho["numero"]
    grupos = cabecalho.groupdict()
    return _numero_sem_milhar(bruto), grupos.get("ano") or _ano_do_composto(bruto)


# Número com o ano colado, sem a barra: "DBM Nº 0872011" é o Edital 087/2011 (caderno de
# 30/09/2011; o seguinte, no mesmo caderno, saiu certo: "DBM Nº 88/2011"). Só vale com o
# número de 3 ou 4 dígitos, com zeros à esquerda como o Diário escreve ("087", "0004"), e com
# o ano igual ao da data do próprio ato ("Recife, 29 de SETEMBRO de 2011").
_NUMERO_COM_ANO_COLADO = re.compile(r"(?P<numero>\d{3,4})(?P<ano>(?:19|20)\d{2})")


def ano_colado_ao_numero(numero: str, ano_da_data: str | None) -> tuple[str, str] | None:
    """(número, ano) de um número com o ano colado ("0872011" com o ato datado de 2011 ->
    ("087", "2011")), ou None se o número não for assim."""
    casamento = _NUMERO_COM_ANO_COLADO.fullmatch(numero)
    if casamento is None or ano_da_data is None or casamento["ano"] != ano_da_data:
        return None
    return casamento["numero"], casamento["ano"]


def ano_colado_no_cabecalho(cabecalho: re.Match[str]) -> tuple[str, str] | None:
    """`ano_colado_ao_numero` para um cabeçalho sem ano, com a data do "Recife, <data>" que
    fecha o ato (procurada no texto depois do cabeçalho)."""
    numero = _numero_sem_milhar(cabecalho["numero"])
    data = _data_do_fecho(cabecalho.string, cabecalho.end(), len(cabecalho.string))
    return ano_colado_ao_numero(numero, data[:4] if data else None)


def titulo_do_cabecalho(cabecalho: re.Match[str], especie: str) -> str | None:
    """O título que o cabeçalho do edital traz antes do número ("EDITAL DE CREDENCIAMENTO DE
    ESTÍMULO À ATIVIDADE PORTUÁRIA / DBM Nº 054/2010" -> "CREDENCIAMENTO DE ESTÍMULO À
    ATIVIDADE PORTUÁRIA"), de onde sai o tipo quando o texto depois do cabeçalho não o traz."""
    qualificador = cabecalho.groupdict().get("qualificador")
    if not qualificador:
        return None
    _, titulo = _qualificador(qualificador, especie)
    return titulo


def orgao_do_cabecalho(cabecalho: re.Match[str], especie: str) -> str | None:
    """Sigla ou nome do órgão no cabeçalho de edital ou portaria (grupo "qualificador"):
    "EDITAL DBF Nº 017/2026" -> "DBF"; "EDITAL DE INTIMAÇÃO Nº 5/2026" -> None."""
    qualificador = cabecalho.groupdict().get("qualificador")
    if not qualificador:
        return None
    orgao, _ = _qualificador(qualificador, especie)
    return orgao.upper() if orgao else None


def _so_ate_o_numero(resto_da_linha: str) -> str:
    """Do que vem depois de PORTARIA/EDITAL numa linha sem número, só as palavras
    do órgão ou do tipo: para na primeira palavra com dígito ou na data
    ("SEE/SEGP DE 20 DE OUTUBRO ..." -> "SEE/SEGP"; "DE CONVOCAÇÃO" fica inteiro)."""
    palavras = resto_da_linha.split()
    saida: list[str] = []
    for indice, palavra in enumerate(palavras):
        if any(c.isdigit() for c in palavra):
            break
        if palavra in ("DE", "DO", "DA") and indice > 0 and any(
            c.isdigit() for c in "".join(palavras[indice + 1 : indice + 2])
        ):
            break
        saida.append(palavra)
    return " ".join(saida[:8])


def _ano_do_composto(numero: str) -> str | None:
    partes = numero.split(".")
    return partes[1] if len(partes) >= 3 and re.fullmatch(r"\d{4}", partes[1]) else None


def _numero_sem_milhar(numero: str) -> str:
    """'60.929' -> '60929', mas código composto ('4050.2025.0021.SES') fica como está."""
    return numero if re.search(r"[A-Z]", numero) else numero.replace(".", "")


def _linha_anterior(texto: str, posicao: int) -> str:
    """Última linha não vazia antes de `posicao` (sem espaços nas pontas)."""
    for linha in reversed(texto[:posicao].splitlines()):
        if linha.strip():
            return linha.strip()
    return ""


def _e_maiuscula(linha: str) -> bool:
    """Linha em maiúsculas (sem nenhuma letra minúscula) e com pelo menos 3 letras."""
    return sum(c.isalpha() for c in linha) >= 3 and not any(c.islower() for c in linha)


def titulo_da_secao(texto: str, posicao: int, max_linhas: int | None = _LINHAS_PARA_TRAS_DO_TITULO) -> str | None:
    """Título de órgão em MAIÚSCULAS nas últimas linhas antes de `posicao` (o mais próximo),
    com as linhas seguintes que continuam o nome (títulos quebrados em 2 ou 3 linhas)."""
    linhas = [l.strip() for l in texto[:posicao].splitlines()[-(max_linhas or 10**6) * 8 :] if l.strip()]
    if max_linhas is not None:
        linhas = linhas[-max_linhas:]
    for i in range(len(linhas) - 1, -1, -1):
        if _e_maiuscula(linhas[i]) and _INICIO_DE_TITULO.match(linhas[i]):
            grupo = [linhas[i]]
            for seguinte in linhas[i + 1 :]:
                if _TITULO_COMPLETO.search(" ".join(grupo)):
                    break
                if not _e_maiuscula(seguinte) or _NAO_CONTINUA_O_TITULO.match(seguinte):
                    break
                grupo.append(seguinte)
            return juntar_linhas(" ".join(grupo))
    return None


def _sefaz_pelo_titulo(titulo: str, orgaos_sefaz: frozenset[str]) -> bool | None:
    """Escopo a partir do TÍTULO da seção: True se ele traz a sigla do escopo; False se é outro
    órgão (ou um da Fazenda que a demanda exclui); None se é da Fazenda, mas não da DBF."""
    siglas = set(re.findall(r"[A-ZÀ-Ú0-9]+", titulo))
    if siglas & orgaos_sefaz:
        return True
    if siglas & ORGAOS_FORA_DA_DEMANDA:
        return False
    return None if _ORGAO_DA_FAZENDA.search(titulo) else False


def _parece_citacao(texto: str, posicao: int) -> bool:
    anterior = _linha_anterior(texto, posicao)
    return bool(anterior) and bool(_CONTINUA_FRASE.search(anterior)) and not anterior.isupper()


def _titulo_do_edital(texto: str, fim_cabecalho: int, qualificador_tipo: str | None) -> str:
    if qualificador_tipo:
        return qualificador_tipo
    for linha in texto[fim_cabecalho : fim_cabecalho + 400].splitlines():
        if linha.strip():
            return linha.strip()
    return ""


def _classificar(tipos: tuple[tuple[str, re.Pattern[str], str], ...], texto: str, *, inicio: bool) -> str | None:
    for nome, padrao, _ in tipos:
        achou = padrao.match(texto) if inicio else padrao.search(texto)
        if achou:
            return nome
    return None


def _primeiro_tipo(tipos: tuple[tuple[str, re.Pattern[str], str], ...], janela: str) -> str | None:
    """O tipo cujo padrão aparece primeiro na janela (verbo operativo de portaria e despacho)."""
    melhor: tuple[int, str] | None = None
    for nome, padrao, _ in tipos:
        achou = padrao.search(janela)
        if achou and (melhor is None or achou.start() < melhor[0]):
            melhor = (achou.start(), nome)
    return melhor[1] if melhor else None


def tipo_do_despacho(texto: str, fim_cabecalho: int = 0) -> str | None:
    """Tipo do despacho pelo primeiro verbo operativo depois do cabeçalho (`TIPOS_DESPACHO`)."""
    return _primeiro_tipo(TIPOS_DESPACHO, texto[fim_cabecalho : fim_cabecalho + _JANELA_TIPO_DESPACHO])


def _tipo_da_portaria(texto: str, fim_cabecalho: int) -> str | None:
    janela = texto[fim_cabecalho : fim_cabecalho + _JANELA_TIPO_PORTARIA]
    resolve = _RESOLVE.search(janela)
    if resolve:
        janela = janela[resolve.end() :]
    return _primeiro_tipo(TIPOS_PORTARIA, janela)


def _tipo_do_decreto(texto: str, fim_cabecalho: int) -> str | None:
    resto = texto[fim_cabecalho:]
    abertura = ABERTURA_DO_CORPO_DECRETO.search(resto, 0, 1500)
    ementa = resto[: abertura.start()] if abertura else resto[:600]
    ementa = juntar_linhas(ementa).lstrip(" .")
    return _classificar(tuple(TIPOS_DECRETO), ementa, inicio=True)


def _data_do_fecho(texto: str, inicio: int, fim: int) -> str | None:
    m = _DATA_DO_FECHO.search(texto, inicio, min(fim, inicio + _LIMITE_DATA_DO_FECHO))
    return data_no_texto(m.group("data")) if m else None


def _fim_da_linha(texto: str, posicao: int) -> int:
    fim = texto.find("\n", posicao)
    return len(texto) if fim == -1 else fim


@dataclass(frozen=True)
class AtoReferido:
    """O ato que uma errata corrige, lido do começo dela."""

    especie: str | None  # "Decreto", "Despacho"... None = nenhuma espécie conhecida
    numero_texto: str | None  # como está escrito: "61.560", "010/2026"
    numero: str | None  # sem milhar e sem ano: "61560", "010"
    ano: str | None
    destino: str  # "decreto" | "edital" | "portaria" | "outro"
    orgao: str | None = None  # sigla logo antes do "nº" ("Edital DPC nº 014/2020" -> "DPC")

    @property
    def rotulo(self) -> str:
        """"Decreto 61.560", "Despacho" (sem número) ou "?" (nenhuma espécie)."""
        if not self.especie:
            return "?"
        if not self.numero_texto:
            return self.especie
        return f"{self.especie} {self.numero_texto.rstrip('.,;-')}"


# Entre a espécie e o "nº", um destes diz que o número é de outro ato (o processo, a licitação).
_NUMERO_DE_OUTRO_ATO = re.compile(
    r"\b(?:PROCESSOS?|PROC\.|LICITAT[ÓO]RIO|LICITA[ÇC][ÃA]O|CONCORR[ÊE]NCIA|PREG[ÃA]O|TOMADA\s+DE\s+PRE[ÇC]OS"
    r"|CONVITE|CONTRATO|LEIL[ÃA]O)\b",
    re.IGNORECASE,
)


def ato_referido_da_errata(trecho: str) -> AtoReferido:
    """Lê, do começo da errata, qual ato ela corrige: espécie, número e ano."""
    resto = re.sub(r"^\s*errata\b", "", juntar_linhas(trecho), flags=re.IGNORECASE)
    achado = ATO_REFERIDO.search(resto)
    if not achado:
        return AtoReferido(None, None, None, None, "outro")
    especie = achado.group(1)
    especie = especie[0].upper() + especie[1:].lower()
    orgao = None
    if achado.group(2):  # entre a espécie e o "nº": "Edital DPC nº" -> "DPC"
        meio = re.sub(rf"{_ORDINAL}\s*$", "", resto[achado.end(1) : achado.start(2)].rstrip())
        orgao = _sigla_no_fim(meio)
    numero_texto = achado.group(2).rstrip(".,;-") if achado.group(2) else None
    if numero_texto and _NUMERO_DE_OUTRO_ATO.search(resto[achado.end(1) : achado.start(2)]):
        # "ERRATA DE EDITAL / PROCESSO LICITATÓRIO Nº 016/2011": o número é o da licitação, não o
        # do edital (a errata da CEHAB de 19/10/2011 virava "Edital 016-2011 Errata").
        numero_texto = None
    numero = ano = None
    if numero_texto:
        pedacos = numero_texto.split("/")
        numero = _numero_sem_milhar(pedacos[0])
        if len(pedacos) > 1 and re.fullmatch(r"\d{4}", pedacos[1]):
            ano = pedacos[1]
        else:
            data = data_no_texto(resto[achado.end() : achado.end() + 80])
            ano = data[:4] if data else None
    return AtoReferido(
        especie, numero_texto, numero, ano, DESTINOS_ERRATA.get(especie.casefold(), "outro"), orgao
    )


def edital_anulado(texto: str, inicio: int = 0, fim: int | None = None) -> AtoReferido | None:
    """O edital de que o ato tira o efeito ("torna sem efeito o Edital DBF nº 142/2022" ->
    Edital DBF 142/2022), procurado em `texto[inicio:fim]`, até `_JANELA_DA_ANULACAO`
    caracteres; None se o ato não anula edital nenhum."""
    limite = inicio + _JANELA_DA_ANULACAO if fim is None else min(fim, inicio + _JANELA_DA_ANULACAO)
    achado = ANULACAO_DE_EDITAL.search(texto, inicio, limite)
    if achado is None:
        return None
    orgao = _sigla_no_fim(juntar_linhas(achado["qualificador"]))
    numero_texto = juntar_linhas(achado["numero"] + (f"/{achado['ano']}" if achado["ano"] else ""))
    rotulo_do_numero = f"{orgao} {numero_texto}" if orgao else numero_texto
    return AtoReferido(
        "Edital", rotulo_do_numero, _numero_sem_milhar(achado["numero"]),
        achado["ano"] or _ano_do_composto(achado["numero"]), "edital", orgao,
    )


def anula_edital(texto: str) -> bool:
    """O ato (do cabeçalho em diante) tira o efeito de um edital? Usado no escopo do edital e
    do despacho da DBF, que entram mesmo sem citar programa (`Especie.entra_sem_programa`)."""
    return edital_anulado(texto) is not None


def _e_linha_de_assinatura(linha: str) -> bool:
    limpa = linha.strip()
    if not limpa:
        return True
    return (
        len(limpa) <= 90
        and not any(c.isdigit() for c in limpa)
        and not limpa.endswith(_PONTUACAO_FINAL)
        and limpa[0].isupper()
        and len(limpa.split()) <= _MAX_PALAVRAS_ASSINATURA
    )


def _logo_apos_o_fecho(texto: str, inicio_do_ato: int, marcador: int, especie: str) -> bool:
    """Entre o fecho do ato e o marcador só há assinaturas/linhas em branco?"""
    fecho = _FECHO_POR_ESPECIE[especie]
    linhas = texto[inicio_do_ato:marcador].splitlines()
    for linha in reversed(linhas):
        if not linha.strip():
            continue
        if _e_linha_de_assinatura(linha) and not fecho.search(linha):
            continue
        return bool(fecho.search(linha))
    return False


def _e_rodape(texto: str, posicao: int) -> bool:
    """O marcador é um rodapé do ato anterior? "(REPUBLICADO POR HAVER SAÍDO ...)" entre
    parênteses, ou "Republicada por haver inconsistência ..." no começo da linha."""
    inicio = texto.rfind("\n", 0, posicao) + 1
    linha = texto[inicio : _fim_da_linha(texto, posicao)].strip()
    return linha.startswith("(") or linha.lower().startswith("republicad")


def _ato_logo_depois(texto: str, posicao: int, por_posicao: dict[int, int]) -> int | None:
    """Índice do ato cujo cabeçalho é a primeira linha não vazia depois da linha de
    `posicao` (até 3 linhas), ou None."""
    cursor = _fim_da_linha(texto, posicao) + 1
    for _ in range(3):
        if cursor >= len(texto):
            return None
        fim_linha = _fim_da_linha(texto, cursor)
        linha = texto[cursor:fim_linha]
        if linha.strip():
            return por_posicao.get(cursor + len(linha) - len(linha.lstrip()))
        cursor = fim_linha + 1
    return None


def _ligar_republicacoes(
    texto: str, atos: list[Achado], pagina_de
) -> tuple[list[Achado], list[Achado]]:
    """Liga cada marcador de republicação ao ato certo.

    DEPOIS do fecho: o rodapé "(REPUBLICADO ...)" vem depois das assinaturas do
    ato (decretos e portarias). ANTES do cabeçalho: "AVISO DE ABERTURA - 2ª
    REPUBLICAÇÃO DE EDITAL" logo acima de "EDITAL DE CREDENCIAMENTO ...". Marcador
    que cai fora do trecho de qualquer ato (lista de atos de outra espécie,
    tabela, resolução) volta como Achado "Republicação", com aviso.
    """
    estado: dict[int, str] = {}  # índice do ato -> "sim" | "provavel"
    orfaos: list[Achado] = []
    inicios = [a.posicao for a in atos]
    por_posicao = {posicao: i for i, posicao in enumerate(inicios)}
    for m in REPUBLICACAO_MARCADOR.finditer(texto):
        alvo: int | None = None
        grau = "provavel"
        if not _e_rodape(texto, m.start()):
            alvo = _ato_logo_depois(texto, m.start(), por_posicao)
            if alvo is not None:
                grau = "sim"
        if alvo is None:
            indice = bisect.bisect_right(inicios, m.start()) - 1
            if indice >= 0 and atos[indice].posicao <= m.start() < atos[indice].fim:
                alvo = indice
                # Só até o começo da linha do marcador: o "(" que o abre não é assinatura.
                inicio_da_linha = texto.rfind("\n", 0, m.start()) + 1
                if _logo_apos_o_fecho(texto, atos[indice].posicao, inicio_da_linha, atos[indice].especie):
                    grau = "sim"
        if alvo is None:
            orfaos.append(
                Achado(
                    "Republicação", None, None, None, None, None, m.start(), m.end(),
                    _compactar(texto[max(0, m.start() - 60) : m.end() + 60]),
                    pagina=pagina_de(m.start()),
                    avisos=("marcador de republicação sem decreto, edital ou portaria associado",),
                )
            )
        elif estado.get(alvo) != "sim":
            estado[alvo] = grau
    ligados = [_com(a, republicacao=estado[i]) if i in estado else a for i, a in enumerate(atos)]
    return ligados, orfaos


_SOBRA_MAXIMA_NO_BLOCO = 300  # caracteres entre dois atos do mesmo bloco (citação quebrada etc.)


def _herdar_titulo_do_bloco(texto: str, atos: list[Achado]) -> list[Achado]:
    """Atos em sequência no mesmo bloco ("PORTARIA Nº 1579 ... PORTARIA Nº 1580 ...") só têm o
    título de órgão acima do primeiro, às vezes a dezenas de linhas. Para um edital/portaria sem
    órgão e sem título nas 8 linhas acima:
      1. procura o título em TODO o trecho desde o cabeçalho do ato anterior (o título do bloco
         novo fica no fim do trecho do ato anterior);
      2. se não houver, herda o título do ato anterior, quando este é edital/portaria e entre os
         dois só sobra texto curto (citação quebrada, por exemplo). A herança encadeia.
    Decisão do responsável pelo projeto (04/11/2026): o título vale para os atos seguintes do
    mesmo bloco, mesmo com o risco de atribuir o órgão errado (fica sempre um aviso)."""
    saida: list[Achado] = []
    for atual in atos:
        anterior = saida[-1] if saida else None
        if (
            anterior is not None
            and atual.especie in ("Edital", "Portaria", "Despacho")
            and atual.orgao is None
            and atual.orgao_do_titulo is None
        ):
            orgaos = ORGAOS_PORTARIA_SEFAZ if atual.especie == "Portaria" else ORGAOS_EDITAL_SEFAZ
            inicio = _fim_da_linha(texto, anterior.posicao)
            titulo = titulo_da_secao(texto[inicio : atual.posicao], atual.posicao - inicio, max_linhas=None)
            origem = "lido do título da seção acima, no fim do trecho do ato anterior"
            if titulo is None and (
                anterior.especie in ("Edital", "Portaria", "Despacho")
                and anterior.orgao_do_titulo is not None
                and len(texto[anterior.fim : atual.posicao].strip()) <= _SOBRA_MAXIMA_NO_BLOCO
            ):
                titulo, origem = anterior.orgao_do_titulo, "herdado do título do ato anterior do mesmo bloco"
            if titulo:
                titulo = titulo[:80]
                avisos = tuple(
                    f"órgão não consta no cabeçalho; {origem}: {titulo!r}"
                    if a.startswith("órgão não consta no cabeçalho") else a
                    for a in atual.avisos
                )
                atual = _com(atual, orgao_do_titulo=titulo, sefaz=_sefaz_pelo_titulo(titulo, orgaos), avisos=avisos)
        saida.append(atual)
    return saida


_JANELA_DA_ERRATA = 300  # caracteres do começo da errata em que se lê o ato referido


def _absorver_cabecalho_corrigido(atos: list[Achado], erratas: list[Achado]) -> tuple[list[Achado], list[Achado]]:
    """A errata que repete o cabeçalho do ato corrigido ("ERRATA" / "EDITAL DBF Nº 016/2020" /
    "Onde se lê: ...") não é um ato novo: o cabeçalho é absorvido pela errata, que passa a ir
    até o fim do trecho dele. Vale quando o cabeçalho fica no começo da errata (a mesma janela
    em que se lê o ato referido) e é da mesma espécie, número e ano do ato referido."""
    absorvidos: set[int] = set()
    saida_erratas = []
    for errata in erratas:
        for i, ato in enumerate(atos):
            if (
                i not in absorvidos
                and errata.posicao < ato.posicao < errata.posicao + _JANELA_DA_ERRATA
                and ato.especie.casefold() == errata.destino
                and ato.numero is not None
                and (ato.numero.lstrip("0") or "0") == ((errata.ref_numero or "").lstrip("0") or "0")
                and (errata.ref_ano is None or ato.ano is None or errata.ref_ano == ato.ano)
            ):
                absorvidos.add(i)
                errata = _com(
                    errata, fim=max(errata.fim, ato.fim),
                    ref_orgao=errata.ref_orgao or ato.orgao, ref_ano=errata.ref_ano or ato.ano,
                )
                break
        saida_erratas.append(errata)
    return [a for i, a in enumerate(atos) if i not in absorvidos], saida_erratas


def _com(achado: Achado, **mudancas) -> Achado:
    return Achado(**{**achado.__dict__, **mudancas})


def identificar(texto: str, inicios_de_pagina: list[int] | None = None) -> list[Achado]:
    """Reconhece decretos, editais, portarias, despachos, erratas e republicações no texto de um
    caderno. Devolve os achados na ordem em que aparecem.

    `inicios_de_pagina` (opcional): posição, no texto limpo, em que cada página
    começa; com ele, cada achado traz a página (base 1).
    """
    texto = limpar_texto(texto)
    inicios = inicios_de_pagina or [0]

    def pagina_de(posicao: int) -> int:
        return max(1, bisect.bisect_right(inicios, posicao))

    marcadores = [m.start() for m in MARCADOR_DE_ATO.finditer(texto)]

    def fim_do_trecho(posicao: int) -> int:
        i = bisect.bisect_right(marcadores, posicao)
        return marcadores[i] if i < len(marcadores) else len(texto)

    atos: list[Achado] = []

    # --- Decreto: cabeçalho exato, no início da linha
    for m in CABECALHO_DECRETO.finditer(texto):
        inicio_da_linha = texto.rfind("\n", 0, m.start()) + 1
        if texto[inicio_da_linha : m.start()].strip():
            continue  # no meio da linha: citação
        avisos = []
        if not ABERTURA_DO_CORPO_DECRETO.search(texto, m.end(), m.end() + 1500):
            avisos.append("sem a abertura do corpo do decreto após o cabeçalho (citação?)")
        atos.append(
            Achado(
                "Decreto", _numero_sem_milhar(m["numero"]), m["ano"], None,
                _tipo_do_decreto(texto, m.end()), data_no_texto(m.group(0)),
                m.start(), fim_do_trecho(inicio_da_linha + 1),
                _compactar(texto[m.start() : m.start() + 200]),
                pagina=pagina_de(m.start()), avisos=tuple(avisos),
            )
        )

    for inicio in INICIO_DECRETO.finditer(texto):
        posicao = inicio.end() - len("DECRETO")
        if any(a.posicao == posicao for a in atos):
            continue  # já reconhecido pelo cabeçalho completo
        atos.append(
            Achado(
                "Decreto", None, None, None, None, None, posicao, fim_do_trecho(posicao + 1),
                _compactar(texto[posicao : posicao + 200]), pagina=pagina_de(posicao),
                avisos=(
                    "cabeçalho de decreto sem o formato completo "
                    "('DECRETO Nº <número>, DE <dia> DE <mês> DE <ano>')",
                ),
            )
        )

    # --- Edital, Portaria e Despacho: o início da linha reconhece o ato; o cabeçalho completo
    #     (com número) dá os detalhes. Sem número, o achado sai com aviso. No despacho só o
    #     cabeçalho com número conta (ver CABECALHO_DESPACHO): ele é o próprio início.
    for especie, inicio_re, cabecalho_re, orgaos_sefaz in (
        ("Edital", INICIO_EDITAL, CABECALHO_EDITAL, ORGAOS_EDITAL_SEFAZ),
        ("Portaria", INICIO_PORTARIA, CABECALHO_PORTARIA, ORGAOS_PORTARIA_SEFAZ),
        ("Despacho", CABECALHO_DESPACHO, CABECALHO_DESPACHO, ORGAOS_DESPACHO_SEFAZ),
    ):
        for inicio in inicio_re.finditer(texto):
            posicao = inicio.start()
            while texto[posicao] in " \t":
                posicao += 1
            completo = cabecalho_re.match(texto, inicio.start())
            if completo is None and especie == "Edital":
                completo = _cabecalho_edital_em_linhas(texto, inicio.start())
            avisos: list[str] = []
            fim_cabecalho = completo.end() if completo else inicio.end()
            if completo:
                numero = _numero_sem_milhar(completo["numero"])
                ano = completo["ano"] or _ano_do_composto(completo["numero"])
                orgao, tipo_do_titulo = _qualificador(completo["qualificador"], especie)
            else:
                numero, ano = None, None
                avisos.append(f"cabeçalho de {especie.lower()} sem número identificável")
                resto_da_linha = texto[inicio.end() : _fim_da_linha(texto, inicio.end())]
                orgao, tipo_do_titulo = _qualificador(_so_ate_o_numero(resto_da_linha), especie, antes_do_numero=False)
            linha_fim = _fim_da_linha(texto, fim_cabecalho)
            fim = fim_do_trecho(posicao + 1)
            data = data_no_texto(texto[fim_cabecalho:linha_fim])
            if data is None:
                data = _data_do_fecho(texto, fim_cabecalho, fim)
                if data:
                    avisos.append("data lida da linha 'Recife, <data>' do fecho (o cabeçalho não traz data)")
            if completo and ano is None and data and (colado := ano_colado_ao_numero(numero, data[:4])):
                numero, ano = colado
                avisos.append(f"número {completo['numero']!r} lido como {numero}/{ano} (ano colado ao número)")
            if ano is None and data:
                ano = data[:4]
            if orgao == "ADMINISTRATIVA":
                # "PORTARIA ADMINISTRATIVA nº 56 / 2026 - CBMPE - DGP - DA": o órgão é a sigla depois do ano.
                sigla = re.match(r"[\s/\d]*-\s*([A-Z]{2,})", texto[fim_cabecalho:linha_fim])
                orgao = sigla.group(1) if sigla else orgao
            if _parece_citacao(texto, posicao):
                avisos.append("possível citação quebrada em duas linhas (a linha anterior termina no meio de uma frase)")
            if especie == "Edital":
                titulo = _titulo_do_edital(texto, fim_cabecalho, tipo_do_titulo)
                tipo = _classificar(TIPOS_EDITAL, titulo, inicio=True)
            elif especie == "Despacho":
                tipo = tipo_do_despacho(texto, fim_cabecalho)
            else:
                tipo = _tipo_da_portaria(texto, fim_cabecalho)
            anulado = edital_anulado(texto, fim_cabecalho, fim) if especie in ("Edital", "Despacho") else None
            orgao_norm = orgao.upper() if orgao else None
            sefaz = (orgao_norm in orgaos_sefaz) if orgao_norm else None
            orgao_do_titulo = None
            if orgao_norm is None:
                titulo = titulo_da_secao(texto, posicao)
                if titulo:
                    orgao_do_titulo = titulo[:80]
                    sefaz = _sefaz_pelo_titulo(titulo, orgaos_sefaz)
                avisos.append(
                    "órgão não consta no cabeçalho"
                    + (f"; lido do título da seção acima: {orgao_do_titulo!r}" if titulo else "")
                )
            atos.append(
                Achado(
                    especie, numero, ano, orgao_norm, tipo, data, posicao, fim,
                    _compactar(texto[posicao : posicao + 200]),
                    sefaz=sefaz, pagina=pagina_de(posicao), orgao_do_titulo=orgao_do_titulo,
                    ato_referido=anulado.rotulo if anulado else None,
                    ref_numero=anulado.numero if anulado else None,
                    ref_ano=anulado.ano if anulado else None,
                    ref_orgao=anulado.orgao if anulado else None,
                    avisos=tuple(avisos),
                )
            )

    atos.sort(key=lambda a: a.posicao)
    atos = _herdar_titulo_do_bloco(texto, atos)
    atos, orfaos = _ligar_republicacoes(texto, atos, pagina_de)

    # --- Errata
    erratas: list[Achado] = []
    for m in ERRATA_LINHA.finditer(texto):
        posicao = m.start()
        while texto[posicao] in " \t":
            posicao += 1
        referido = ato_referido_da_errata(texto[posicao : posicao + 300])
        avisos = []
        if referido.especie is None:
            avisos.append("ato referido não identificado (nenhuma espécie conhecida no começo da errata)")
        erratas.append(
            Achado(
                "Errata", None, None, None, None, None, posicao, fim_do_trecho(posicao + 1),
                _compactar(texto[posicao : posicao + 200]),
                destino=referido.destino, ato_referido=referido.rotulo,
                ref_numero=referido.numero, ref_ano=referido.ano, ref_orgao=referido.orgao,
                pagina=pagina_de(posicao), avisos=tuple(avisos),
            )
        )
    atos, erratas = _absorver_cabecalho_corrigido(atos, erratas)

    achados = atos + erratas + orfaos
    achados.sort(key=lambda a: a.posicao)
    return achados
