import fitz
import os
import re
from PIL import Image, ImageStat

def drawing_eh_texto(page, rect, threshold=5.0):
    """Retorna True se o drawing contém majoritariamente texto selecionável."""
    texto = page.get_text("text", clip=rect).strip()
    if not texto:
        return False
    area = rect.width * rect.height
    if area <= 0:
        return False
    densidade = len(texto) / area * 1000
    try:
        n_drawings = sum(
            1 + len(d.get("items", [])) // 3
            for d in page.get_drawings()
            if (d["rect"] + (-1, -1, 1, 1)).intersects(rect)
        )
        if n_drawings >= 10:
            threshold = max(threshold, 12.0)
        elif n_drawings >= 5:
            threshold = max(threshold, 12.0)
    except Exception:
        pass
    return densidade > threshold

IMG_REL_PREFIX = "./imgs/"

def analisar_layout_pagina(page, mid_x):
    """
    Analisa a estrutura colunar da página e retorna (layout_coluna_unica, y_top_split).
    y_top_split > 0 indica que o topo da página (y < y_top_split) possui uma questão
    em largura total seguida por questões em duas colunas abaixo.
    """
    d = page.get_text("dict")
    total_linhas = 0
    linhas_cruzam = 0
    cruzam_ys = []
    headers_left = []
    headers_right = []
    for b in d["blocks"]:
        if b["type"] == 0:  # Texto
            for line in b["lines"]:
                line_text = "".join(span["text"] for span in line["spans"])
                if not line_text.strip():
                    continue
                total_linhas += 1
                x0, y0, x1, y1 = line["bbox"]
                if x0 < mid_x - 40 and x1 > mid_x + 40:
                    linhas_cruzam += 1
                    cruzam_ys.append(y0)
                if re.search(r"QUEST[ÃA]O\s+\d+|^\s*\d{1,2}\.\s*(?:[A-Za-zÀ-ÿ\"“'\(!]|\Z)", line_text, re.IGNORECASE):
                    if x0 < mid_x - 15:
                        headers_left.append(y0)
                    else:
                        headers_right.append(y0)

    pct_cruzam = (linhas_cruzam / total_linhas * 100) if total_linhas > 0 else 0
    tem_questoes_paralelas = any(abs(ly - ry) < 150.0 for ly in headers_left for ry in headers_right)
    txt_page_low = page.get_text("text").lower()
    tem_questao_objetiva = bool(re.search(r"\bquest[ãa]o\s+\d+\b", txt_page_low))
    tem_linha_resolucao = bool(re.search(r"(?:^|\n)\s*resolu[çc][ãa]o\b", txt_page_low))
    eh_dissertativa = (not tem_questao_objetiva) and (
        ("resolução (será" in txt_page_low)
        or ("resolucao (sera" in txt_page_low)
        or (tem_linha_resolucao and ("dentro" in txt_page_low or "consi" in txt_page_low or "rascunho" in txt_page_low))
    )
    if eh_dissertativa:
        return True, 0.0
    layout_coluna_unica = ((pct_cruzam > 12.0) or (linhas_cruzam >= 1 and not headers_right)) and not tem_questoes_paralelas

    y_top_split = 0.0
    if not layout_coluna_unica and cruzam_ys and headers_right:
        min_hr = min(headers_right)
        cruzam_acima = [y for y in cruzam_ys if y < min_hr - 15]
        if cruzam_acima and any(hl < min_hr - 80 for hl in headers_left):
            y_top_split = min_hr - 8.0

    return layout_coluna_unica, y_top_split

def linhas_por_coluna(page, mid_x):
    """
    Divide as linhas de texto da página em duas colunas (esquerda, direita),
    mesclando horizontalmente linhas com coordenadas Y muito próximas (< 6.0px)
    para resolver problemas de potências de Física e alternativas em duas colunas.
    Detecta dinamicamente se a página usa layout de coluna única se houver linhas cruzando.
    Retorna (esquerda, direita) onde cada lista contém dicionários com as chaves:
    'texto', 'y', 'bbox'.
    """
    import re
    d = page.get_text("dict")
    layout_coluna_unica, y_top_split = analisar_layout_pagina(page, mid_x)

    raw_lines = {"esquerda": [], "direita": []}
    for b in d["blocks"]:
        if b["type"] == 0:  # Texto
            for line in b["lines"]:
                line_text = "".join(span["text"] for span in line["spans"])
                if not line_text.strip():
                    continue
                x0, y0, x1, y1 = line["bbox"]
                if y0 > page.rect.height * 0.95 and re.match(r"^\d+$", line_text.strip()):
                    continue
                if layout_coluna_unica or (y_top_split > 0 and y0 < y_top_split):
                    col = "esquerda"
                else:
                    if x0 < mid_x - 40 and x1 > mid_x + 40:
                        col = "esquerda"
                    else:
                        centro_x = (x0 + x1) / 2
                        col = "esquerda" if centro_x < mid_x else "direita"

                total_chars = sum(len(s['text'].strip()) for s in line['spans'])
                if total_chars > 0:
                    base_y = sum(s['origin'][1] * len(s['text'].strip()) for s in line['spans']) / total_chars
                elif line['spans'] and 'origin' in line['spans'][0]:
                    base_y = line['spans'][0]['origin'][1]
                else:
                    base_y = y0

                raw_lines[col].append({
                    "texto": line_text,
                    "y": base_y,
                    "x": x0,
                    "bbox": line["bbox"]
                })

    resultado = {"esquerda": [], "direita": []}
    for col in ["esquerda", "direita"]:
        lines = raw_lines[col]
        if not lines:
            continue
        lines.sort(key=lambda x: x["y"])
        
        # Agrupar linhas com Y muito próximo (< 4.0px na linha de base)
        grouped = []
        for l in lines:
            if not grouped:
                grouped.append([l])
            else:
                ultimo_grupo = grouped[-1]
                media_y = sum(item["y"] for item in ultimo_grupo) / len(ultimo_grupo)
                if abs(l["y"] - media_y) < 4.0:
                    ultimo_grupo.append(l)
                else:
                    grouped.append([l])
                    
        # Concatenar cada grupo ordenando por X
        for g in grouped:
            g.sort(key=lambda x: x["x"])
            texto_completo = ""
            min_x0, min_y0 = g[0]["bbox"][0], g[0]["bbox"][1]
            max_x1, max_y1 = g[0]["bbox"][2], g[0]["bbox"][3]
            
            ultimo_x1 = None
            for item in g:
                txt = item["texto"]
                x0, _, x1, _ = item["bbox"]
                
                if ultimo_x1 is not None and x0 - ultimo_x1 > 15.0:
                    texto_completo += "\n" + txt
                elif ultimo_x1 is not None and x0 <= ultimo_x1 + 1.5:
                    tc_r = texto_completo.rstrip()
                    txt_l = txt.lstrip()
                    if x0 < ultimo_x1 - 0.1 and tc_r and txt_l and tc_r[-1] == txt_l[0]:
                        texto_completo = tc_r + txt_l[1:]
                    else:
                        texto_completo += txt
                else:
                    if txt.startswith("\t") or txt.startswith(" ") or texto_completo.endswith("\t") or texto_completo.endswith(" "):
                        texto_completo += txt
                    else:
                        texto_completo += " " + txt if texto_completo else txt
                
                ultimo_x1 = max(ultimo_x1, x1) if ultimo_x1 is not None else x1
                min_x0 = min(min_x0, x0)
                min_y0 = min(min_y0, item["bbox"][1])
                max_x1 = max(max_x1, x1)
                max_y1 = max(max_y1, item["bbox"][3])
            
            texto_completo = re.sub(r' {2,}', ' ', texto_completo).strip()
            
            resultado[col].append({
                "texto": texto_completo,
                "y": g[0]["y"],
                "bbox": [min_x0, min_y0, max_x1, max_y1]
            })
            
    return resultado["esquerda"], resultado["direita"]

def encontrar_labels_alternativas(page, mid_x):
    """
    Retorna as posições X, Y de labels de alternativas ('a)', 'b)', etc.)
    organizadas por coluna: {'esquerda': [(x, y, letra)], 'direita': [(x, y, letra)]}
    """
    labels = {"esquerda": [], "direita": []}
    d = page.get_text("dict")
    for b in d["blocks"]:
        if b["type"] == 0:  # Texto
            for line in b["lines"]:
                line_text = "".join(span["text"] for span in line["spans"]).strip()
                match = re.match(r"^([a-e])\)\s*", line_text.lower())
                if match:
                    letra = match.group(1)
                    x0, y0, x1, y1 = line["bbox"]
                    centro_x = (x0 + x1) / 2
                    col = "esquerda" if centro_x < mid_x else "direita"
                    labels[col].append((x0, y0, letra))
    todas_letras = {letra for col in labels for _, _, letra in labels[col]}
    txt_page_low = page.get_text("text").lower()
    if not {"a", "b", "c", "d"}.issubset(todas_letras) or "resolução (será considerado" in txt_page_low or "resolucao (sera considerado" in txt_page_low:
        return {"esquerda": [], "direita": []}
    for col in labels:
        labels[col].sort(key=lambda x: (x[1], x[0]))
    return labels

def map_image(img_y, img_x, mid_x, labels, img_w=None, page=None):
    """
    Retorna a letra da alternativa associada à imagem (ou 'enunciado' se estiver acima).
    Suporta alternativas em colunas paralelas usando distância horizontal e validação de contexto vertical.
    """
    col = "esquerda" if img_x < mid_x else "direita"
    col_labels = labels[col]
    if not col_labels:
        return "enunciado"
        
    min_dx = min(abs(lx - img_x) for lx, ly, letra in col_labels)
    candidates = [c for c in col_labels if abs(c[0] - img_x) <= min_dx + 40]
    
    if not candidates:
        return "enunciado"
        
    y_a = None
    for lx, ly, letra in candidates:
        if letra == 'a':
            y_a = ly
            break
    if y_a is None:
        y_a = candidates[0][1]
        
    if img_y < y_a - 50:
        return "enunciado"
        
    # Filtrar candidatos que estão dentro do limite vertical aceitável (entre ly-50 e ly+150)
    valid_candidates = []
    for lx, ly, letra in candidates:
        if ly - 50 <= img_y <= ly + 150:
            # Restrição 2: se houver texto indicando nova questão ou texto comum entre a alternativa e a imagem, ignorar
            if page is not None:
                rect_entre = fitz.Rect(min(lx, img_x), min(ly, img_y), max(lx, img_x) + 200, max(ly, img_y))
                if not rect_entre.is_empty:
                    texto_entre = page.get_text("text", clip=rect_entre).lower()
                    if "questão" in texto_entre or "texto comum" in texto_entre:
                        continue
            valid_candidates.append((lx, ly, letra))
            
    if not valid_candidates:
        return "enunciado"
        
    # Selecionar a alternativa cujo rótulo (label) está mais próximo da imagem verticalmente
    melhor_cand = min(valid_candidates, key=lambda c: abs(c[1] - img_y))
    return melhor_cand[2]

def detectar_padrao_alternativas(elementos, mid_x, labels=None, page=None):
    """
    Detecta se há imagens que parecem alternativas (3+ associadas a letras de alternativas
    ou de tamanhos semelhantes na mesma coluna). Retorna os índices desses elementos.
    """
    por_coluna = {"E": [], "D": []}
    mapeados_por_letra = []
    for i, el in enumerate(elementos):
        if el["tipo"] != "raster":
            continue
        rect = el["rect"]
        centro = (rect.x0 + rect.x1) / 2
        col = "E" if centro < mid_x else "D"
        
        if labels is not None:
            letra_mapped = map_image(rect.y0, rect.x0, mid_x, labels, img_w=rect.width, page=page)
            if letra_mapped == "enunciado" or letra_mapped is None:
                continue
            mapeados_por_letra.append((i, letra_mapped))
            
        por_coluna[col].append((i, el))
        
    indices_individuais = set()
    if len(set(l for _, l in mapeados_por_letra)) >= 3:
        for idx, _ in mapeados_por_letra:
            indices_individuais.add(idx)

    for col, items in por_coluna.items():
        for i, el in items:
            similar_group = []
            w_el, h_el = el["rect"].width, el["rect"].height
            if w_el <= 0 or h_el <= 0:
                continue
            for j, other_el in items:
                w_other, h_other = other_el["rect"].width, other_el["rect"].height
                if abs(w_other - w_el) / w_el < 0.3 and abs(h_other - h_el) / h_el < 0.3:
                    similar_group.append(j)
            if len(similar_group) >= 3:
                for idx in similar_group:
                    indices_individuais.add(idx)
    return indices_individuais


def validar_e_abrir_pdf(pdf_path, tipo_doc="Prova"):
    """
    Valida a integridade do arquivo PDF antes de prosseguir com qualquer processamento.
    Lança ValueError ou FileNotFoundError se o arquivo:
    - Não existir
    - Estiver vazio (0 bytes)
    - Não possuir o cabeçalho PDF válido (%PDF-)
    - Estiver corrompido e não puder ser aberto pelo PyMuPDF
    - Estiver criptografado / protegido por senha
    - Não possuir páginas válidas
    """
    if not pdf_path or not os.path.exists(pdf_path):
        raise FileNotFoundError(f"{tipo_doc} não encontrado: '{pdf_path}'")

    tamanho = os.path.getsize(pdf_path)
    if tamanho == 0:
        raise ValueError(f"O arquivo de {tipo_doc.lower()} está vazio ou corrompido (0 bytes): '{os.path.basename(pdf_path)}'.")

    # Validação do cabeçalho PDF
    try:
        with open(pdf_path, "rb") as f:
            header = f.read(1024)
            if b"%PDF-" not in header:
                raise ValueError(f"O arquivo '{os.path.basename(pdf_path)}' não é um documento PDF válido (cabeçalho '%PDF-' ausente).")
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Erro ao ler os bytes do arquivo de {tipo_doc.lower()}: {str(e)}")

    doc = None
    try:
        doc = fitz.open(pdf_path)
    except Exception as e:
        raise ValueError(f"O arquivo de {tipo_doc.lower()} está corrompido ou ilegível: {str(e)}")

    try:
        if doc.is_encrypted:
            doc.close()
            raise ValueError(f"O arquivo de {tipo_doc.lower()} está protegido por senha/criptografado e não pode ser processado.")

        if doc.page_count == 0:
            doc.close()
            raise ValueError(f"O arquivo de {tipo_doc.lower()} não possui páginas válidas para extração.")

        try:
            _ = doc[0].rect
        except Exception as e:
            doc.close()
            raise ValueError(f"O arquivo de {tipo_doc.lower()} possui estrutura corrompida: {str(e)}")
    except Exception:
        if doc:
            try:
                doc.close()
            except Exception:
                pass
        raise

    return doc

def extrair_pdf(pdf_path):
    doc = validar_e_abrir_pdf(pdf_path, tipo_doc="Prova")
    paginas = []
    for page_num, page in enumerate(doc):
        paginas.append({
            "numero": page_num,
            "page": page
        })
    return paginas, doc

def extrair_texto(paginas, imagens=None):
    if imagens is None:
        imagens = []
    texto = ""
    imgs_por_pagina = {}
    for img in imagens:
        p = img["pagina"]
        if p not in imgs_por_pagina:
            imgs_por_pagina[p] = []
        imgs_por_pagina[p].append(img)

    for p in paginas:
        page_num = p["numero"]
        page = p["page"]
        page_width = page.rect.width
        mid_x = page_width / 2
        page_imgs = imgs_por_pagina.get(page_num, [])

        elementos_esquerda = []
        elementos_direita = []

        layout_coluna_unica, y_top_split = analisar_layout_pagina(page, mid_x)
        left_lines, right_lines = linhas_por_coluna(page, mid_x)
        for line in left_lines:
            elementos_esquerda.append({
                "tipo": "texto",
                "y": line["y"],
                "conteudo": line["texto"].strip()
            })
        for line in right_lines:
            elementos_direita.append({
                "tipo": "texto",
                "y": line["y"],
                "conteudo": line["texto"].strip()
            })

        labels_pagina = encontrar_labels_alternativas(page, mid_x)

        for img in page_imgs:
            img_x = img.get("x", 0)
            img_y = img["y"]
            img_w = img.get("largura", 0)
            centro_x = img_x + img_w / 2
            if layout_coluna_unica or (y_top_split > 0 and img_y < y_top_split):
                coluna_img = "esquerda"
            else:
                coluna_img = "esquerda" if centro_x < mid_x else "direita"
            
            # P2: se a imagem está mapeada para uma alternativa, omitimos a inserção no texto do enunciado
            letra_mapped = map_image(img_y, img_x, mid_x, labels_pagina, img_w=img_w, page=page)
            if letra_mapped is not None and letra_mapped != "enunciado":
                continue

            target_els = elementos_esquerda if coluna_img == "esquerda" else elementos_direita
            adj_y = img_y
            for el_t in target_els:
                if el_t["tipo"] == "texto" and re.search(r"QUEST[ÃA]O\s+\d+|^\s*\d{1,2}\.\s*(?:[A-Za-zÀ-ÿ\"“'\(!]|\Z)", el_t["conteudo"], re.IGNORECASE):
                    if el_t["y"] - 30.0 <= adj_y <= el_t["y"] + 2.0:
                        adj_y = el_t["y"] + 1.0
                        break
            for el_t in target_els:
                if el_t["tipo"] == "texto" and ("resolução (será considerado" in el_t["conteudo"].lower() or "resolucao (sera considerado" in el_t["conteudo"].lower()):
                    if adj_y >= el_t["y"] - 5.0:
                        adj_y = el_t["y"] - 1.0
                    break
            el_img = {
                "tipo": "imagem",
                "y": adj_y,
                "conteudo": f'\n\n![figura]({IMG_REL_PREFIX}{os.path.basename(img["arquivo"])})\n\n'
            }
            target_els.append(el_img)

        elementos_esquerda.sort(key=lambda x: x["y"])
        elementos_direita.sort(key=lambda x: x["y"])

        for el in elementos_esquerda + elementos_direita:
            if el["tipo"] == "texto":
                texto += el["conteudo"] + "\n"
            else:
                texto += el["conteudo"]

    return texto

def gerar_nome(output_dir, prefixo, page_index, tipo, idx, ext):
    pref = f"{prefixo}_" if prefixo else ""
    return os.path.join(output_dir, f"{pref}p{page_index}_{tipo}{idx}.{ext}")

def converter_para_webp(caminho_original: str) -> str:
    """Converte uma imagem para WebP, deleta o original e retorna o novo caminho."""
    caminho_webp = os.path.splitext(caminho_original)[0] + ".webp"
    try:
        with Image.open(caminho_original) as img:
            img.save(caminho_webp, "WEBP", quality=85)
        if os.path.exists(caminho_original):
            os.remove(caminho_original)
        return caminho_webp
    except Exception as e:
        print(f"[Aviso] Falha ao converter {os.path.basename(caminho_original)} para WebP: {e}")
        return caminho_original

def coluna(rect, mid_x):
    """Classificação de coluna mais restritiva."""
    largura_total = rect.width
    if largura_total <= 0:
        return "E"
    parte_esq = max(0.0, min(mid_x, rect.x1) - rect.x0)
    parte_dir = max(0.0, rect.x1 - max(mid_x, rect.x0))
    if parte_esq > largura_total * 0.2 and parte_dir > largura_total * 0.2:
        return "C"
    centro = (rect.x0 + rect.x1) / 2
    return "E" if centro < mid_x else "D"

def mesma_coluna(r1, r2, mid_x):
    """Elementos só podem ser agrupados se estiverem na mesma coluna (ou cruzando o meio)."""
    c1, c2 = coluna(r1, mid_x), coluna(r2, mid_x)
    if c1 == "C" or c2 == "C":
        return True
    return c1 == c2

def extrair_imagens(doc, output_dir="imgs", prefixo=""):
    os.makedirs(output_dir, exist_ok=True)
    imagens = []

    for page_index, page in enumerate(doc):
        if page_index == 0 or (page_index == 1 and len(doc) > 6):
            continue
        page_raw_txt = page.get_text("text").strip()
        if len(page_raw_txt) < 35:
            continue
        page_raw_low = page_raw_txt.lower()
        if ("resolução (será" not in page_raw_low
                and "resolucao (sera" not in page_raw_low
                and not re.search(r"quest[ãa]o\s+\d+", page_raw_low)):
            if any(re.match(r"^\s*(?:prova\s+de\s+)?reda[çc][ãa]o\b", ln.strip(), re.IGNORECASE) for ln in page_raw_txt.splitlines()):
                continue
        page_height = page.rect.height
        margin_top = page_height * 0.1
        margin_bottom = page_height * 0.9
        mid_x = page.rect.width / 2
        layout_coluna_unica, _ = analisar_layout_pagina(page, mid_x)

        # Coletar posições Y inferiores dos cabeçalhos de questão na página e faixas de cabeçalho "Resolução" (2ª fase)
        headers_y1 = []
        res_y_ranges = []
        d_page = page.get_text("dict")
        for b_hdr in d_page["blocks"]:
            if b_hdr["type"] == 0:
                for line_hdr in b_hdr["lines"]:
                    t_hdr = "".join(s["text"] for s in line_hdr["spans"]).strip()
                    t_hdr_low = t_hdr.lower()
                    if "resolução" in t_hdr_low or "resolucao" in t_hdr_low:
                        res_y_ranges.append((line_hdr["bbox"][1], line_hdr["bbox"][3]))
                    if any(w in t_hdr_low for w in ("rascunho", "rascu", "cunho")) and line_hdr["bbox"][1] > page_height * 0.75:
                        margin_bottom = min(margin_bottom, line_hdr["bbox"][1] - 45)
                    if re.search(r"QUEST[ÃA]O\s+\d+|^\s*\d{1,2}\.\s*(?:[A-Za-zÀ-ÿ\"“'\(!]|\Z)", t_hdr, re.IGNORECASE):
                        headers_y1.append(line_hdr["bbox"][3])
        if res_y_ranges:
            margin_bottom = min(margin_bottom, page_height * 0.86)
        if not headers_y1 and not res_y_ranges and "quest" not in page_raw_low:
            continue

        # 1. Coleta e agrupamento preliminar de desenhos vetoriais (threshold 30px)
        drawings = page.get_drawings()
        rects_vetoriais = []
        frac_lines = []

        # Pré-coleta linhas puramente verticais (w == 0, h >= 8) para detectar grades/tabelas vetoriais
        # sem capturar sublinhados isolados de texto.
        grid_margin_top = page_height * 0.045
        grid_margin_bottom = page_height * 0.97 if not res_y_ranges else margin_bottom
        vert_grid_lines = []
        for d in drawings:
            r0 = d["rect"]
            if r0.width < 1.0 and 8.0 <= r0.height <= 220.0:
                if not (r0.y1 <= grid_margin_top or r0.y0 >= grid_margin_bottom):
                    if not (r0.x0 > page.rect.width - 45):
                        vert_grid_lines.append(fitz.Rect(r0.x0 - 2.0, r0.y0 - 2.0, r0.x1 + 2.0, r0.y1 + 2.0))

        for d in drawings:
            r = d["rect"]
            is_grid_line = False
            if r.is_empty:
                if r.width < 1.0 and 8.0 <= r.height <= 220.0:
                    r = fitz.Rect(r.x0 - 0.5, r.y0, r.x1 + 0.5, r.y1)
                    is_grid_line = True
                elif r.height < 1.0 and 8.0 <= r.width <= 220.0 and vert_grid_lines:
                    r_probe = fitz.Rect(r.x0 - 2.0, r.y0 - 2.0, r.x1 + 2.0, r.y1 + 2.0)
                    if any(v.intersects(r_probe) for v in vert_grid_lines):
                        r = fitz.Rect(r.x0, r.y0 - 0.5, r.x1, r.y1 + 0.5)
                        is_grid_line = True
                    else:
                        continue
                else:
                    continue
            if is_grid_line:
                if r.y1 <= grid_margin_top or r.y0 >= grid_margin_bottom:
                    continue
            else:
                if r.y1 <= margin_top or (r.y0 < page_height * 0.095 and r.y1 < page_height * 0.14) or r.y0 >= margin_bottom:
                    continue
            # Ignorar faixas verticais estreitas de margem e linhas divisórias de página/coluna
            if r.x0 > page.rect.width - 45 and r.width < 25:
                continue
            if (r.width < 3 and r.height > 220) or (r.height < 3 and r.width > 220):
                continue
            # Ignorar a moldura externa da caixa de Resolução e a tarja horizontal do título Resolução
            if res_y_ranges:
                min_ry0 = min(ry0 for ry0, _ in res_y_ranges)
                if r.width > 400 and (r.height > 180 or r.height < 35) and r.y0 >= min_ry0 - 15:
                    continue
                if r.y0 >= min_ry0 - 15 and (r.x1 < 60 or r.x0 > page.rect.width - 60 or r.y0 > page_height * 0.84):
                    continue
                if any(r.y0 <= ry1 + 6 and r.y1 >= ry0 - 6 and r.height < 35 for ry0, ry1 in res_y_ranges):
                    continue

            # Ignorar tarja cinza do cabeçalho da questão
            txt_r = page.get_text("text", clip=r).strip()
            if "QUESTÃO" in txt_r.upper() or re.search(r"QUEST[ÃA]O\s+\d+|^\s*\d+\.\s+[A-Za-zÀ-ÿ]", txt_r, re.IGNORECASE):
                continue

            # Detectar linhas de fração matemáticas (linhas horizontais finas que não fazem parte de grade/tabela)
            if not is_grid_line and 0.3 <= r.height <= 3.0 and 8 <= r.width <= 150:
                frac_lines.append(r)
                continue

            if not is_grid_line and r.width < 4 and r.height < 4:
                continue
            rects_vetoriais.append(r)

        formula_rects = []
        # Tratar fórmulas matemáticas com linhas de fração
        if frac_lines:
            frac_groups = []
            for fl in frac_lines:
                merged = False
                for fg in frac_groups:
                    if abs(fl.y0 - fg.y0) < 60 and abs(fl.x0 - fg.x0) < 100:
                        fg |= fl
                        merged = True
                        break
                if not merged:
                    frac_groups.append(fitz.Rect(fl))
            for fg in frac_groups:
                f_rect = fitz.Rect(
                    max(0, fg.x0 - 15),
                    max(margin_top, fg.y0 - 25),
                    min(page.rect.width, fg.x1 + 15),
                    min(margin_bottom, fg.y1 + 25)
                )
                rects_vetoriais.append(f_rect)
                formula_rects.append(f_rect)

        grouped_drawings = []
        if rects_vetoriais:
            for r in rects_vetoriais:
                to_merge = []
                for m in grouped_drawings:
                    if not layout_coluna_unica and not mesma_coluna(m, r, mid_x):
                        continue
                    expanded = fitz.Rect(m.x0 - 30, m.y0 - 30, m.x1 + 30, m.y1 + 30)
                    if expanded.intersects(r):
                        to_merge.append(m)
                if to_merge:
                    union_rect = fitz.Rect(r)
                    for m in to_merge:
                        union_rect = union_rect | m
                        grouped_drawings.remove(m)
                    grouped_drawings.append(union_rect)
                else:
                    grouped_drawings.append(fitz.Rect(r))

        # Filtrar drawings válidos antes de checar sobreposição com imagens raster
        valid_drawings = []
        for m in grouped_drawings:
            if res_y_ranges:
                min_ry0 = min(ry0 for ry0, _ in res_y_ranges)
                if m.width > 420 and m.height > 200 and m.y0 >= min_ry0 - 15:
                    continue
            if m.width >= 25 and m.height >= 25:
                eh_formula = any(m.intersects(fr) for fr in formula_rects)
                if not eh_formula and drawing_eh_texto(page, m):
                    continue
                valid_drawings.append(m)

        # 2. Coleta de elementos visuais candidatos
        elementos_visuais = []
        imgs_na_pagina = page.get_images(full=True)
        seen_raster_rects = set()

        for i, img in enumerate(imgs_na_pagina):
            xref = img[0]
            smask = img[1] if len(img) > 1 else 0
            try:
                base = doc.extract_image(xref)
                if base and (base.get("width", 0) < 10 or base.get("height", 0) < 10):
                    continue
            except Exception:
                continue

            rects = page.get_image_rects(xref)
            if not rects:
                continue
            for r in rects:
                if r.y1 <= margin_top or r.y0 >= margin_bottom:
                    continue
                if r.x0 > page.rect.width - 45 and r.width < 25:
                    continue
                if res_y_ranges and any(r.y0 <= ry1 + 6 and r.y1 >= ry0 - 6 and r.height < 35 for ry0, ry1 in res_y_ranges):
                    continue
                txt_clip_r = page.get_text("text", clip=r).strip().lower()
                if any(w in txt_clip_r for w in ("rascunho", "rascu", "resolução (será", "resolucao (sera")):
                    continue
                r_key = (round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1))
                if r_key in seen_raster_rects:
                    continue
                seen_raster_rects.add(r_key)

                sobrepoe_desenho = False
                for m in valid_drawings:
                    intersection = r & m
                    if not intersection.is_empty:
                        overlap_ratio = intersection.get_area() / r.get_area()
                        if overlap_ratio > 0.85:
                            sobrepoe_desenho = True
                            break
                if sobrepoe_desenho:
                    continue
                elementos_visuais.append({
                    "rect": r,
                    "tipo": "raster",
                    "xref": xref,
                    "smask": smask,
                    "idx": len(elementos_visuais),
                    "idx_orig": len(elementos_visuais)
                })

        for idx, m in enumerate(valid_drawings):
            elementos_visuais.append({
                "rect": m,
                "tipo": "drawing",
                "idx": idx,
                "idx_orig": len(elementos_visuais)
            })

        # 3. Agrupamento por proximidade (threshold 40px), respeitando colunas
        mid_x = page.rect.width / 2
        labels_pagina = encontrar_labels_alternativas(page, mid_x)
        indices_individuais = detectar_padrao_alternativas(elementos_visuais, mid_x, labels_pagina, page=page)

        grupos = []
        for el in elementos_visuais:
            if el["idx_orig"] in indices_individuais:
                grupos.append([el])
                continue

            grupos_intersetados = []
            for g in grupos:
                contem_individual = any(g_el["idx_orig"] in indices_individuais for g_el in g)
                if contem_individual:
                    continue

                proximo = False
                for g_el in g:
                    if not layout_coluna_unica and not mesma_coluna(g_el["rect"], el["rect"], mid_x):
                        continue
                    r_expandido = fitz.Rect(
                        g_el["rect"].x0 - 40,
                        g_el["rect"].y0 - 40,
                        g_el["rect"].x1 + 40,
                        g_el["rect"].y1 + 40
                    )
                    if r_expandido.intersects(el["rect"]):
                        proximo = True
                        break
                if proximo:
                    grupos_intersetados.append(g)
            if grupos_intersetados:
                novo_grupo = [el]
                for g in grupos_intersetados:
                    novo_grupo.extend(g)
                    grupos.remove(g)
                grupos.append(novo_grupo)
            else:
                grupos.append([el])

        # Validação pós-agrupamento: desfazer grupos muito largos (largura > 60% da página)
        elementos_para_processar = []
        for g in grupos:
            if len(g) >= 2:
                union_rect = fitz.Rect(g[0]["rect"])
                for el in g[1:]:
                    union_rect = union_rect | el["rect"]
                if not layout_coluna_unica and union_rect.width > page.rect.width * 0.6:
                    # Desfazer grupo
                    for el in g:
                        elementos_para_processar.append([el])
                else:
                    elementos_para_processar.append(g)
            else:
                elementos_para_processar.append(g)

        # 4. Renderizar e salvar
        group_idx = 0
        for g in elementos_para_processar:
            if not g:
                continue
            u_chk = fitz.Rect(g[0]["rect"])
            for el_c in g[1:]:
                u_chk |= el_c["rect"]
            if u_chk.width < 15 or u_chk.height < 12 or (u_chk.width > 200 and u_chk.height < 25) or (res_y_ranges and u_chk.width > 420 and u_chk.height > 200 and u_chk.y0 >= min(ry0 for ry0, _ in res_y_ranges) - 15):
                continue
            if len(g) >= 2:
                union_rect = fitz.Rect(g[0]["rect"])
                for el in g[1:]:
                    union_rect = union_rect | el["rect"]
                padding = 5
                margin_top_context = 10  # P3: Reduzido de 30 para 10
                top_limit = 0
                if headers_y1:
                    headers_acima = [hy for hy in headers_y1 if hy <= union_rect.y0 + 2]
                    if headers_acima:
                        top_limit = max(headers_acima) + 1
                m_padded = fitz.Rect(
                    max(0, union_rect.x0 - padding),
                    max(top_limit, union_rect.y0 - margin_top_context),
                    min(page.rect.width, union_rect.x1 + padding),
                    min(page.rect.height, union_rect.y1 + padding)
                )
                if m_padded.width <= 0 or m_padded.height <= 0:
                    continue
                nome_temp = gerar_nome(output_dir, prefixo, page_index, "group", group_idx, "png")
                matrix = fitz.Matrix(2, 2)
                pix = page.get_pixmap(clip=m_padded, matrix=matrix)
                if pix.width <= 0 or pix.height <= 0:
                    continue
                pix.save(nome_temp)
                nome_webp = converter_para_webp(nome_temp)
                imagens.append({
                    "pagina": page_index,
                    "y": m_padded.y0,
                    "x": m_padded.x0,
                    "largura": m_padded.width,
                    "arquivo": nome_webp
                })
                group_idx += 1
            else:
                el = g[0]
                if el["tipo"] == "raster":
                    usar_pixmap = el.get("smask", 0) > 0
                    base = None
                    if not usar_pixmap:
                        try:
                            base = doc.extract_image(el["xref"])
                            if not base or "image" not in base:
                                usar_pixmap = True
                            else:
                                import io
                                with Image.open(io.BytesIO(base["image"])) as im_chk:
                                    if im_chk.mode in ("RGBA", "LA") or "transparency" in im_chk.info:
                                        usar_pixmap = True
                                    else:
                                        gray_chk = im_chk.convert("L")
                                        extrema = gray_chk.getextrema()
                                        st_chk = ImageStat.Stat(gray_chk)
                                        if extrema[1] == 0 or (extrema[1] - extrema[0] <= 10) or st_chk.mean[0] < 35.0 or st_chk.stddev[0] < 8.0:
                                            usar_pixmap = True
                        except Exception:
                            usar_pixmap = True

                    if usar_pixmap:
                        nome_temp = gerar_nome(output_dir, prefixo, page_index, "img", el["idx"], "png")
                        pix = page.get_pixmap(clip=el["rect"], matrix=fitz.Matrix(2, 2), alpha=False)
                        if pix.width <= 0 or pix.height <= 0:
                            continue
                        pix.save(nome_temp)
                        try:
                            with Image.open(nome_temp) as im_pix:
                                gray_p = im_pix.convert("L")
                                ex_p = gray_p.getextrema()
                                st_p = ImageStat.Stat(gray_p)
                                if (ex_p[1] - ex_p[0] <= 10) or st_p.stddev[0] < 5.0:
                                    os.remove(nome_temp)
                                    continue
                        except Exception:
                            pass
                    else:
                        nome_temp = gerar_nome(output_dir, prefixo, page_index, "img", el["idx"], base["ext"])
                        with open(nome_temp, "wb") as f:
                            f.write(base["image"])

                    nome_webp = converter_para_webp(nome_temp)
                    imagens.append({
                        "pagina": page_index,
                        "y": el["rect"].y0,
                        "x": el["rect"].x0,
                        "largura": el["rect"].width,
                        "arquivo": nome_webp
                    })
                else:
                    padding = 5
                    m = el["rect"]
                    top_limit = 0
                    if headers_y1:
                        headers_acima = [hy for hy in headers_y1 if hy <= m.y0 + 2]
                        if headers_acima:
                            top_limit = max(headers_acima) + 1
                    m_padded = fitz.Rect(
                        max(0, m.x0 - padding),
                        max(top_limit, m.y0 - padding),
                        min(page.rect.width, m.x1 + padding),
                        min(page.rect.height, m.y1 + padding)
                    )
                    if m_padded.width <= 0 or m_padded.height <= 0:
                        continue
                    nome_temp = gerar_nome(output_dir, prefixo, page_index, "drawing", el["idx"], "png")
                    matrix = fitz.Matrix(2, 2)
                    pix = page.get_pixmap(clip=m_padded, matrix=matrix)
                    if pix.width <= 0 or pix.height <= 0:
                        continue
                    pix.save(nome_temp)
                    nome_webp = converter_para_webp(nome_temp)
                    imagens.append({
                        "pagina": page_index,
                        "y": m_padded.y0,
                        "x": m_padded.x0,
                        "largura": m_padded.width,
                        "arquivo": nome_webp
                    })

    return imagens

