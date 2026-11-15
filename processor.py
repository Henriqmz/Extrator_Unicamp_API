import re
import os
import time
from typing import Optional, List
import fitz
from models import *
from extractor import encontrar_labels_alternativas, map_image, linhas_por_coluna, analisar_layout_pagina, IMG_REL_PREFIX, validar_e_abrir_pdf

try:
    from google import genai
    from google.genai import types
    HAS_GEMINI = True
except ImportError:
    HAS_GEMINI = False

# Constantes globais do módulo
TAMANHO_LOTE_IA = 20
INTERVALO_MIN_RPM = 4.5

TAG_BLACKLIST = {
    "unicamp", "fuvest", "enem", "vestibular", "prova", "questão", "questao", "questoes", "questões",
    "matemática", "matematica", "física", "fisica", "química", "quimica", "biologia", "história", "historia",
    "geografia", "português", "portugues", "literatura", "inglês", "ingles", "filosofia", "sociologia", 
    "espanhol", "humanas", "exatas", "ciências", "ciencias", "ciências da natureza", "ciências humanas",
    "geral", "materia", "disciplina", "desconhecida", "desconhecido"
}

def formatar_tempo(segundos):
    minutos = int(segundos // 60)
    segs = int(segundos % 60)
    if minutos > 0:
        return f"{minutos} min {segs} s"
    return f"{segs} s"

def chave_valida(key: str) -> bool:
    return bool(key and key.strip() and key.strip() != "INSIRA_SUA_CHAVE_GEMINI_AQUI")

def obter_subtopicos_por_materia(materia: str) -> Optional[List[str]]:
    """
    Stub: retorna subtópicos conhecidos para a matéria informada.
    Implementar futuramente com o mapeamento completo matéria -> subtópicos.
    """
    return None

def extrair_textos_comp(texto):
    padroes = [
        r"(?:^|\n)\s*((?:(?:TEXTO|Texto|INSTRU[ÇC][ÕO]ES?|Instru[çc][õo]es?)\s+PARA\s+(?:AS?\s+)?QUEST[ÕO]ES)\s+([\d,\seEaA]+)\.?:?\s*\n)(.*?)(?=(?:QUEST[ÃA]O\s+\d+|(?:TEXTO|Texto|INSTRU[ÇC][ÕO]ES?|Instru[çc][õo]es?)\s+PARA|(?:O\s+)?texto\s+(?:a\s+seguir\s+)?[ée]\s+comum|\Z))",
        r"(?:^|\n)\s*((?:(?:O\s+)?texto\s+(?:a\s+seguir\s+|abaixo\s+)?[ée]\s+comum\s+[àa]s\s+quest[õo]es)\s+([\d,\seEaA]+)\.?:?\s*\n)(.*?)(?=(?:QUEST[ÃA]O\s+\d+|(?:TEXTO|Texto)\s+PARA|\Z))",
        r"(?:^|\n)\s*((?:Texto\s+comum\s+[àa]s\s+quest[õo]es)\s+([\d,\seEaA]+)\.?:?\s*\n)(.*?)(?=(?:QUEST[ÃA]O\s+\d+|Texto\s+comum|\Z))",
        r"(?:^|\n)\s*((?:USE\s+O[S]?\s+TEXTO[S]?\s+.*?\s+PARA\s+(?:RESPONDER\s+[ÀA]S\s+|AS?\s+)?QUEST[ÕO]ES)\s+([\d,\seEaA]+)\.?:?\s*\n)(.*?)(?=(?:QUEST[ÃA]O\s+\d+|USE\s+O[S]?\s+TEXTO[S]?|\Z))",
        r"(?:^|\n)\s*((?:Leia\s+.*?\s+para\s+(?:responder\s+[àa]s\s+|as?\s+)?quest[õo]es)\s+([\d,\seEaA]+)\.?:?\s*\n)(.*?)(?=(?:QUEST[ÃA]O\s+\d+|Leia\s+|\Z))",
        r"(?:^|\n)\s*((?:Leia\s+.*?\s+e\s+responda\s+[àa]s\s+quest[õo]es)\s+([\d,\seEaA]+)\.?:?\s*\n)(.*?)(?=(?:QUEST[ÃA]O\s+\d+|Leia\s+|\Z))",
        r"(?:^|\n)\s*((?:Considere\s+.*?\s+para\s+(?:responder\s+[àa]s\s+|as?\s+)?quest[õo]es)\s+([\d,\seEaA]+)\.?:?\s*\n)(.*?)(?=(?:QUEST[ÃA]O\s+\d+|Considere\s+|\Z))",
        r"(?:^|\n)\s*((?:Para\s+(?:as\s+)?quest[õo]es\s+([\d,\seEaA]+),?\s+(?:leia|considere)[^\n]*\n))(.*?)(?=(?:QUEST[ÃA]O\s+\d+|Para\s+(?:as\s+)?quest[õo]es|\Z))",
        r"(?:^|\n)\s*((?:O\s+texto\s+(?:abaixo|a\s+seguir)\s+ser[áa]\s+utilizado\s+nas\s+quest[õo]es)\s+([\d,\seEaA]+)\.?:?\s*\n)(.*?)(?=(?:QUEST[ÃA]O\s+\d+|O\s+texto|\Z))",
        r"(?:^|\n)\s*((?:PARA\s+QUEST[ÕO]ES\s+([\d,\seEaA]+)\.?:?\s*\n))(.*?)(?=(?:QUEST[ÃA]O\s+\d+|PARA\s+QUEST[ÕO]ES|\Z))"
    ]
    resultados = []
    vistos = set()
    for p in padroes:
        for match in re.finditer(p, texto, re.DOTALL | re.IGNORECASE):
            raw_nums = match.group(2)
            m_rng = re.search(r"(\d+)\s*(?:a|à|A|À)\s*(\d+)", raw_nums)
            if m_rng:
                n1, n2 = int(m_rng.group(1)), int(m_rng.group(2))
                if 0 < n2 - n1 <= 8:
                    numeros = [str(x) for x in range(n1, n2 + 1)]
                else:
                    numeros = re.findall(r"\d+", raw_nums)
            else:
                numeros = re.findall(r"\d+", raw_nums)
            key = tuple(numeros)
            if key in vistos:
                continue
            vistos.add(key)
            conteudo = match.group(3).strip()
            conteudo = re.sub(r"^(?:[A-Z]\s*\n|RASCUNHO\s*\n|\d+\s*\n)+", "", conteudo, flags=re.IGNORECASE).strip()
            conteudo = re.sub(r"\n+(?:RASCUNHO|\d+)\s*$", "", conteudo, flags=re.IGNORECASE).strip()
            imgs = re.findall(r"!\[.*?\]\((.*?)\)", conteudo)
            img_url = imgs[0] if imgs else None
            resultados.append(
                TextoComplementar(
                    metadadosComp=MetadadosComp(codigos_questoes=numeros),
                    conteudoComp=ConteudoComp(enunciado=conteudo, img_url=img_url)
                )
            )
    resultados.sort(key=lambda x: int(x.metadadosComp.codigos_questoes[0]) if x.metadadosComp.codigos_questoes else 0)
    return resultados

def detectar_edital_ano(pdf_path, doc=None, nome_original=None):
    """
    Detecta dinamicamente o edital, o ano e a cor/tipo da prova a partir do nome do arquivo,
    caminho ou do conteúdo textual da primeira página do PDF.
    """
    nome_arquivo = (nome_original or os.path.basename(pdf_path)).lower()
    caminho_completo_lc = os.path.abspath(pdf_path).lower()

    edital = "unicamp"
    for ed in ["enem", "fuvest", "unicamp", "unesp"]:
        if ed in nome_arquivo or ed in caminho_completo_lc:
            edital = ed
            break

    ano = None
    # 1. Procura ano no nome do arquivo (prioridade)
    match_ano = re.search(r"\b(200[6-9]|20[1-9]\d)\b", nome_arquivo)
    if match_ano:
        ano = int(match_ano.group(1))
    else:
        # 2. Procura nos diretórios pais, do mais próximo ao mais distante
        partes_caminho = os.path.abspath(pdf_path).split(os.sep)[:-1]
        for parte in reversed(partes_caminho):
            match_parte = re.search(r"\b(200[6-9]|20[1-9]\d)\b", parte.lower())
            if match_parte:
                ano = int(match_parte.group(1))
                break

    # 3. Procura no texto da capa / primeira página do PDF se não achou ou para confirmação
    doc_aberto_aqui = False
    if doc is None and os.path.exists(pdf_path):
        try:
            doc = fitz.open(pdf_path)
            doc_aberto_aqui = True
        except Exception:
            doc = None

    if doc and len(doc) > 0:
        try:
            texto_capa = doc[0].get_text()
            if len(doc) > 1 and len(texto_capa.strip()) < 80:
                texto_capa += "\n" + doc[1].get_text()

            if ano is None:
                m_capa = re.search(r"vestibular\s+(?:unicamp\s+)?(20\d{2})|unicamp\s+(?:vestibular\s+)?(20\d{2})|conhecimentos\s+gerais[^\n\d]*(20\d{2})", texto_capa, re.IGNORECASE)
                if m_capa:
                    ano = int([g for g in m_capa.groups() if g][0])
                else:
                    m_capa_gen = re.search(r"\b(200[6-9]|20[1-9]\d)\b", texto_capa)
                    if m_capa_gen:
                        ano = int(m_capa_gen.group(1))
        except Exception:
            pass

    # 4. Tipo / Caderno da Prova
    tipo_prova = None
    alvo_tipo = (nome_original or pdf_path).lower()
    if "biologia" in alvo_tipo or "biologica" in alvo_tipo or "saude" in alvo_tipo:
        tipo_prova = "BIOLOGICAS"
    elif "exata" in alvo_tipo or "tecnolo" in alvo_tipo:
        tipo_prova = "EXATAS"
    elif "humana" in alvo_tipo or "artes" in alvo_tipo:
        tipo_prova = "HUMANAS"
    elif "redacao" in alvo_tipo or "portugues" in alvo_tipo or "literatura" in alvo_tipo or "ingles" in alvo_tipo:
        tipo_prova = "REDACAO"
    elif "dia-1" in alvo_tipo or "dia1" in alvo_tipo:
        tipo_prova = "DIA1"
    elif "dia-2" in alvo_tipo or "dia2" in alvo_tipo:
        tipo_prova = "DIA2"
    else:
        for cor in ["azul", "amarelo", "rosa", "verde", "cinza", "branco", "preto", "laranja"]:
            if cor in nome_arquivo:
                tipo_prova = cor.upper()
                break
        else:
            match_triple = re.search(r"\b([a-z])\s*[-]\s*e\s*[-]\s*([a-z])\b", nome_arquivo)
            if match_triple:
                tipo_prova = f"{match_triple.group(1)}-{match_triple.group(2)}".upper()
            else:
                match_letras = re.search(r"\b([a-z])\s*[-_]\s*([a-z])\b", nome_arquivo)
                if match_letras:
                    tipo_prova = f"{match_letras.group(1)}-{match_letras.group(2)}".upper()
                else:
                    match_letras_e = re.search(r"\b([a-z])\s+e\s+([a-z])\b", nome_arquivo)
                    if match_letras_e:
                        tipo_prova = f"{match_letras_e.group(1)}-{match_letras_e.group(2)}".upper()
                    else:
                        match_f1 = re.search(r"f1\d{4}([a-z]{1,2})\b", nome_arquivo)
                        if match_f1:
                            s = match_f1.group(1).upper()
                            tipo_prova = f"{s[0]}-{s[1]}" if len(s) == 2 else s
                        else:
                            match_gen = re.search(r"(?:prova|caderno)-([a-z0-9]+)", nome_arquivo)
                            if match_gen:
                                tipo_prova = match_gen.group(1).upper()
                            elif any(w in nome_arquivo for w in ["dissertativa", "questoes", "provaf1", "fase1", "provafase1"]) and (ano and ano <= 2010):
                                tipo_prova = "DISSERTATIVA"

    # Se tipo_prova não foi detectado no nome, procura no texto da capa
    if not tipo_prova and doc and len(doc) > 0:
        try:
            texto_capa = doc[0].get_text()
            m_tipo_capa = re.search(r"provas?\s+([A-Za-z]\s+e\s+[A-Za-z]|[A-Za-z]-[A-Za-z])", texto_capa, re.IGNORECASE)
            if m_tipo_capa:
                tipo_prova = m_tipo_capa.group(1).replace(" e ", "-").replace(" E ", "-").upper()
            else:
                m_caderno = re.search(r"caderno\s*[:\s]\s*([A-Za-z])\b", texto_capa, re.IGNORECASE)
                if m_caderno:
                    tipo_prova = m_caderno.group(1).upper()
        except Exception:
            pass

    if doc_aberto_aqui and doc:
        try:
            doc.close()
        except Exception:
            pass

    if not tipo_prova:
        tipo_prova = "Q-X"
    if ano is None:
        ano = 2026

    return edital, ano, tipo_prova

def detectar_metadados_gabarito(gabarito_path, doc=None, nome_original=None):
    """
    Detecta dinamicamente o edital, o ano e o tipo do gabarito oficial a partir
    do nome do arquivo, caminho ou do texto interno do documento.
    """
    nome_arquivo = (nome_original or os.path.basename(gabarito_path)).lower()
    caminho_completo_lc = os.path.abspath(gabarito_path).lower()

    edital = "unicamp"
    for ed in ["enem", "fuvest", "unicamp", "unesp"]:
        if ed in nome_arquivo or ed in caminho_completo_lc:
            edital = ed
            break

    ano = None
    match_ano = re.search(r"\b(200[6-9]|20[1-9]\d)\b", nome_arquivo)
    if match_ano:
        ano = int(match_ano.group(1))
    else:
        partes_caminho = os.path.abspath(gabarito_path).split(os.sep)[:-1]
        for parte in reversed(partes_caminho):
            match_parte = re.search(r"\b(200[6-9]|20[1-9]\d)\b", parte.lower())
            if match_parte:
                ano = int(match_parte.group(1))
                break

    doc_aberto_aqui = False
    if doc is None and os.path.exists(gabarito_path):
        try:
            doc = fitz.open(gabarito_path)
            doc_aberto_aqui = True
        except Exception:
            doc = None

    tipo_gabarito = "Desconhecido"
    if doc and len(doc) > 0:
        try:
            texto_p0 = doc[0].get_text()
            if ano is None:
                m_txt = re.search(r"vestibular\s+(?:unicamp\s+)?(20\d{2})|conhecimentos\s+gerais[^\n\d]*(20\d{2})|\b(200[6-9]|20[1-9]\d)\b", texto_p0, re.IGNORECASE)
                if m_txt:
                    ano = int([g for g in m_txt.groups() if g][0])

            tipo_match = re.search(r"PROVAS?\s+([A-Za-z\s\-e]+)", texto_p0, re.IGNORECASE)
            if tipo_match:
                tipo_gabarito = tipo_match.group(1).split("\n")[0].strip()
        except Exception:
            pass

    if doc_aberto_aqui and doc:
        try:
            doc.close()
        except Exception:
            pass

    return edital, ano, tipo_gabarito

def validar_compatibilidade_prova_gabarito(ano_prova, ano_gabarito, edital_prova="unicamp", edital_gabarito="unicamp"):
    """
    Verifica se a prova e o gabarito pertencem ao mesmo ano e mesmo vestibular/edital.
    Lança ValueError se houver incompatibilidade clara.
    """
    if ano_prova and ano_gabarito and ano_prova != ano_gabarito:
        raise ValueError(
            f"Incompatibilidade detectada: a prova é do ano {ano_prova}, mas o gabarito fornecido é do ano {ano_gabarito}."
        )
    if edital_prova and edital_gabarito and edital_prova.lower() != edital_gabarito.lower():
        raise ValueError(
            f"Incompatibilidade detectada: a prova é do edital '{edital_prova}', mas o gabarito é do edital '{edital_gabarito}'."
        )

def extrair_questoes(texto, edital="unicamp", ano=2026, tipo_prova="Q-X"):
    padrao = r"(QUESTÃO\s+(\d+))(.*?)(?=QUESTÃO\s+\d+|\Z)"
    questoes = []

    for match in re.finditer(padrao, texto, re.DOTALL):
        numero = int(match.group(2))
        bloco = match.group(3).strip()
        # Pré-processamento: insere quebra de linha antes de alternativas dispostas horizontalmente ou coladas ao enunciado
        bloco = re.sub(r'([:?.!]|igual\s+a)\s+\b(a)\)\s+', r'\1\n\2) ', bloco, flags=re.IGNORECASE)
        bloco = re.sub(r'[ \t]+\b([b-e])\)\s+', r'\n\1) ', bloco)
        partes = re.split(r"\n\s*([a-e])\)[ \t]*", bloco)
        enunciado = partes[0].strip()

        alt_dict = {partes[i].lower(): AlternativaItem(texto=partes[i+1].strip()) for i in range(1, len(partes) - 1, 2)}

        # Higienização da última alternativa (removendo textos complementares e notas técnicas pós-alternativas)
        ult_letra = "d" if "d" in alt_dict else ("e" if "e" in alt_dict else None)
        if ult_letra and alt_dict[ult_letra].texto:
            txt_alt = alt_dict[ult_letra].texto
            padrao_corte_comp = re.compile(
                r"(?:\n|\A)\s*(?:(?:TEXTO|Texto|INSTRU[ÇC][ÕO]ES?|Instru[çc][õo]es?)\s+PARA\s+(?:AS?\s+)?QUEST[ÕO]ES|"
                r"(?:O\s+)?texto\s+(?:a\s+seguir\s+)?[ée]\s+comum\s+[àa]s\s+quest[ÕO]es|"
                r"USE\s+O[S]?\s+TEXTO[S]?\s+.*?\s+PARA\s+(?:RESPONDER\s+[ÀA]S\s+|AS?\s+)?QUEST[ÕO]ES|"
                r"Leia\s+o[s]?\s+texto[s]?\s+.*?\s+para\s+(?:responder\s+[àa]s\s+|as?\s+)?quest[ÕO]es|"
                r"Texto\s+comum\s+[àa]s\s+quest[ÕO]es)\b.*",
                re.DOTALL | re.IGNORECASE
            )
            m_corte = padrao_corte_comp.search(txt_alt)
            if m_corte:
                txt_alt = txt_alt[:m_corte.start()].strip()

            padrao_dados_pos = re.compile(
                r"(?:\n)\s*(?:Dados(?:\s+de|\s*:)|Note\s+e\s+adote|Considere\s+que|Constantes\b|Sempre\s+que\s+necess[áa]rio\b).*",
                re.DOTALL | re.IGNORECASE
            )
            m_dados = padrao_dados_pos.search(txt_alt)
            if m_dados:
                dados_bloco = txt_alt[m_dados.start():].strip()
                txt_alt = txt_alt[:m_dados.start()].strip()
                enunciado += f"\n\n{dados_bloco}"

            txt_alt = re.sub(r"\n+(?:RASCUNHO|\d+)\s*$", "", txt_alt, flags=re.IGNORECASE).strip()
            alt_dict[ult_letra].texto = txt_alt

        questoes.append(
            Questao(
                metadados=Metadados(
                    codigo=f"{edital}_{ano}_q{numero}",
                    edital=edital,
                    numero=numero,
                    tipo_ou_cor=tipo_prova,
                    ano=ano
                ),
                conteudo=Conteudo(enunciado=enunciado, objetiva=True),
                especificacao=Especificacao(disciplina=[], assunto=[], topicos=[]),
                alternativas=Alternativas(
                    a=alt_dict.get("a", AlternativaItem()),
                    b=alt_dict.get("b", AlternativaItem()),
                    c=alt_dict.get("c", AlternativaItem()),
                    d=alt_dict.get("d", AlternativaItem()),
                    e=alt_dict.get("e")
                )
            )
        )

    return questoes

def extrair_questoes_dissertativas(texto, edital="unicamp", ano=2026, tipo_prova="Q-X"):
    questoes = []

    # 0. Limpeza Prévia: Remover apêndices administrativos e instruções de aptidão no final do arquivo
    match_fim = re.search(r'\n\s*(?:PROVAS?\s+DE\s+APTID[ÃA]O|INSTRUÇÕES\s+GERAIS|NORMAS\s+DO\s+VESTIBULAR|HORÁRIOS\s+E\s+LOCAIS\s+DE\s+EXAME|LISTAS?\s+DE\s+CONVOCADOS|CONVOCADOS\s+PARA\s+MATR[ÍI]CULA|CALENDÁRIO\s+DE\s+MATR[ÍI]CULA|Declaração\s+de\s+interesse\s+por\s+vagas)\b', texto, re.IGNORECASE)
    if match_fim:
        texto = texto[:match_fim.start()]

    # Se houver coletânea antes do início das questões numeradas (ex: Unicamp 2008 Fase 1)
    idx_questoes = re.search(r'(?:^|\n)\s*QUESTÕES\b', texto)
    if idx_questoes and idx_questoes.start() < len(texto) * 0.7:
        if not re.search(r'(?:^|\n)\s*1\.\s', texto[:idx_questoes.start()]):
            texto = texto[idx_questoes.start():]

    # Se houver propostas de Redação antes da Questão 1 (ex: Dia 1 da 2ª Fase)
    m_pos_q1 = re.search(r'(?:NÃO\s+ESCREVA\s+NESTA\s+PÁGINA|folha\s+de\s+resposta\s+reservada\s+para\s+a\s+Redação\.?)\s*(?:RASCUNHO)?\s*(?:REDAÇÃO)?\s*(?:D\d+)?\s*(?:NÃO\s+ESCREVA\s+NESTA\s+PÁGINA\.?)?\s*(?:D\d+)?\s*(?=(?:^|\n)\s*1\.\s+[A-ZÀ-ÿ\"“\'\(])', texto, re.IGNORECASE)
    if m_pos_q1:
        texto = texto[m_pos_q1.end():]

    # 1. Camada 1 (Moderno): Divisão por delimitador de folha de resposta
    padrao_header = r"(?:\s*Resolu[çc]ão\s+\(será\s+considerado\s+apenas\s+o\s+que\s+estiver\s+(?:escrito\s+com\s+caneta\s+(?:preta\s+)?)?dentro\s+deste\s+espaço\)\s*\.?\s*(?:RASCUNHO)?)+"
    partes = re.split(padrao_header, texto, flags=re.IGNORECASE)

    if len(partes) > 1:
        for i in range(len(partes) - 1):
            bloco_bruto = partes[i]
            if i == 0:
                # Se for o primeiro bloco e contiver múltiplos marcadores de '1.', pegar o último (isolando textos de redação)
                markers_1 = list(re.finditer(r'(?:^|\n)\s*1\.\s*(\n\s*)?([A-Za-zÀ-ÿ\"“\'\(!])', bloco_bruto))
                if len(markers_1) > 1:
                    bloco_bruto = bloco_bruto[markers_1[-1].start():]

            match_num = re.search(r"(?:^|\n)\s*(\d{1,2})\.\s*(\n\s*)?([A-Za-zÀ-ÿ\"“'\(!].*)", bloco_bruto, re.DOTALL)
            if match_num:
                numero = int(match_num.group(1))
                bloco = match_num.group(3).strip()
            else:
                match_num_alt = re.search(r"(?:^|\n)\s*(\d{1,2})\.\s+(.*)", bloco_bruto, re.DOTALL)
                if match_num_alt:
                    numero = int(match_num_alt.group(1))
                    bloco = match_num_alt.group(2).strip()
                else:
                    numero = i + 1
                    bloco = bloco_bruto.strip()

            bloco = re.sub(r"\bRASCUNHO\b", "", bloco, flags=re.IGNORECASE)
            bloco = re.sub(r"\bD\d+\b", "", bloco)

            if bloco:
                questoes.append(
                    Questao(
                        metadados=Metadados(
                            codigo=f"{edital}_{ano}_q{numero}",
                            edital=edital,
                            numero=numero,
                            tipo_ou_cor=tipo_prova,
                            ano=ano
                        ),
                        conteudo=Conteudo(enunciado=bloco.strip(), objetiva=False),
                        especificacao=Especificacao(disciplina=[], assunto=[], topicos=[])
                    )
                )
        if meq := len(questoes):
            return questoes

    # 2. Camada 2 (Legado): Divisão por marcadores 'QUESTÃO N' ou 'Questão N'
    padrao_q = r"(?:QUESTÃO|Questão|QUESTAO|Questao)\s+(\d{1,2})\b(.*?)(?=(?:QUESTÃO|Questão|QUESTAO|Questao)\s+\d{1,2}\b|\Z)"
    matches = list(re.finditer(padrao_q, texto, re.DOTALL))
    if matches:
        for match in matches:
            numero = int(match.group(1))
            bloco = match.group(2).strip()
            bloco = re.sub(r"\bRASCUNHO\b", "", bloco, flags=re.IGNORECASE)
            bloco = re.sub(r"\bD\d+\b", "", bloco)
            if bloco:
                questoes.append(
                    Questao(
                        metadados=Metadados(
                            codigo=f"{edital}_{ano}_q{numero}",
                            edital=edital,
                            numero=numero,
                            tipo_ou_cor=tipo_prova,
                            ano=ano
                        ),
                        conteudo=Conteudo(enunciado=bloco.strip(), objetiva=False),
                        especificacao=Especificacao(disciplina=[], assunto=[], topicos=[])
                    )
                )
        if meq := len(questoes):
            return questoes

    # 3. Camada 3 (Legado Numerado): Divisão por 'N. ' no início de linha
    padrao_num = r"(?:^|\n)\s*(\d{1,2})\.\s*([A-Za-zÀ-ÿ\"“'\(!].*?)(?=(?:\n\s*\d{1,2}\.\s*[A-Za-zÀ-ÿ\"“'\(!]|\Z))"
    matches_num = list(re.finditer(padrao_num, texto, re.DOTALL))
    if matches_num:
        itens_brutos = []
        for match in matches_num:
            numero = int(match.group(1))
            bloco = match.group(2).strip()
            bloco = re.sub(r"\bRASCUNHO\b", "", bloco, flags=re.IGNORECASE)
            bloco = re.sub(r"\bD\d+\b", "", bloco)
            itens_brutos.append({"numero": numero, "bloco": bloco})

        # Deslocamento de introdução/tabelas contextuais residuais para a questão correta
        for idx in range(len(itens_brutos) - 1):
            cur = itens_brutos[idx]
            prox = itens_brutos[idx + 1]
            prox_n = prox["numero"]
            m_intro = re.search(
                rf'\n\s*(?:\d+\s*\n)?\s*(?:Ingl[êe]s\s*\n\s*)?(?:Responda\s+a\s+todas\s+as\s+perguntas[^\n]*\n\s*)?'
                rf'((?:QUEST[ÕO]ES\s+{prox_n}\b|Na\s+resolu[çc][ãa]o\s+das\s+quest[õo]es\s+{prox_n}\b|'
                rf'Use\s+o\s+enunciado[^\n]*responder\s+[àa]s?\s+quest[õo]es?\s+{prox_n}\b|'
                rf'O\s+texto\s+\d+\s+da\s+coletânea\b|A\s+tabela\s+abaixo\b|Considere\s+o\s+texto\b|Leia\s+o\s+texto\b|'
                rf'[^\n]*(?:responda|responder|trabalhe)\s+(?:[àa]s?\s+)?quest[õo]es?\s+{prox_n}\b).*)$',
                cur["bloco"],
                re.DOTALL | re.IGNORECASE,
            )
            if m_intro:
                intro_txt = m_intro.group(1).strip()
                cur["bloco"] = cur["bloco"][:m_intro.start()].strip()
                prox["bloco"] = f"{intro_txt}\n\n{prox['bloco']}".strip()

        for item in itens_brutos:
            if item["bloco"]:
                questoes.append(
                    Questao(
                        metadados=Metadados(
                            codigo=f"{edital}_{ano}_q{item['numero']}",
                            edital=edital,
                            numero=item["numero"],
                            tipo_ou_cor=tipo_prova,
                            ano=ano
                        ),
                        conteudo=Conteudo(enunciado=item["bloco"].strip(), objetiva=False),
                        especificacao=Especificacao(disciplina=[], assunto=[], topicos=[])
                    )
                )

    return questoes


def mapear_textos_comp(textos_comp):
    mapa = {}
    for t in textos_comp:
        for cod in t.metadadosComp.codigos_questoes:
            mapa[int(cod)] = t
    return mapa

def localizar_questoes(paginas):
    posicoes = []
    for p in paginas:
        page = p["page"]
        mid_x = page.rect.width / 2
        d = page.get_text("dict")
        for b in d["blocks"]:
            if b["type"] == 0:  # Texto
                for line in b["lines"]:
                    line_text = "".join(span["text"] for span in line["spans"])
                    match = re.search(r"QUESTÃO\s+(\d+)|^\s*(\d+)\.\s+[A-Za-zÀ-ÿ]", line_text)
                    if match:
                        num = int(match.group(1) or match.group(2))
                        x0, y0, x1, y1 = line["bbox"]
                        centro_x = (x0 + x1) / 2
                        col = "esquerda" if centro_x < mid_x else "direita"
                        posicoes.append({
                            "numero": num,
                            "pagina": p["numero"],
                            "y": y0,
                            "coluna": col
                        })
    posicoes.sort(key=lambda x: (x["pagina"], x["y"]))
    return posicoes

def associar_imagens(questoes_pos, imagens):
    mapa = {q["numero"]: [] for q in questoes_pos}
    for img in imagens:
        img_pos = (img["pagina"], img["y"])
        melhor_q = None
        for q in questoes_pos:
            q_pos = (q["pagina"], q["y"])
            if q_pos <= img_pos:
                melhor_q = q["numero"]
            else:
                break
        if melhor_q:
            mapa[melhor_q].append(img["arquivo"])
    return mapa

def enriquecer(questoes, mapa_textos, mapa_imgs):
    for q in questoes:
        q.conteudo.url_img = re.findall(r"!\[.*?\]\((.*?)\)", q.conteudo.enunciado)
        if q.alternativas is not None:
            for letra in ["a", "b", "c", "d", "e"]:
                alt = getattr(q.alternativas, letra)
                if alt and alt.texto:
                    alt.url_img = re.findall(r"!\[.*?\]\((.*?)\)", alt.texto)
        if getattr(q, "sub_itens", None) is not None:
            for sub in q.sub_itens:
                if sub.texto:
                    sub.url_img = re.findall(r"!\[.*?\]\((.*?)\)", sub.texto)
    return questoes

def mapear_imagens_a_questoes_e_alternativas(questoes, imagens, doc, textos_comp=None):
    """
    Mapeia cada imagem da prova para a sua respectiva questão e alternativa (ou enunciado)
    usando a ordem de leitura global (coluna esquerda primeiro, depois direita por página)
    para associar de forma robusta e precisa.
    """
    mapa_questoes = {q.metadados.numero: q for q in questoes}
    
    # 1. Agrupar imagens por página
    imgs_por_pagina = {}
    for img in imagens:
        p = img["pagina"]
        if p not in imgs_por_pagina:
            imgs_por_pagina[p] = []
        imgs_por_pagina[p].append(img)
        
    global_elements = []
    
    for page_num in range(len(doc)):
        page = doc[page_num]
        mid_x = page.rect.width / 2
        
        elementos_esquerda = []
        elementos_direita = []
        
        # Obter linhas de texto
        layout_coluna_unica, y_top_split = analisar_layout_pagina(page, mid_x)
        left_lines, right_lines = linhas_por_coluna(page, mid_x)
        for line in left_lines:
            elementos_esquerda.append({
                "tipo": "texto",
                "y": line["y"],
                "texto": line["texto"],
                "pagina": page_num
            })
        for line in right_lines:
            elementos_direita.append({
                "tipo": "texto",
                "y": line["y"],
                "texto": line["texto"],
                "pagina": page_num
            })
                        
        # Obter imagens desta página
        page_imgs = imgs_por_pagina.get(page_num, [])
        for img in page_imgs:
            img_x = img.get("x", 0)
            img_y = img["y"]
            centro_x = img_x + img.get("largura", 0) / 2
            if layout_coluna_unica or (y_top_split > 0 and img_y < y_top_split):
                coluna_img = "esquerda"
            else:
                coluna_img = "esquerda" if centro_x < mid_x else "direita"
            el_img = {
                "tipo": "imagem",
                "y": img_y,
                "x": img_x,
                "largura": img.get("largura", 0),
                "arquivo": img["arquivo"],
                "pagina": page_num
            }
            if coluna_img == "esquerda":
                elementos_esquerda.append(el_img)
            else:
                elementos_direita.append(el_img)
                
        elementos_esquerda.sort(key=lambda x: x["y"])
        elementos_direita.sort(key=lambda x: x["y"])
        
        global_elements.extend(elementos_esquerda + elementos_direita)
        
    # 2. Rastrear a questão ativa (e blocos complementares _COMP_) e associar as imagens
    padrao_hdr_q = re.compile(r"QUEST[ÃA]O\s+(\d+)|^\s*(\d{1,2})\.\s*(?:[A-Za-zÀ-ÿ\"“'\(!]|\Z)", re.IGNORECASE)
    padrao_hdr_comp = re.compile(
        r"(?:(?:TEXTO|INSTRU[ÇC][ÕO]ES?)\s+PARA\s+(?:AS?\s+)?QUEST[ÕO]ES|"
        r"(?:O\s+)?texto\s+(?:a\s+seguir\s+)?[ée]\s+comum\s+[àa]s\s+quest[õo]es|"
        r"USE\s+O[S]?\s+TEXTO[S]?\s+.*?\s+PARA\s+(?:RESPONDER\s+[ÀA]S\s+|AS?\s+)?QUEST[ÕO]ES|"
        r"(?:Leia|Considere)\s+o[s]?\s+texto[s]?\s+.*?\s+para\s+(?:responder\s+[àa]s\s+|as?\s+)?quest[õo]es|"
        r"Texto\s+comum\s+[àa]s\s+quest[õo]es)\s+(\d{1,2})\b",
        re.IGNORECASE
    )
    questao_atual = None
    forcar_enunciado_comp = False
    comp_ativo = None
    for idx_el, el in enumerate(global_elements):
        if el["tipo"] == "texto":
            m_comp = padrao_hdr_comp.search(el["texto"])
            if m_comp:
                q_first_comp = int(m_comp.group(1))
                if textos_comp:
                    comp_ativo = next((tc for tc in textos_comp if tc.metadadosComp.codigos_questoes and int(tc.metadadosComp.codigos_questoes[0]) == q_first_comp), None)
                    questao_atual = None
                    forcar_enunciado_comp = False
                else:
                    comp_ativo = None
                    questao_atual = q_first_comp
                    forcar_enunciado_comp = True
            match = padrao_hdr_q.search(el["texto"])
            if match:
                questao_atual = int(match.group(1) or match.group(2))
                forcar_enunciado_comp = False
                comp_ativo = None
        elif el["tipo"] == "imagem":
            if comp_ativo is not None:
                img_caminho = f"{IMG_REL_PREFIX}{os.path.basename(el['arquivo'])}"
                if not comp_ativo.conteudoComp.img_url:
                    comp_ativo.conteudoComp.img_url = img_caminho
                if img_caminho not in (comp_ativo.conteudoComp.enunciado or ""):
                    comp_ativo.conteudoComp.enunciado = (comp_ativo.conteudoComp.enunciado or "").strip() + f"\n\n![figura]({img_caminho})"
                continue
            q_alvo = questao_atual
            forcar_enunciado = forcar_enunciado_comp
            if questao_atual is not None:
                for next_el in global_elements[idx_el+1:]:
                    if next_el["tipo"] == "texto":
                        if next_el["pagina"] != el["pagina"]:
                            break
                        match_next = padrao_hdr_q.search(next_el["texto"])
                        if match_next:
                            dist_y = next_el["y"] - el["y"]
                            if 0 < dist_y <= 50:
                                q_alvo = int(match_next.group(1) or match_next.group(2))
                                forcar_enunciado = True
                            break
                        if next_el["y"] - el["y"] > 50:
                            break
            if q_alvo is not None and q_alvo in mapa_questoes:
                q_obj = mapa_questoes[q_alvo]
                img_caminho = f"{IMG_REL_PREFIX}{os.path.basename(el['arquivo'])}"

                # Se a imagem foi reatribuída para a próxima questão (q_alvo != questao_atual),
                # remover eventual referência que extrair_texto tenha inserido na questão anterior
                if questao_atual is not None and q_alvo != questao_atual and questao_atual in mapa_questoes:
                    q_prev = mapa_questoes[questao_atual]
                    if img_caminho in q_prev.conteudo.url_img:
                        q_prev.conteudo.url_img = [u for u in q_prev.conteudo.url_img if u != img_caminho]
                    q_prev.conteudo.enunciado = re.sub(
                        r'\n*!\[figura\]\(' + re.escape(img_caminho) + r'\)\n*',
                        '\n\n',
                        q_prev.conteudo.enunciado
                    ).strip()

                # Em questões dissertativas, se a imagem já pertence a outra questão via extrair_texto, não duplicar
                if getattr(q_obj, 'alternativas', None) is None and not forcar_enunciado:
                    ja_em_outra = any(
                        oq.metadados.numero != q_alvo and img_caminho in oq.conteudo.url_img
                        for oq in questoes
                    )
                    if ja_em_outra and img_caminho not in q_obj.conteudo.url_img:
                        continue

                page_idx = el["pagina"]
                page = doc[page_idx]
                mid_x = page.rect.width / 2
                if forcar_enunciado or getattr(q_obj, 'alternativas', None) is None:
                    letra_mapped = "enunciado"
                else:
                    labels_pagina = encontrar_labels_alternativas(page, mid_x)
                    letra_mapped = map_image(el["y"], el["x"], mid_x, labels_pagina, img_w=el.get("largura", 0), page=page)
                
                if letra_mapped == "enunciado" or letra_mapped is None:
                    if img_caminho not in q_obj.conteudo.url_img:
                        q_obj.conteudo.url_img.append(img_caminho)
                    if img_caminho not in q_obj.conteudo.enunciado:
                        q_obj.conteudo.enunciado += f'\n\n![figura]({img_caminho})\n\n'
                else:
                    # Remover do enunciado caso extrair_texto a tenha colocado lá antes
                    if img_caminho in q_obj.conteudo.url_img:
                        q_obj.conteudo.url_img = [u for u in q_obj.conteudo.url_img if u != img_caminho]
                    q_obj.conteudo.enunciado = re.sub(
                        r'\n*!\[figura\]\(' + re.escape(img_caminho) + r'\)\n*',
                        '\n\n',
                        q_obj.conteudo.enunciado
                    ).strip()
                    alt = getattr(q_obj.alternativas, letra_mapped)
                    if alt:
                        if img_caminho not in alt.url_img:
                            alt.url_img.append(img_caminho)
                        tag = f'\n\n![figura]({img_caminho})\n\n'
                        if not alt.texto:
                            alt.texto = tag.strip()
                        elif img_caminho not in alt.texto:
                            alt.texto += tag

    # 2.1 Higienização de imagens de alternativas assimétricas:
    # Em provas de múltipla escolha, ou todas as alternativas contêm imagens (>=3),
    # ou uma imagem mapeada para apenas 1 ou 2 alternativas (onde já há texto) é, na verdade,
    # uma figura ilustrativa do enunciado (ou texto complementar).
    for q_obj in questoes:
        if q_obj.alternativas:
            alts_com_img = [l for l in ["a", "b", "c", "d", "e"] if (alt := getattr(q_obj.alternativas, l, None)) and alt.url_img]
            if 0 < len(alts_com_img) < 3:
                tem_texto = all(len(re.sub(r'!\[.*?\]\(.*?\)', '', getattr(q_obj.alternativas, l).texto or '').strip()) > 1 for l in alts_com_img)
                textos_puros = [re.sub(r'!\[.*?\]\(.*?\)', '', getattr(q_obj.alternativas, l).texto or '').strip() for l in ["a", "b", "c", "d", "e"] if getattr(q_obj.alternativas, l, None)]
                textos_distintos = len(set(textos_puros)) > 1
                if tem_texto and textos_distintos:
                    for l in alts_com_img:
                        alt = getattr(q_obj.alternativas, l)
                        for img_url in alt.url_img:
                            if img_url not in q_obj.conteudo.url_img:
                                q_obj.conteudo.url_img.append(img_url)
                            if img_url not in q_obj.conteudo.enunciado:
                                q_obj.conteudo.enunciado += f'\n\n![figura]({img_url})\n\n'
                            alt.texto = re.sub(r'!\[figura\]\(' + re.escape(img_url) + r'\)', '', alt.texto or '').strip()
                        alt.url_img = []

    # 3. Renomear fisicamente as imagens e atualizar as referências nos objetos Questao
    caminho_absoluto = {os.path.basename(img['arquivo']): img for img in imagens}
    renomeados = {}
    
    for q_obj in questoes:
        edital = q_obj.metadados.edital
        ano = q_obj.metadados.ano
        tipo = q_obj.metadados.tipo_ou_cor.replace('/', '-')
        num = q_obj.metadados.numero
        
        # Coletar todas as imagens da questão na ordem em que aparecem
        imagens_da_questao = []
        for img in q_obj.conteudo.url_img:
            if img not in imagens_da_questao:
                imagens_da_questao.append(img)
        if q_obj.alternativas:
            for letra in ["a", "b", "c", "d", "e"]:
                alt = getattr(q_obj.alternativas, letra)
                if alt and alt.url_img:
                    for img in alt.url_img:
                        if img not in imagens_da_questao:
                            imagens_da_questao.append(img)
                            
        # Renomear cada imagem e atualizar referências
        for idx, img_rel_old in enumerate(imagens_da_questao):
            basename_old = os.path.basename(img_rel_old)
            
            if basename_old in renomeados:
                img_rel_new = renomeados[basename_old]
            else:
                img_dict = caminho_absoluto.get(basename_old)
                if img_dict:
                    abs_old = img_dict["arquivo"]
                    if os.path.exists(abs_old):
                        if "group" in basename_old:
                            img_dict["grupo"] = True
                        
                        ext = os.path.splitext(basename_old)[1] or ".webp"
                        # Exemplo: unicamp_2019_Q-Y_q6_img_1.webp
                        basename_new = f"{edital}_{ano}_{tipo}_q{num}_img_{idx + 1}{ext}"
                        abs_new = os.path.join(os.path.dirname(abs_old), basename_new)
                        
                        try:
                            if os.path.exists(abs_new):
                                os.remove(abs_new)
                            os.rename(abs_old, abs_new)
                            img_rel_new = f"{IMG_REL_PREFIX}{basename_new}"
                            renomeados[basename_old] = img_rel_new
                            img_dict["arquivo"] = abs_new
                        except Exception as e:
                            print(f"[Aviso] Falha ao renomear {abs_old} para {abs_new}: {e}")
                            img_rel_new = img_rel_old
                    else:
                        img_rel_new = img_rel_old
                else:
                    img_rel_new = img_rel_old
            
            # Atualizar referências no objeto Questao
            if img_rel_old != img_rel_new:
                # 1. No enunciado
                if img_rel_old in q_obj.conteudo.url_img:
                    q_obj.conteudo.url_img = [img_rel_new if x == img_rel_old else x for x in q_obj.conteudo.url_img]
                q_obj.conteudo.enunciado = q_obj.conteudo.enunciado.replace(img_rel_old, img_rel_new)
                
                # 2. Nas alternativas
                if q_obj.alternativas:
                    for letra in ["a", "b", "c", "d", "e"]:
                        alt = getattr(q_obj.alternativas, letra)
                        if alt:
                            if alt.url_img and img_rel_old in alt.url_img:
                                alt.url_img = [img_rel_new if x == img_rel_old else x for x in alt.url_img]
                            if alt.texto:
                                alt.texto = alt.texto.replace(img_rel_old, img_rel_new)

        # Garantir ausência de tags ![figura](...) duplicadas no enunciado e nas alternativas
        vistas_enun = set()
        def _dedup_match(m):
            u = m.group(1)
            if u in vistas_enun:
                return ""
            vistas_enun.add(u)
            return m.group(0)
        q_obj.conteudo.enunciado = re.sub(r'!\[figura\]\(([^)]+)\)', _dedup_match, q_obj.conteudo.enunciado)
        q_obj.conteudo.enunciado = re.sub(r'\n{3,}', '\n\n', q_obj.conteudo.enunciado).strip()
        q_obj.conteudo.url_img = list(dict.fromkeys(re.findall(r'!\[.*?\]\((.*?)\)', q_obj.conteudo.enunciado)))

GABARITO_2018_QX = {
    1: 'd', 2: 'd', 3: 'c', 4: 'b', 5: 'b', 6: 'b', 7: 'a', 8: 'c', 9: 'b', 10: 'd',
    11: 'b', 12: 'a', 13: 'b', 14: 'd', 15: 'd', 16: 'b', 17: 'd', 18: 'a',
    19: 'b', 20: 'c', 21: 'c', 22: 'b', 23: 'c', 24: 'd', 25: 'a', 26: 'a', 27: 'd', 28: 'c',
    29: 'b', 30: 'b', 31: 'd', 32: 'd', 33: 'c', 34: 'c', 35: 'c', 36: 'b',
    37: 'c', 38: 'a', 39: 'a', 40: 'b', 41: 'b', 42: 'c', 43: 'b', 44: 'c', 45: 'a', 46: 'd',
    47: 'c', 48: 'a', 49: 'c', 50: 'b', 51: 'a', 52: 'd', 53: 'b', 54: 'd',
    55: 'b', 56: 'c', 57: 'a', 58: 'c', 59: 'a', 60: 'b', 61: 'c', 62: 'd', 63: 'b', 64: 'd',
    65: 'd', 66: 'b', 67: 'd', 68: 'a', 69: 'b', 70: 'd', 71: 'c', 72: 'b',
    73: 'd', 74: 'c', 75: 'b', 76: 'c', 77: 'a', 78: 'b', 79: 'c', 80: 'a', 81: 'a', 82: 'd',
    83: 'b', 84: 'b', 85: 'a', 86: 'b', 87: 'c', 88: 'c', 89: 'd', 90: 'c'
}

def extrair_gabarito(gabarito_path):
    doc = validar_e_abrir_pdf(gabarito_path, tipo_doc="Gabarito")
    
    # Caso especial 2018 (gabarito renderizado em imagens no PDF oficial)
    if "2018" in os.path.basename(gabarito_path) or "2018" in gabarito_path:
        return [(GABARITO_2018_QX, "Provas Q e X")]

    # Caso especial para tabelas multicolunares em uma única página (ex: 2011 a 2014)
    if len(doc) == 1:
        words = doc[0].get_text("words")
        col_headers = []
        for i, w in enumerate(words):
            if w[4].lower() == "provas":
                h_text = " ".join([words[j][4] for j in range(i+1, min(i+4, len(words)))])
                col_headers.append((w[0], h_text))
        if len(col_headers) > 1:
            col_headers.sort(key=lambda x: x[0])
            boundaries = []
            for i in range(len(col_headers)):
                x_start = 0 if i == 0 else (col_headers[i-1][0] + col_headers[i][0]) / 2
                x_end = 9999 if i == len(col_headers) - 1 else (col_headers[i][0] + col_headers[i+1][0]) / 2
                boundaries.append((col_headers[i][1], x_start, x_end))

            resultados_cols = []
            for title, x0, x1 in boundaries:
                col_words = [w for w in words if x0 <= w[0] < x1 and w[1] > 80]
                col_words.sort(key=lambda w: (round(w[1] / 5), w[0]))
                respostas = {}
                i = 0
                while i < len(col_words) - 1:
                    w1 = col_words[i][4]
                    w2 = col_words[i+1][4]
                    if w1.isdigit() and len(w2) == 1 and w2.upper() in "ABCD*":
                        respostas[int(w1)] = w2.lower()
                        i += 2
                    else:
                        i += 1
                if respostas:
                    resultados_cols.append((respostas, title))
            if resultados_cols:
                return resultados_cols

    resultados_paginas = []

    for page in doc:
        texto_pagina = page.get_text()
        
        # Encontra respostas na página atual
        pares = re.findall(r"(\d{1,2})\s*\n\s*([A-E*a-e])\s*(?=\n|\Z)", texto_pagina)
        respostas = {}
        for num_str, letra in pares:
            respostas[int(num_str)] = letra.lower()
            
        # Detecta tipo do gabarito na página atual
        tipo_match = re.search(r"PROVAS\s+([A-Za-z\s\-e]+)", texto_pagina, re.IGNORECASE)
        if tipo_match:
            tipo_gabarito = tipo_match.group(1).split("\n")[0].strip()
        else:
            tipo_gabarito = "Desconhecido"
        
        if respostas:
            resultados_paginas.append((respostas, tipo_gabarito))

    # Verifica se existem tipos diferentes no documento
    tipos_unicos = set(t for _, t in resultados_paginas if t != "Desconhecido")
    
    if len(tipos_unicos) > 1:
        return resultados_paginas
    elif len(resultados_paginas) == 1:
        return resultados_paginas[0][0], resultados_paginas[0][1]
    elif len(resultados_paginas) > 1:
        todas_respostas = {}
        tipo_final = "Desconhecido"
        for resp, t in resultados_paginas:
            todas_respostas.update(resp)
            if t != "Desconhecido":
                tipo_final = t
        return todas_respostas, tipo_final
    else:
        return {}, "Desconhecido"

def aplicar_gabarito(questoes, respostas):
    for q in questoes:
        num = q.metadados.numero
        if num in respostas:
            resp_correta = respostas[num]
            if q.alternativas:
                for letra in ["a", "b", "c", "d", "e"]:
                    alt = getattr(q.alternativas, letra)
                    if alt:
                        alt.correta = (resp_correta == letra)
    return questoes

def carregar_env(caminho_env=".env"):
    """
    Leitor nativo e seguro para arquivos .env (sem dependências externas)
    """
    if not os.path.exists(caminho_env):
        pasta_script = os.path.dirname(os.path.abspath(__file__))
        caminho_env = os.path.join(pasta_script, ".env")
    if os.path.exists(caminho_env):
        with open(caminho_env, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    chave, valor = line.split("=", 1)
                    val = valor.strip().strip('"').strip("'")
                    os.environ[chave.strip()] = val

def enriquecer_questoes_com_ia(questoes, api_key, mapa_textos=None, max_questoes=None):
    """
    Enriquece as questões da prova com resoluções, dicas, matéria e tags geradas por IA.
    Processa as questões em lotes de 20 para otimizar custos e velocidade.
    A estimativa de tempo restante é dinâmica, baseada no tempo real medido da primeira chamada.
    Aplica filtro programático complementar (blacklist) nas tags retornadas.
    """
    if not HAS_GEMINI:
        print("\n[IA Gemini] A biblioteca 'google-genai' não está instalada.")
        print("Para ativar enriquecimento automático por IA, instale rodando:")
        print("  pip install google-genai")
        return questoes

    if not chave_valida(api_key):
        print("\n[IA Gemini] Chave de API do Gemini não configurada no arquivo '.env'.")
        print("Insira sua chave no arquivo '.env' local para habilitar o preenchimento automático por IA.")
        return questoes

    questoes_para_processar = questoes[:max_questoes] if max_questoes is not None else questoes
    total = len(questoes_para_processar)
    if total == 0:
        return questoes

    lotes = [questoes_para_processar[x:x+TAMANHO_LOTE_IA] for x in range(0, total, TAMANHO_LOTE_IA)]
    total_lotes = len(lotes)

    print(f"\nIniciando enriquecimento de {total} questões em {total_lotes} lotes (limite de 20 por lote) via IA (Google Gemini)...")
    print(f"Aviso: Chamadas espaçadas dinamicamente (garantindo intervalo mínimo de {INTERVALO_MIN_RPM}s desde o início do lote anterior) para respeitar o limite de 15 RPM da API.")

    tempo_primeira_req = None
    tempo_ultimo_inicio = None

    try:
        client = genai.Client(api_key=api_key)
        mapa_questoes_obj = {q.metadados.numero: q for q in questoes_para_processar}

        for idx, lote in enumerate(lotes):
            if idx > 0 and tempo_ultimo_inicio is not None:
                tempo_decorrido = time.time() - tempo_ultimo_inicio
                espera_necessaria = INTERVALO_MIN_RPM - tempo_decorrido
                if espera_necessaria > 0:
                    time.sleep(espera_necessaria)

            tempo_ultimo_inicio = time.time()
            print(f"\n[IA Gemini] Processando lote {idx+1} de {total_lotes} (Questões: {', '.join(str(q.metadados.numero) for q in lote)})...")

            prompt = """Você é um professor especialista em vestibulares (como UNICAMP, FUVEST, ENEM).
Analise as seguintes questões do vestibular e forneça de maneira estruturada:
1. Disciplinas relacionadas como lista de strings (ex: ["História"], ["Física", "Matemática"]).
2. Assuntos/temas de estudo abordados na questão como lista de strings (ex: ["Segunda Guerra Mundial"], ["Termodinâmica"]).
3. Tópicos específicos de estudo como lista de strings (ex: ["Nazismo", "Holocausto"], ["Leis da Termodinâmica"]).
4. Resolução detalhada passo a passo em português.
5. Dicas de estudo: retorne como lista de strings, com 1 a 3 dicas específicas e distintas relacionadas ao assunto.

Abaixo estão listadas as questões a analisar:
"""
            for q in lote:
                prompt += f"\n--- QUESTÃO {q.metadados.numero} ---\n"
                if mapa_textos and q.metadados.numero in mapa_textos:
                    texto_comp = mapa_textos[q.metadados.numero].conteudoComp.enunciado
                    prompt += f"[TEXTO COMPLEMENTAR DE APOIO]:\n{texto_comp}\n\n"
                
                materia_principal = q.especificacao.disciplina[0] if q.especificacao.disciplina else "desconhecida"
                subtopicos = obter_subtopicos_por_materia(materia_principal)
                if subtopicos is not None:
                    prompt += f"\n[SUBTÓPICOS CONHECIDOS PARA {materia_principal}]: {', '.join(subtopicos)}\n"
                    prompt += "Ao escolher as tags, prefira termos desta lista quando aplicável.\n"

                prompt += f"ENUNCIADO:\n{q.conteudo.enunciado}\n"
                prompt += "ALTERNATIVAS:\n"
                for letra in ["a", "b", "c", "d", "e"]:
                    if q.alternativas:
                        alt = getattr(q.alternativas, letra)
                        if alt:
                            prompt += f"{letra.upper()}) {alt.texto or ''}\n"

            try:
                t_start = time.time()
                resposta = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=LoteAnaliseQuestaoIA
                    )
                )
                t_end = time.time()
                duracao_chamada = t_end - t_start

                if idx == 0:
                    tempo_primeira_req = duracao_chamada
                    print(f"[IA Gemini] Primeira requisição durou {duracao_chamada:.1f} s.")

                dados_lote = LoteAnaliseQuestaoIA.model_validate_json(resposta.text)

                for analise in dados_lote.questoes:
                    num = analise.numero
                    if num in mapa_questoes_obj:
                        q_obj = mapa_questoes_obj[num]
                        
                        # Filtro programático complementar (double-defense) aplicado a listas
                        q_obj.especificacao.disciplina = [
                            d.strip() for d in analise.disciplina
                            if d.strip().lower() not in TAG_BLACKLIST and 
                            len(d.strip()) > 1 and 
                            not any(b in d.strip().lower() for b in ["unicamp", "fuvest", "enem", "vestibular"])
                        ]
                        
                        q_obj.especificacao.assunto = [
                            a.strip() for a in analise.assunto
                            if a.strip().lower() not in TAG_BLACKLIST and 
                            len(a.strip()) > 1 and 
                            not any(b in a.strip().lower() for b in ["unicamp", "fuvest", "enem", "vestibular"])
                        ]
                        
                        q_obj.especificacao.topicos = [
                            t.strip() for t in analise.topicos
                            if t.strip().lower() not in TAG_BLACKLIST and 
                            len(t.strip()) > 1 and 
                            not any(b in t.strip().lower() for b in ["unicamp", "fuvest", "enem", "vestibular"])
                        ]
                        
                        q_obj.conteudo.resolucao = analise.resolucao
                        q_obj.conteudo.dica = analise.dica

                lotes_restantes = total_lotes - (idx + 1)
                tempo_medido = tempo_primeira_req if tempo_primeira_req is not None else 8.0
                tempo_por_lote = max(tempo_medido, INTERVALO_MIN_RPM)
                tempo_restante = lotes_restantes * tempo_por_lote
                tempo_restante_str = formatar_tempo(tempo_restante)
                print(f"Lote {idx+1} de {total_lotes} enriquecido com sucesso. Tempo restante estimado: {tempo_restante_str}")

            except Exception as inner_e:
                print(f"Erro ao processar lote {idx+1} com IA: {inner_e}")

    except Exception as e:
        print(f"Falha crítica na conexão ou inicialização da API do Gemini: {e}")

    return questoes

