from flask import Flask, render_template, request, session, send_file, send_from_directory, abort
from werkzeug.utils import safe_join
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
import os
import fitz
import base64
import re
import magic
import requests
import uuid

class ResourceExhausted(Exception):
    pass

class InvalidArgument(Exception):
    pass
import sys
import json
import shutil
from collections import defaultdict
import math
from PIL import Image # Importa a biblioteca Pillow para manipulação de imagens
from io import BytesIO # Para lidar com bytes de imagem na memória
from itertools import zip_longest # Para a geração do LaTeX
import threading
import time
try:
    from weasyprint import HTML, CSS
    WEASYPRINT_AVAILABLE = True
except Exception as e:
    import sys
    print(f"AVISO: WeasyPrint/GTK+ não pôde ser carregado. A geração de PDF estará indisponível. Detalhes: {e}", file=sys.stderr)
    WEASYPRINT_AVAILABLE = False

STATUS_LOCK = threading.Lock()
app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'a_default_secret_key_for_development')
app.config['SESSION_FOLDER'] = 'sessions'

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per day", "50 per hour"]
)

# Define a instrução de sistema que transforma o LLM em um tradutor literário.
SYSTEM_INSTRUCTION = (
    "You are a professional Brazilian Portuguese literary translator specializing in Japanese light novels. "
    "Your goal is to produce a translation that is indistinguishable from human-translated work. "
    "Ensure the tone, character voices, specific light novel terminology, and cultural nuances are perfectly rendered "
    "in natural, modern Brazilian Portuguese. Avoid literal word-for-word translation; prioritize fluency and contextual accuracy."
    "Maintain the structure and order of the paragraphs exactly."
    
    # --- NOVO CONTEÚDO ADICIONADO ---
    "IMPORTANT: You are translating a work of FICTION. This includes narrative descriptions and character dialogue. "
    "Any text that might seem sensitive, controversial, violent, or intense is part of this fictional context. "
    "You MUST translate all text faithfully as part of the fictional narrative, not as a real-world statement."
)

# Esquema JSON obrigatório para garantir que a saída seja uma lista 1:1 dos parágrafos traduzidos.
TRANSLATION_SCHEMA = {
    "type": "ARRAY",
    "description": "A list of strings, where each string is the translated paragraph corresponding to the input list.",
    "items": {"type": "STRING"}
}


def parse_pdf(filepath):
    print(f"--- Iniciando Smart Parsing (v5 - Filtro Vazio + PNG) para: {filepath} ---", file=sys.stderr)
    doc = fitz.open(filepath)

    chapter_pattern = re.compile(r'^(Chapter\s+\d+|Interlude|Prologue|Epilogue):?', re.IGNORECASE)

    potential_titles = []

    # --- FASE 1: Scan ---
    # Encontra todos os blocos que podem ser um título E anota o tamanho da fonte.
    print("FASE 1: Procurando por títulos potenciais e tamanhos de fonte...", file=sys.stderr)
    for page_num in range(len(doc)):
        page = doc.load_page(page_num)
        # Extrai blocos com flags=4 para manter a ordem original
        blocks = page.get_text("dict", flags=4)["blocks"]

        for i, block in enumerate(blocks):
            block_text = ""
            font_size = 0
            if "lines" in block and block["lines"]:
                # Pega o texto da primeira linha para o match
                first_line_text = ""
                try:
                    # Tenta pegar o texto e tamanho da fonte do primeiro span da primeira linha
                    first_span = block["lines"][0]["spans"][0]
                    font_size = first_span["size"]
                    # Constrói o texto completo do bloco para referência, se necessário depois
                    for line in block["lines"]:
                        for span in line["spans"]:
                           block_text += span["text"]
                        block_text += "\n" # Mantém quebras de linha originais
                    first_line_text = block_text.split('\n', 1)[0].strip() # Pega apenas a primeira linha
                except (IndexError, KeyError):
                    continue # Bloco mal formado ou sem spans/linhas

                block_text = block_text.strip() # Texto completo do bloco

                # --- CORREÇÃO: Verifica se o bloco *começa* com o padrão ---
                match = chapter_pattern.match(first_line_text) # Usa match() para início da string

                if match:
                    # Extrai o título completo do bloco, removendo possíveis novas linhas extras
                    title_text = block_text.replace('\n', ' ').strip()
                    potential_titles.append({
                        "title": title_text,
                        "full_block_text": block_text, # Guarda o texto completo para depuração/referência
                        "page_num": page_num,
                        "y_coord": block['bbox'][1], # Posição Y na página
                        "block_index": i, # Índice do bloco na página
                        "size": font_size
                    })

    if not potential_titles:
        print("ERRO: Nenhum título potencial encontrado com o padrão (Chapter X, Prologue, etc.).", file=sys.stderr)
        return []

    print(f"Encontrados {len(potential_titles)} títulos potenciais.", file=sys.stderr)
    # for pt in potential_titles:
    #     print(f"  - '{pt['title']}' (Fonte: {pt['size']:.2f}, Pág: {pt['page_num']}, Bloco: {pt['block_index']})")


    # --- FASE 2: Análise de Fonte ---
    # Encontra o maior tamanho de fonte usado para um título.
    max_size = 0
    if potential_titles:
         # Usa math.ceil para arredondar para cima, tratando pequenas variações
        font_sizes = [math.ceil(t['size']) for t in potential_titles]
        if font_sizes:
            max_size = max(font_sizes)

    print(f"FASE 2: Tamanho máximo (arredondado) da fonte do título detectado: {max_size}", file=sys.stderr)

    # --- FASE 3: Filtro ---
    # Filtra, mantendo apenas os títulos que usam a fonte grande (ou muito próxima)
    # Usar >= max_size diretamente pode ser muito restritivo, permitir pequena margem.
    real_titles = [t for t in potential_titles if math.ceil(t['size']) >= max_size * 0.95]

    # Ordena os títulos reais pela ordem do documento (página, depois índice do bloco)
    real_titles.sort(key=lambda t: (t['page_num'], t['block_index']))

    print(f"FASE 3: Filtrado para {len(real_titles)} títulos reais (capítulos).", file=sys.stderr)
    if not real_titles:
        print("ERRO: Títulos reais não puderam ser determinados após filtro de fonte.", file=sys.stderr)
        # Fallback: Se o filtro falhar, talvez tentar usar todos os potenciais? Ou retornar erro.
        # Por segurança, vamos retornar erro para evitar processar o sumário.
        return []

    for i, title in enumerate(real_titles):
        print(f"  Capítulo Real {i+1}: '{title['title']}' (Pág: {title['page_num']}, Tamanho Real: {title['size']:.2f})", file=sys.stderr)


    # --- FASE 4: Extração de Conteúdo ---
    # Agora, extrai o conteúdo (texto e imagens) ENTRE os títulos reais.
    print("FASE 4: Extraindo conteúdo real dos capítulos...", file=sys.stderr)
    chapters = []

    for i, start_title in enumerate(real_titles):
        content_map = []

        # Define onde o capítulo termina:
        # Se houver um próximo capítulo, termina onde ele começa (mesma página, bloco anterior).
        # Se for o último capítulo, termina no fim do livro.
        end_marker_page = len(doc)
        end_marker_block_index = float('inf') # Infinito para garantir que leia até o fim se for o último

        if i + 1 < len(real_titles):
            next_title = real_titles[i+1]
            end_marker_page = next_title['page_num']
            end_marker_block_index = next_title['block_index']

        start_page = start_title['page_num']
        start_block_index = start_title['block_index']

        # Começa a ler a partir da página do título
        for page_num in range(start_page, len(doc)):
            # Se já passamos da página do *próximo* capítulo, paramos.
            if page_num > end_marker_page:
                break

            page = doc.load_page(page_num)

            # 1. Pega todas as imagens da página
            image_list = page.get_images(full=True)
            images_on_page = []
            img_y_coords_processed = set() # Para evitar duplicatas se bbox for igual
            for img_index, img in enumerate(image_list):
                xref = img[0]
                img_y = img[3] # Coordenada Y da imagem

                # Pula imagens que estão ANTES do título (na primeira página do capítulo)
                if page_num == start_page and img_y < start_title['y_coord']:
                    continue
                # Pula imagens que estão DEPOIS ou na mesma posição do próximo título (na página final do capítulo)
                if page_num == end_marker_page and img_y >= (real_titles[i+1]['y_coord'] if i + 1 < len(real_titles) else float('inf')):
                     continue

                # Evita processar a mesma imagem (baseado na coordenada Y, pode não ser perfeito)
                if img_y in img_y_coords_processed:
                    continue
                img_y_coords_processed.add(img_y)

                try:
                    base_image = doc.extract_image(xref)
                    image_bytes_original = base_image["image"]
                    image_ext_original = base_image["ext"]

                    # --- NOVO: Conversão de Imagem para PNG ---
                    # Carrega a imagem e salva como PNG na memória
                    img_stream = BytesIO(image_bytes_original)
                    try:
                        img_pil = Image.open(img_stream)
                        # Garante que a imagem esteja em RGB antes de salvar como PNG
                        if img_pil.mode in ('RGBA', 'P'): # Converte RGBA ou paleta para RGB
                            img_pil = img_pil.convert('RGB')
                        elif img_pil.mode != 'RGB':
                             # Tenta converter outros modos (ex: L para escala de cinza)
                            img_pil = img_pil.convert('RGB')

                        png_stream = BytesIO()
                        img_pil.save(png_stream, format="PNG")
                        image_bytes_png = png_stream.getvalue()
                        image_ext = "png" # Força a extensão para PNG

                        # Log apenas se a conversão for bem-sucedida
                        # print(f"Imagem {xref} (pág {page_num}) convertida para PNG.", file=sys.stderr)

                        image_filename = f"image_p{page_num}_b{start_block_index}_idx{img_index}.{image_ext}"
                        images_on_page.append({"filename": image_filename, "bytes": base64.b64encode(image_bytes_png).decode('utf-8'), "ext": image_ext, "y_coord": img_y})

                    except Exception as img_conv_e:
                        print(f"AVISO: Não foi possível converter imagem {xref} (pág {page_num}, ext:{image_ext_original}) para PNG: {img_conv_e}. Usando original.", file=sys.stderr)
                        # Salva a imagem original se a conversão falhar
                        image_filename = f"image_p{page_num}_b{start_block_index}_idx{img_index}.{image_ext_original}"
                        images_on_page.append({"filename": image_filename, "bytes": base64.b64encode(image_bytes_original).decode('utf-8'), "ext": image_ext_original, "y_coord": img_y})

                except Exception as e:
                    print(f"ERRO ao extrair ou processar imagem {xref} na pág {page_num}: {e}", file=sys.stderr)

            images_on_page.sort(key=lambda item: item['y_coord'])

            # 2. Pega todos os blocos de texto da página
            blocks = page.get_text("dict", flags=4)["blocks"] # flags=4 mantém ordem

            for block_idx, block in enumerate(blocks):
                block_y0 = block['bbox'][1] # Posição Y do bloco

                # Pula blocos que vêm ANTES ou SÃO o próprio título (na primeira página do capítulo)
                if page_num == start_page and block_idx <= start_block_index:
                    continue

                # Se chegamos ao bloco do PRÓXIMO título (na página final do capítulo), paramos.
                if page_num == end_marker_page and block_idx >= end_marker_block_index:
                    break # Para de ler blocos nesta página e vai para a próxima (que será > end_marker_page)

                # Insere imagens que vêm ANTES deste bloco de texto
                while images_on_page and images_on_page[0]['y_coord'] < block_y0:
                    img = images_on_page.pop(0)
                    content_map.append({"type": "image", "data": img['filename'], "bytes": img['bytes'], "ext": img['ext']})

                # Extrai o texto do bloco
                block_text = ""
                if "lines" in block:
                    for line in block["lines"]:
                        for span in line["spans"]:
                            # Adiciona espaço entre spans se não terminar/começar com espaço
                            if block_text and not block_text.endswith(' ') and not span["text"].startswith(' '):
                                block_text += " "
                            block_text += span["text"]
                        block_text += "\n" # Mantém quebras de linha entre linhas do PDF

                # Remove espaços extras no início/fim, mas mantém quebras de linha internas
                block_text_cleaned = block_text.strip() # Remove espaços/quebras no início/fim

                # --- Filtro de Bloco Vazio (Reforçado) ---
                if block_text_cleaned: # Só processa se houver conteúdo real
                    # Verifica se o bloco é um título interno (lógica mantida)
                    match_inner = chapter_pattern.match(block_text_cleaned.split('\n', 1)[0].strip())
                    if match_inner:
                        try:
                           inner_font_size = block["lines"][0]["spans"][0]["size"]
                           # Se for um padrão de capítulo E a fonte for grande, pode ser um erro - PULAR?
                           # Por ora, vamos incluir, mas logar um aviso. Pode precisar de ajuste fino.
                           if math.ceil(inner_font_size) >= max_size * 0.9:
                               print(f"AVISO: Bloco dentro do capítulo '{start_title['title']}' parece um título (Pág: {page_num}, Bloco: {block_idx}, Texto: '{match_inner.group(0)}'). Incluindo.", file=sys.stderr)
                        except:
                            pass

                    # Adiciona o bloco de texto LIMPO ao mapa
                    content_map.append({"type": "text", "data": block_text_cleaned})


            # Adiciona imagens restantes no final da página
            for img in images_on_page:
                 content_map.append({"type": "image", "data": img['filename'], "bytes": img['bytes'], "ext": img['ext']})

            # Sai do loop da página se chegamos à página final do capítulo
            if page_num == end_marker_page:
                break


        chapters.append({
            "title": start_title['title'],
            "content": content_map
        })
        print(f"Capítulo '{start_title['title']}' processado com {len(content_map)} itens de conteúdo (texto/imagem).", file=sys.stderr)

    if not chapters:
         print("ERRO: Nenhum conteúdo extraído para os capítulos detectados.", file=sys.stderr)
         return []

    print(f"--- Smart Parsing (v5) Completo. {len(chapters)} capítulos reais encontrados e processados. ---", file=sys.stderr)
    return chapters


def translate_text_blocks(text_blocks, api_key):
    if not api_key:
        raise ValueError("A chave da API do Gemini não foi configurada. Insira-a na página inicial ou configure a variável de ambiente.")

    # Garante que caracteres não-ASCII sejam tratados corretamente no JSON
    text_to_send = json.dumps(text_blocks, ensure_ascii=False)

    # Prompt simplificado, focando na tarefa e no formato JSON
    prompt = (
        "Translate the following array of English text blocks into fluent Brazilian Portuguese. "
        "The output MUST be a JSON array of strings, maintaining the exact one-to-one mapping and order of the input array. "
        "CRITICAL: Do NOT merge or drop any text blocks, even if they are very short (e.g., 'Okay.'). Every single input block must have a corresponding translated output block. "
        "Do not include any introductory text, explanations, or markdown formatting like ```json. Respond ONLY with the raw JSON array.\n\n"
        f"Input Text Blocks: {text_to_send}"
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key={api_key}"

    # Estrutura do payload REST correspondente ao SDK
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": prompt
                    }
                ]
            }
        ],
        "systemInstruction": {
            "parts": [
                {
                    "text": SYSTEM_INSTRUCTION
                }
            ]
        },
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": TRANSLATION_SCHEMA
        },
        "safetySettings": [
            {
                "category": "HARM_CATEGORY_HARASSMENT",
                "threshold": "BLOCK_NONE"
            },
            {
                "category": "HARM_CATEGORY_HATE_SPEECH",
                "threshold": "BLOCK_NONE"
            },
            {
                "category": "HARM_CATEGORY_SEXUALLY_EXPLICIT",
                "threshold": "BLOCK_NONE"
            },
            {
                "category": "HARM_CATEGORY_DANGEROUS_CONTENT",
                "threshold": "BLOCK_NONE"
            }
        ]
    }

    try:
        print(f"Enviando {len(text_blocks)} blocos de texto para a API REST Gemini (gemini-3.1-flash-lite)...", file=sys.stderr)
        
        headers = {"Content-Type": "application/json"}
        response = requests.post(url, json=payload, headers=headers)
        
        if response.status_code == 429:
            try:
                err_data = response.json()
                err_msg = err_data.get('error', {}).get('message', 'Rate limit exceeded')
            except:
                err_msg = "Rate limit exceeded"
            raise ResourceExhausted(f"ResourceExhausted: {err_msg}")
            
        if response.status_code == 400:
            try:
                err_data = response.json()
                err_msg = err_data.get('error', {}).get('message', 'Invalid argument')
            except:
                err_msg = "Invalid argument"
            raise InvalidArgument(f"InvalidArgument: {err_msg}")

        response.raise_for_status()
        
        response_json = response.json()
        
        # Extrai o texto da resposta
        try:
            candidates = response_json.get('candidates', [])
            if not candidates:
                raise ValueError("No translation candidates returned from the API.")
            
            # Verifica se foi bloqueado por segurança
            finish_reason = candidates[0].get('finishReason', 'STOP')
            if finish_reason == 'SAFETY' or finish_reason == 'RECITATION':
                raise ValueError(f"Content translation blocked by API: finishReason={finish_reason}")
                
            candidate_text = candidates[0]['content']['parts'][0]['text']
        except (KeyError, IndexError) as e:
            raise ValueError(f"Unexpected response structure from Gemini API: {e}. Response: {response_json}")

        # Tratamento de markdown residual (embora o prompt peça para evitar)
        translated_json_string = candidate_text.strip().lstrip('```json').rstrip('```').strip()

        # Tenta desserializar o JSON retornado.
        translated_data = json.loads(translated_json_string)

        # Extrai a lista de traduções (seja diretamente ou de um dict)
        translated_array = []
        if isinstance(translated_data, list):
            translated_array = translated_data
        elif isinstance(translated_data, dict) and "translations" in translated_data and isinstance(translated_data["translations"], list):
             translated_array = translated_data["translations"]
        else:
             raise ValueError("Translation model did not return a valid JSON array or the expected dict format.")

        # --- Validação e Correção Inteligente de Disparidade ---
        if len(translated_array) > len(text_blocks):
            print(f"AVISO: Disparidade detectada (Recebidos > Enviados). Sent={len(text_blocks)}, Received={len(translated_array)}. Tentando corrigir...", file=sys.stderr)
            diff = len(translated_array) - len(text_blocks)
            # Junta os últimos `diff + 1` blocos, que é a causa mais provável do problema
            stitched_block = " ".join(translated_array[-diff-1:])
            # Cria a lista corrigida
            corrected_array = translated_array[:-diff-1] + [stitched_block]

            # Valida novamente
            if len(corrected_array) == len(text_blocks):
                print("CORREÇÃO BEM-SUCEDIDA: Blocos extras foram juntados.", file=sys.stderr)
                return corrected_array
            else:
                # Se a correção falhar, lança o erro original
                error_msg = f"CRITICAL: Falha na correção da disparidade. Sent={len(text_blocks)}, Received={len(translated_array)}."
                raise ValueError(error_msg)

        elif len(translated_array) < len(text_blocks):
            # NOVO: Se recebermos MENOS blocos, também é um erro recuperável.
            # A API pode ter tido um problema. Vamos levantar um erro para que o loop de retentativa possa tentar novamente.
            error_msg = f"Disparidade recuperável detectada (Recebidos < Enviados). Sent={len(text_blocks)}, Received={len(translated_array)}. Tentando novamente..."
            print(f"AVISO: {error_msg}", file=sys.stderr)
            raise ValueError(error_msg) # Levanta ValueError para acionar a lógica de retentativa.

        else:
            print("Tradução JSON parseada com sucesso. Contagem de blocos corresponde.", file=sys.stderr)

        return translated_array

    except Exception as e:
        if isinstance(e, (ResourceExhausted, InvalidArgument)):
            raise e
        print(f"General REST API Error: {type(e).__name__}: {e}", file=sys.stderr)
        raise Exception(f"Translation failed: {e}")


def generate_html(chapter, translated_text_blocks, output_folder, session_id):
    """Gera o arquivo HTML combinando conteúdo original e tradução."""
    os.makedirs(output_folder, exist_ok=True)
    
    translated_iter = iter(translated_text_blocks)
    
    # O primeiro bloco traduzido é o título do capítulo
    try:
        translated_title = next(translated_iter)
        chapter['title'] = translated_title.strip()
    except StopIteration:
        pass
        
    print(f"Gerando HTML para '{chapter['title']}'...", file=sys.stderr)

    html_content = "<!DOCTYPE html>\n<html lang=\"pt-BR\">\n<head>\n"
    html_content += "    <meta charset=\"UTF-8\">\n"
    html_content += "    <meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">\n"
    html_content += f"    <title>{chapter['title']}</title>\n"
    html_content += f'    <link rel="stylesheet" href="/session/{session_id}/style.css">\n'
    html_content += "</head>\n<body>\n"
    html_content += f"    <h1>{chapter['title']}</h1>\n"

    image_save_errors = 0
    disparity_placeholders_added = 0

    original_content_iter = (item for item in chapter.get('content', []) if item.get('type') == 'text')

    for item in chapter.get('content', []):
        item_type = item.get('type')
        item_data = item.get('data')

        if item_type == 'text':
            try:
                translated_text = next(translated_iter)
                # Escapa HTML para segurança
                escaped_text = translated_text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                # Converte quebras de linha em <br>
                escaped_text = escaped_text.replace('\n', '<br>\n')
                html_content += f"    <p>{escaped_text.strip()}</p>\n"
            except StopIteration:
                print(f"ERRO DE DISPARIDADE (HTML Gen): Faltou tradução para o bloco original: '{item_data[:50]}...'.", file=sys.stderr)
                html_content += f"    <p style='color:red;'>[!! TRADUÇÃO FALTANDO !!]</p>\n"
                disparity_placeholders_added += 1

        elif item_type == 'image':
            image_filename = item_data
            image_bytes_b64 = item.get('bytes')
            if not image_filename or not image_bytes_b64:
                print(f"AVISO: Item de imagem inválido: {item}", file=sys.stderr)
                continue

            image_path = os.path.join(output_folder, image_filename)
            try:
                image_bytes = base64.b64decode(image_bytes_b64)
                with open(image_path, "wb") as f:
                    f.write(image_bytes)
                html_content += f'    <div class="image-container"><img src="/session/{session_id}/{image_filename}" alt="Image {image_filename}"></div>\n'
            except Exception as e:
                print(f"ERRO: Não foi possível salvar a imagem {image_filename}: {e}", file=sys.stderr)
                image_save_errors += 1

    remaining_translations = list(translated_iter)
    if remaining_translations:
        print(f"ERRO DE DISPARIDADE (HTML Gen): Sobraram {len(remaining_translations)} blocos traduzidos.", file=sys.stderr)
        html_content += "<div style='border: 2px solid red; padding: 10px; margin-top: 20px;'>\n"
        html_content += "<h3>[!! Blocos de Tradução Extras Encontrados !!]</h3>\n"
        for extra_text in remaining_translations:
            escaped_extra = extra_text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('\n', '<br>\n')
            html_content += f"<p>{escaped_extra.strip()}</p>\n"
        html_content += "</div>\n"
        disparity_placeholders_added += len(remaining_translations)

    html_content += "</body>\n</html>"

    safe_title = re.sub(r'[\\/*?:"<>|]', "", chapter['title']).replace(' ', '_')
    output_filename = f"{safe_title}.html"
    output_path = os.path.join(output_folder, output_filename)

    try:
        with open(output_path, "w", encoding='utf-8') as f:
            f.write(html_content)

        # Copia o style.css para a pasta da sessão
        shutil.copy('templates/style.css', os.path.join(output_folder, 'style.css'))

    except Exception as e:
        print(f"ERRO CRÍTICO ao salvar o arquivo HTML '{output_path}': {e}", file=sys.stderr)
        return None

    return output_path, output_filename


# --- Rotas Flask (com validações e reconstrução de path) ---

def cleanup_old_sessions():
    """Deletes session folders older than 24 hours unless a job is active."""
    sessions_folder = app.config['SESSION_FOLDER']
    if not os.path.isdir(sessions_folder):
        return

    now = time.time()
    twenty_four_hours = 24 * 60 * 60

    for session_id in os.listdir(sessions_folder):
        session_path = os.path.join(sessions_folder, session_id)
        if os.path.isdir(session_path):
            try:
                dir_age = now - os.stat(session_path).st_ctime
                if dir_age > twenty_four_hours:
                    job_status_path = os.path.join(session_path, 'job_status.json')
                    if os.path.exists(job_status_path):
                        try:
                            with open(job_status_path, 'r', encoding='utf-8') as f:
                                status_data = json.load(f)
                            # Skip cleanup if the job is still running
                            if status_data.get('status') not in ['COMPLETE', 'ERROR']:
                                print(f"Skipping cleanup for active session: {session_path}", file=sys.stderr)
                                continue
                        except (json.JSONDecodeError, IOError) as e:
                            print(f"Warning: Could not read job status for {session_path}, assuming it can be cleaned. Error: {e}", file=sys.stderr)

                    print(f"Cleaning up old session: {session_path}", file=sys.stderr)
                    shutil.rmtree(session_path)
            except Exception as e:
                print(f"Error during cleanup of session {session_path}: {e}", file=sys.stderr)

@app.route('/')
def index():
    # First, run cleanup
    cleanup_old_sessions()

    # Then, clear the current user's session from the cookie and file system
    session_id = session.get('session_folder')
    if session_id:
        session_folder_path = os.path.join(app.config['SESSION_FOLDER'], session_id)
        if os.path.isdir(session_folder_path):
            print(f"Clearing current session for new upload: {session_folder_path}", file=sys.stderr)
            try:
               shutil.rmtree(session_folder_path)
            except Exception as e:
               print(f"Error clearing session {session_folder_path}: {e}", file=sys.stderr)
    session.clear()

    has_api_key = bool(os.environ.get('GEMINI_API_KEY'))
    return render_template('index.html', has_api_key=has_api_key)

@app.route('/upload', methods=['POST'])
@limiter.limit("10 per hour")
def upload():
    session_id_old = session.get('session_folder')
    if session_id_old:
        session_folder_path_old = os.path.join(app.config['SESSION_FOLDER'], session_id_old)
        if os.path.isdir(session_folder_path_old):
            print(f"Limpando sessão antiga no upload: {session_folder_path_old}", file=sys.stderr)
            try:
               shutil.rmtree(session_folder_path_old)
            except Exception as e:
                 print(f"Erro ao limpar sessão antiga {session_folder_path_old} no upload: {e}", file=sys.stderr)
    session.clear()

    # --- NOVO CÓDIGO AQUI ---
    novel_title = request.form.get('novel_title', '').strip()
    if novel_title:
        session['novel_title'] = novel_title
    # --- FIM DO NOVO CÓDIGO ---

    api_key_from_env = os.environ.get('GEMINI_API_KEY')
    api_key = api_key_from_env or request.form.get('api_key', '').strip()
    if not api_key:
        print("ERRO DE UPLOAD: Chave API do Gemini não fornecida.", file=sys.stderr)
        return render_template('error.html', message="A chave da API do Gemini é obrigatória. Configure a variável de ambiente GEMINI_API_KEY ou insira-a no formulário da página inicial.")

    session['gemini_api_key'] = api_key

    session_id = str(uuid.uuid4())
    session_folder = os.path.join(app.config['SESSION_FOLDER'], session_id)
    try:
        os.makedirs(session_folder, exist_ok=True)
        session['session_folder'] = session_id # Salva apenas o ID
        print(f"Nova pasta de sessão criada: {session_folder}", file=sys.stderr)
    except Exception as e:
        print(f"ERRO CRÍTICO ao criar pasta de sessão {session_folder}: {e}", file=sys.stderr)
        return render_template('error.html', message=f"Erro interno ao iniciar a sessão: {e}")


    pdf_file = request.files.get('pdf_file')
    if not pdf_file or pdf_file.filename == '':
        return render_template('error.html', message="Nenhum arquivo PDF selecionado.")

    filename = pdf_file.filename
    safe_filename = re.sub(r'[^a-zA-Z0-9._-]', '_', filename)
    safe_filename = safe_filename.strip('._- ')
    if not safe_filename: safe_filename = "uploaded_file.pdf"
    if not safe_filename.lower().endswith(".pdf"):
        safe_filename = os.path.splitext(safe_filename)[0] + ".pdf"

    filepath = os.path.join(session_folder, safe_filename)
    try:
        pdf_file.save(filepath)
        print(f"Arquivo PDF salvo em: {filepath}", file=sys.stderr)

        # Validação de PDF Real
        mime_type = magic.from_file(filepath, mime=True)
        if mime_type != "application/pdf":
            print(f"ERRO DE UPLOAD: Arquivo inválido. Mime-type detectado: {mime_type}", file=sys.stderr)
            return render_template('index.html', error_message="Ficheiro inválido. Por favor, envie um PDF válido.")

    except Exception as e:
        print(f"ERRO ao salvar PDF '{filepath}': {e}", file=sys.stderr)
        return render_template('error.html', message=f"Erro ao salvar o arquivo PDF: {e}")


    try:
        chapters_data = parse_pdf(filepath)
    except fitz.fitz.FitzError as e:
         print(f"ERRO PyMuPDF ao parsear PDF: {e}", file=sys.stderr)
         return render_template('error.html', message=f"Erro ao ler o arquivo PDF. Pode estar corrompido ou ser um formato não suportado. Detalhe: {e}")
    except Exception as e:
        print(f"ERRO CRÍTICO no parse_pdf: {e}", file=sys.stderr)
        return render_template('error.html', message=f"Falha inesperada ao analisar a estrutura do PDF. O documento pode ser muito complexo. Erro: {e}")

    if not chapters_data:
        return render_template('error.html', message="Não foi possível detectar capítulos reais no PDF usando a análise de fonte. Verifique se o PDF tem títulos como 'Chapter X' ou 'Prologue' em fonte maior que o texto normal e o sumário.")

    json_path = os.path.join(session_folder, 'chapters.json')
    try:
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(chapters_data, f, ensure_ascii=False)
        print(f"Dados dos capítulos salvos em: {json_path}", file=sys.stderr)
    except Exception as e:
        print(f"ERRO ao salvar chapters.json: {e}", file=sys.stderr)
        return render_template('error.html', message="Erro interno ao salvar dados da sessão.")


    chapter_titles = [chapter['title'] for chapter in chapters_data]
    return render_template('chapters.html', chapters=chapter_titles)

def write_job_status(job_status_path, status_data):
    """Safely writes to the job_status.json file using a lock."""
    with STATUS_LOCK:
        try:
            with open(job_status_path, 'w', encoding='utf-8') as f:
                json.dump(status_data, f, ensure_ascii=False)
        except Exception as e:
            print(f"CRITICAL: Failed to write to job_status.json at {job_status_path}: {e}", file=sys.stderr)

def run_translation_job(session_folder, selected_chapter_indices, chapters, session_id, api_key):
    job_status_path = os.path.join(session_folder, 'job_status.json')
    chapters_done = []

    total_chapters = len(selected_chapter_indices)
    for i, index_str in enumerate(selected_chapter_indices):
        try:
            index = int(index_str)
            if not (0 <= index < len(chapters)):
                raise ValueError("Índice de capítulo fora do intervalo.")

            selected_chapter = chapters[index]
            chapter_title = selected_chapter.get('title', f'Capítulo Desconhecido {index}')

            text_blocks = [item['data'] for item in selected_chapter.get('content', []) if item.get('type') == 'text' and item.get('data', '').strip()]

            if not text_blocks:
                print(f"AVISO: Capítulo '{chapter_title}' pulado por não ter texto.", file=sys.stderr)
                continue

            # Prepara blocos de texto a serem traduzidos, inserindo o título no início
            # para que ele seja traduzido também.
            text_blocks_to_translate = [chapter_title] + text_blocks

            BATCH_SIZE = 30  # Tamanho do lote reduzido para maior confiabilidade
            total_batches = (len(text_blocks_to_translate) + BATCH_SIZE - 1) // BATCH_SIZE
            all_translated_blocks = []
            MAX_RETRIES = 3 # Número máximo de tentativas por lote

            for j in range(total_batches):
                batch_start = j * BATCH_SIZE
                batch_end = batch_start + BATCH_SIZE
                text_batch = text_blocks_to_translate[batch_start:batch_end]

                retries = 0
                success = False
                translated_batch = None

                while not success and retries < MAX_RETRIES:
                    try:
                        # Atualiza o status com progresso do lote
                        progress_message = f'Traduzindo capítulo {i+1} de {total_chapters}: "{chapter_title}" (Parte {j+1} de {total_batches})...'
                        if retries > 0:
                            progress_message += f' (Tentativa {retries + 1})'

                        percentage = int(((i + (j / total_batches)) / total_chapters) * 100)
                        write_job_status(job_status_path, {
                            'status': 'PROCESSING',
                            'message': progress_message,
                            'percentage': percentage
                        })

                        if api_key == 'dummy':
                            print(f"--- MODO DUMMY: Processando lote {j+1}/{total_batches} ---", file=sys.stderr)
                            translated_batch = ["(mock) " + block for block in text_batch]
                            time.sleep(1) # Simula tempo da API por lote
                        else:
                            print(f"--- API REAL: Enviando lote {j+1}/{total_batches} ({len(text_batch)} blocos) ---", file=sys.stderr)
                            translated_batch = translate_text_blocks(text_batch, api_key)
                            time.sleep(2) # Atraso para respeitar o rate limit da API

                        success = True # Se chegou aqui, a tradução foi bem-sucedida

                    except ResourceExhausted as e:
                        # É um erro de rate limit, então esperamos e tentamos o mesmo lote novamente.
                        # Isso não conta como uma "tentativa falha" da mesma forma que outros erros.
                        print(f"AVISO: Rate limit da API atingido. Aguardando para continuar...", file=sys.stderr)

                        # Tenta extrair o tempo de espera da mensagem de erro
                        retry_after_match = re.search(r'retry_delay {\s*seconds: (\d+)\s*}', str(e))

                        wait_time = 60 # Padrão de 60 segundos se não conseguir extrair
                        if retry_after_match:
                            wait_time = int(retry_after_match.group(1)) + 1 # Adiciona 1 segundo de buffer

                        # Atualiza o status para o frontend
                        wait_message = f'Limite da API atingido. Pausando por {wait_time} segundos...'
                        percentage = int(((i + (j / total_batches)) / total_chapters) * 100)
                        write_job_status(job_status_path, {
                            'status': 'PROCESSING',
                            'message': wait_message,
                            'percentage': percentage
                        })

                        time.sleep(wait_time)
                        # O 'continue' vai para a próxima iteração do 'while', tentando o mesmo lote novamente sem incrementar 'retries'.
                        continue

                    except Exception as batch_error:
                        error_str = str(batch_error)
                        
                        # --- NOVO: Detecta erro de conteúdo bloqueado ---
                        if "PROHIBITED_CONTENT" in error_str or "BlockReason" in error_str:
                            print(f"ERRO DE CONTEÚDO: Lote {j+1} bloqueado pela API (BlockReason). Inserindo placeholders.", file=sys.stderr)
                            # Insere placeholders para os blocos que falharam
                            translated_batch = ["[!! TRADUÇÃO BLOQUEADA PELA API (CONTEÚDO) !!]" for _ in text_batch]
                            success = True # Marca como "sucesso" para sair do loop de retentativa e continuar o job
                        # --- FIM DA NOVA LÓGICA ---
                        else:
                            # Lógica de retentativa original para outros erros (ex: timeout, erro de rede)
                            retries += 1
                            print(f"ERRO no lote {j+1}, tentativa {retries}/{MAX_RETRIES}: {batch_error}", file=sys.stderr)
                            if retries >= MAX_RETRIES:
                                # Se todas as tentativas falharem, tentamos traduzir bloco por bloco como fallback
                                print(f"ALERTA: Lote {j+1} falhou após {MAX_RETRIES} tentativas. Iniciando tradução bloco-por-bloco como fallback...", file=sys.stderr)
                                translated_batch = []
                                for b_idx, block in enumerate(text_batch):
                                    block_success = False
                                    block_retries = 0
                                    progress_message = f'Traduzindo capítulo {i+1} de {total_chapters}: "{chapter_title}" (Fallback bloco {b_idx+1} de {len(text_batch)})...'
                                    percentage = int(((i + (j / total_batches)) / total_chapters) * 100)
                                    write_job_status(job_status_path, {
                                        'status': 'PROCESSING',
                                        'message': progress_message,
                                        'percentage': percentage
                                    })
                                    while not block_success:
                                        try:
                                            if api_key == 'dummy':
                                                single_translated = ["(mock fallback) " + block]
                                            else:
                                                single_translated = translate_text_blocks([block], api_key)
                                            
                                            if single_translated and len(single_translated) == 1:
                                                translated_batch.append(single_translated[0])
                                            else:
                                                translated_batch.append(block) # Fallback para o original em inglês
                                            block_success = True
                                            time.sleep(1) # Pequeno atraso para rate limits
                                        except ResourceExhausted as rate_err:
                                            print("Rate limit atingido na tradução individual de fallback. Aguardando 60s...", file=sys.stderr)
                                            time.sleep(60)
                                        except Exception as single_err:
                                            block_retries += 1
                                            if block_retries >= 2: # No fallback, limitamos a 2 tentativas por bloco
                                                print(f"Falha persistente no bloco individual: {single_err}. Mantendo original em inglês.", file=sys.stderr)
                                                translated_batch.append(block) # Mantém original
                                                block_success = True
                                            else:
                                                print(f"Erro no bloco individual, tentativa {block_retries}: {single_err}. Tentando novamente...", file=sys.stderr)
                                                time.sleep(2)
                                success = True # Marca como sucesso para continuar para o próximo lote
                            else:
                                time.sleep(5) # Espera 5 segundos antes de tentar novamente

                if translated_batch:
                    all_translated_blocks.extend(translated_batch)

            html_filepath, html_filename = generate_html(selected_chapter, all_translated_blocks, session_folder, session_id)
            if html_filepath:
                chapters_done.append({
                    'title': selected_chapter['title'],
                    'html_path': html_filepath,
                    'filename': html_filename
                })

        except Exception as e:
            error_message = f"Erro ao processar o capítulo {index_str}: {e}"
            print(error_message, file=sys.stderr)
            write_job_status(job_status_path, {'status': 'ERROR', 'message': error_message})
            return

    # Finaliza
    write_job_status(job_status_path, {'status': 'COMPLETE', 'chapters': chapters_done})
    print("--- Trabalho de tradução em lote concluído com sucesso. ---", file=sys.stderr)

@app.route('/translate', methods=['POST'])
@limiter.limit("10 per hour")
def translate():
    session_id = session.get('session_folder')
    if not session_id:
        return render_template('error.html', message="Sessão inválida ou expirada.")

    session_folder = os.path.join(app.config['SESSION_FOLDER'], session_id)
    if not os.path.isdir(session_folder):
        return render_template('error.html', message="Pasta da sessão não encontrada.")

    json_path = os.path.join(session_folder, 'chapters.json')
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            chapters = json.load(f)
    except Exception as e:
        return render_template('error.html', message=f"Erro ao carregar dados da sessão: {e}")

    selected_indices = request.form.getlist('chapters')
    if not selected_indices:
        return render_template('error.html', message="Nenhum capítulo foi selecionado.")

    api_key = session.get('gemini_api_key') or os.environ.get('GEMINI_API_KEY')
    # Inicia o job em segundo plano
    job_thread = threading.Thread(target=run_translation_job, args=(session_folder, selected_indices, chapters, session_id, api_key), daemon=True)
    job_thread.start()

    return render_template('processing.html')

@app.route('/check_status')
@limiter.exempt
def check_status():
    session_id = session.get('session_folder')
    if not session_id:
        return {"status": "ERROR", "message": "Session not found."}

    session_folder = os.path.join(app.config['SESSION_FOLDER'], session_id)
    job_status_path = os.path.join(session_folder, 'job_status.json')

    try:
        with open(job_status_path, 'r', encoding='utf-8') as f:
            status_data = json.load(f)
        return status_data
    except FileNotFoundError:
        return {"status": "PENDING", "message": "Initializing job..."}
    except Exception as e:
        return {"status": "ERROR", "message": str(e)}


@app.route('/read')
def read():
    session_id = session.get('session_folder')
    if not session_id:
        return render_template('error.html', message="Sessão inválida ou expirada.")

    session_folder = os.path.join(app.config['SESSION_FOLDER'], session_id)
    job_status_path = os.path.join(session_folder, 'job_status.json')

    try:
        with open(job_status_path, 'r', encoding='utf-8') as f:
            status = json.load(f)

        if status.get('status') != 'COMPLETE':
            return render_template('error.html', message="A tradução ainda não foi concluída.")

        chapters = status.get('chapters', [])
        return render_template('read_index.html', chapters=chapters, session_id=session_id)

    except Exception as e:
        return render_template('error.html', message=f"Erro ao ler o estado da tradução: {e}")

@app.route('/session/<session_id>/<path:filename>')
def session_files(session_id, filename):
    sessions_dir = os.path.abspath(app.config['SESSION_FOLDER'])
    session_dir = os.path.abspath(os.path.join(sessions_dir, session_id))

    if not session_dir.startswith(sessions_dir):
        abort(404)

    filepath = safe_join(session_dir, filename)
    if filepath is None or not os.path.isfile(filepath):
        abort(404)

    return send_file(filepath)

@app.route('/download')
def download():
    session_id = session.get('session_folder')
    if not session_id:
        return render_template('error.html', message="Sessão inválida ou expirada.")
    return render_template('download.html', session_id=session_id)

def run_pdf_generation_job(session_folder, theme, session_id, translated_chapters, novel_title):
    """Generates a single PDF from all translated chapters in a background thread."""
    job_status_path = os.path.join(session_folder, 'job_status.json')

    try:
        if not WEASYPRINT_AVAILABLE:
            raise RuntimeError("A biblioteca WeasyPrint (ou o runtime do GTK+) não está instalada ou configurada corretamente no sistema. Por favor, consulte as instruções de instalação no arquivo README.md.")

        if not translated_chapters:
            raise ValueError("Nenhum capítulo traduzido encontrado para a geração de PDF.")

        full_html_content = ""
        total_chapters = len(translated_chapters)

        # 2. Concatenar todos os HTMLs dos capítulos
        for i, chapter in enumerate(translated_chapters):
            write_job_status(job_status_path, {
                'status': 'PDF_PROCESSING',
                'message': f'Processando capítulo {i+1} de {total_chapters}: "{chapter["title"]}"...',
                'percentage': int((i / total_chapters) * 100)
            })
            html_path = chapter['html_path']
            with open(html_path, 'r', encoding='utf-8') as f:
                # Extrai apenas o conteúdo dentro de <body>
                content = f.read()
                body_match = re.search(r'<body[^>]*>(.*?)</body>', content, re.DOTALL)
                if body_match:
                    body_content = body_match.group(1)
                    # Corrige os caminhos da imagem para serem relativos ao diretório da sessão
                    corrected_body = re.sub(r'src="/session/[^/]+/', 'src="', body_content)
                    full_html_content += corrected_body

        # 3. Montar o HTML final com cabeçalho e tema dinâmico
        chapter_titles = [chap['title'] for chap in translated_chapters]

        # --- NOVO CÓDIGO AQUI ---
        first_chapter = chapter_titles[0]
        last_chapter = chapter_titles[-1]

        # 1. Cria a parte do range de capítulos de forma limpa
        if first_chapter == last_chapter:
            chapter_range = f"Cap. {first_chapter}"
        else:
            # Tenta limpar o prefixo "Chapter " para deixar o formato mais limpo (ex: 1 a 6)
            clean_first = first_chapter.replace('Chapter ', '').replace('Chapter', '').strip()
            clean_last = last_chapter.replace('Chapter ', '').replace('Chapter', '').strip()

            # Formato final limpo
            chapter_range = f"Cap. {clean_first} a {clean_last}"

        # 2. Combina com o título da obra fornecido pelo usuário
        if novel_title:
            dynamic_title = f"{novel_title} ({chapter_range})"
        else:
            # Fallback para o caso de não ter título da obra
            dynamic_title = f"Tradução - {chapter_range}"
        # --- FIM DO NOVO CÓDIGO ---

        final_html = f"""
        <!DOCTYPE html>
        <html lang="pt-BR" class='{ "dark-mode" if theme == "dark" else "" }'>
        <head>
            <meta charset="UTF-8">
            <title>{dynamic_title}</title>
            <link rel="stylesheet" href="style.css">
        </head>
        <body>
            <h1>{dynamic_title}</h1>
            {full_html_content}
        </body>
        </html>
        """

        write_job_status(job_status_path, {'status': 'PDF_PROCESSING', 'message': 'Renderizando o PDF com WeasyPrint...', 'percentage': 95})

        # 4. Gerar o PDF com WeasyPrint
        pdf_filename = "translated_novel.pdf"
        pdf_path = os.path.join(session_folder, pdf_filename)

        # Carrega o CSS do arquivo e injeta dinamicamente a regra @page para o modo escuro
        with open('templates/style.css', 'r', encoding='utf-8') as f:
            css_string = f.read()

        if theme == 'dark':
            css_string += '\n\n@page { background: #121212; }'

        css = CSS(string=css_string)

        # O base_url é crucial para o WeasyPrint encontrar as IMAGENS
        # O CSS é passado separadamente
        base_url = session_folder
        HTML(string=final_html, base_url=base_url).write_pdf(pdf_path, stylesheets=[css])

        # 5. Atualizar o status para PDF_COMPLETE
        write_job_status(job_status_path, {
            'status': 'PDF_COMPLETE',
            'message': 'PDF gerado com sucesso!',
            'pdf_filename': pdf_filename,
            # Mantém os capítulos para o download do ZIP
            'chapters': translated_chapters
        })
        print(f"--- Geração de PDF concluída com sucesso: {pdf_path} ---", file=sys.stderr)

    except Exception as e:
        error_message = f"Erro durante a geração do PDF: {e}"
        print(error_message, file=sys.stderr)
        write_job_status(job_status_path, {'status': 'ERROR', 'message': error_message})


@app.route('/start_pdf_job/<session_id>', methods=['POST'])
@limiter.limit("5 per hour")
def start_pdf_job(session_id):
    if session.get('session_folder') != session_id:
        return render_template('error.html', message="Incompatibilidade de sessão.")

    session_folder = os.path.join(app.config['SESSION_FOLDER'], session_id)
    job_status_path = os.path.join(session_folder, 'job_status.json')
    if not os.path.isdir(session_folder) or not os.path.exists(job_status_path):
        return render_template('error.html', message="Pasta da sessão ou arquivo de status não encontrado.")

    theme = request.form.get('theme', 'light')

    try:
        with open(job_status_path, 'r', encoding='utf-8') as f:
            status_data = json.load(f)
        translated_chapters = status_data.get('chapters')
        if not translated_chapters:
            return render_template('error.html', message="Nenhum capítulo traduzido encontrado para iniciar a geração de PDF.")
    except (IOError, json.JSONDecodeError) as e:
        return render_template('error.html', message=f"Erro ao ler os dados dos capítulos: {e}")

    # Escreve o estado inicial do job de PDF
    write_job_status(job_status_path, {
        'status': 'PDF_PROCESSING',
        'message': 'Iniciando a geração do PDF...',
        'percentage': 0,
        'chapters': translated_chapters # Garante que os capítulos continuem no status
    })

    # --- NOVO CÓDIGO AQUI ---
    novel_title = session.get('novel_title', '')
    # --- FIM DO NOVO CÓDIGO ---

    # Escreve o estado inicial do job de PDF
    write_job_status(job_status_path, {
        'status': 'PDF_PROCESSING',
        'message': 'Iniciando a geração do PDF...',
        'percentage': 0,
        'chapters': translated_chapters # Garante que os capítulos continuem no status
    })

    # Inicia a geração do PDF em segundo plano
    # --- ATUALIZAÇÃO DOS ARGUMENTOS DA THREAD ---
    pdf_thread = threading.Thread(target=run_pdf_generation_job,
                                  args=(session_folder, theme, session_id, translated_chapters, novel_title),
                                  daemon=True)
    pdf_thread.start()

    return render_template('processing.html')


@app.route('/download_pdf/<session_id>')
def download_pdf(session_id):
    if session.get('session_folder') != session_id:
        return render_template('error.html', message="Incompatibilidade de sessão.")

    session_folder = os.path.join(app.config['SESSION_FOLDER'], session_id)
    job_status_path = os.path.join(session_folder, 'job_status.json')

    try:
        with open(job_status_path, 'r', encoding='utf-8') as f:
            status = json.load(f)

        if status.get('status') == 'PDF_COMPLETE' and 'pdf_filename' in status:
            pdf_filename = status['pdf_filename']
            return send_from_directory(session_folder, pdf_filename, as_attachment=True)
        else:
            return render_template('error.html', message="O PDF ainda não está pronto ou houve um erro.")

    except Exception as e:
        return render_template('error.html', message=f"Erro ao tentar baixar o PDF: {e}")


if __name__ == '__main__':
    try:
        os.makedirs(app.config['SESSION_FOLDER'], exist_ok=True)
        print(f"Diretório base de sessões '{app.config['SESSION_FOLDER']}' verificado/criado.", file=sys.stderr)
    except Exception as e:
        print(f"ALERTA: Não foi possível criar o diretório base de sessões '{app.config['SESSION_FOLDER']}': {e}. Sessões podem falhar.", file=sys.stderr)

    app.run(debug=True)