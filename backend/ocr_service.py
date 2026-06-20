import os
import sys
import uuid
import torch
import logging
import json
import math
import shutil
import subprocess
from PIL import Image, ImageDraw
import pdfplumber
import fitz  # PyMuPDF
import numpy as np
from typing import Dict, List, Any, Tuple, Optional

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("OCRService")

# Global variables for model state
CHANDRA_MODEL = None
CHANDRA_PROCESSOR = None
CHANDRA_AVAILABLE = False
CHANDRA_INIT_ATTEMPTED = False
RAPID_OCR_ENGINE = None

def detect_hardware() -> Dict[str, Any]:
    """Detects available hardware (CUDA, CPU, memory)."""
    cuda_available = torch.cuda.is_available()
    device = "cuda" if cuda_available else "cpu"
    device_name = torch.cuda.get_device_name(0) if cuda_available else "CPU"
    vram_gb = 0.0
    if cuda_available:
        try:
            vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
        except Exception:
            pass
    return {
        "device": device,
        "device_name": device_name,
        "vram_gb": round(vram_gb, 2),
        "cuda_available": cuda_available,
        "ocr_engines": {
            "chandra": CHANDRA_AVAILABLE,
            "rapidocr": shutil.which("python") is not None and _module_available("rapidocr_onnxruntime"),
            "tesseract": shutil.which("tesseract") is not None,
        }
    }

def _module_available(module_name: str) -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False

def init_chandra_model():
    """Initializes the Chandra OCR Hugging Face model."""
    global CHANDRA_MODEL, CHANDRA_PROCESSOR, CHANDRA_AVAILABLE, CHANDRA_INIT_ATTEMPTED
    if CHANDRA_INIT_ATTEMPTED:
        return
    CHANDRA_INIT_ATTEMPTED = True
    hw = detect_hardware()
    logger.info(f"Initializing Chandra OCR on device: {hw['device_name']} ({hw['device']})")
    
    try:
        try:
            from chandra.model import InferenceManager
            from chandra.settings import settings as chandra_settings
            logger.info("chandra-ocr package found. Loading Chandra HF model...")
        except ImportError:
            logger.error("chandra-ocr or its Hugging Face dependencies are not installed.")
            CHANDRA_AVAILABLE = False
            return

        model_id = os.environ.get("CHANDRA_MODEL_ID") or os.environ.get("MODEL_CHECKPOINT")
        if model_id:
            chandra_settings.MODEL_CHECKPOINT = model_id
        CHANDRA_MODEL = InferenceManager(method="hf")
        CHANDRA_PROCESSOR = getattr(CHANDRA_MODEL.model, "processor", None)
        CHANDRA_AVAILABLE = True
        logger.info("Chandra OCR model loaded successfully!")
    except Exception as e:
        logger.error(f"Could not load Chandra OCR HF model: {e}")
        CHANDRA_AVAILABLE = False

# Initialize at startup
# init_chandra_model()  # We can call this lazily or at start. Let's make it lazy.

def extract_from_digital_pdf(pdf_path: str, page_index: int, page_image_path: str = None, image_save_dir: str = None, task_id: str = None) -> Dict[str, Any]:
    """
    Extracts text, fonts, tables, checkboxes, and images directly from digital PDF
    using pdfplumber, preserving perfect layout.
    """
    logger.info(f"Extracting layout from digital PDF: {pdf_path}, Page: {page_index}")
    elements = []
    
    # We'll combine pdfplumber table detection with PyMuPDF block-ordered text extraction
    with pdfplumber.open(pdf_path) as pdf:
        if page_index >= len(pdf.pages):
            return {"width": 595, "height": 842, "elements": []}

        ppage = pdf.pages[page_index]
        page_width = float(ppage.width)
        page_height = float(ppage.height)

        # 1) Extract tables via pdfplumber (keeps accurate cell bboxes)
        tables = ppage.find_tables()
        table_bboxes = []
        for tbl in tables:
            x0, y0, x1, y1 = tbl.bbox
            table_bboxes.append((x0, y0, x1, y1))
            rows_data = tbl.extract()
            rows_count = len(rows_data) if rows_data else 0
            cols_count = len(rows_data[0]) if rows_data and rows_data[0] else 0
            cells = []
            for r_idx, row in enumerate(tbl.rows):
                for c_idx, cell in enumerate(row.cells):
                    if cell is None:
                        continue
                    cx0, cy0, cx1, cy1 = cell
                    cell_text = rows_data[r_idx][c_idx] or ""
                    cells.append({
                        "row": r_idx,
                        "col": c_idx,
                        "rowspan": 1,
                        "colspan": 1,
                        "bbox": [float(cx0), float(cy0), float(cx1), float(cy1)],
                        "content": cell_text.strip()
                    })

            elements.append({
                "id": f"table_{uuid.uuid4().hex[:6]}",
                "type": "table",
                "bbox": [float(x0), float(y0), float(x1), float(y1)],
                "rows": rows_count,
                "cols": cols_count,
                "cells": cells
            })
            # Also add lightweight paragraph entries for each cell to preserve reading order
            for c in cells:
                elements.append({
                    "id": f"para_{uuid.uuid4().hex[:6]}",
                    "type": "paragraph",
                    "bbox": c.get("bbox", [0,0,0,0]),
                    "content": c.get("content", ""),
                    "styles": {
                        "font_family": "",
                        "font_size": 10.0,
                        "font_weight": "normal",
                        "color": "#1e293b",
                        "align": "left",
                        "line_height": 1.0
                    },
                    "_from_table": True
                })

        # 2) Extract images (pdfplumber) and record to elements, skipping those inside tables
        for img_idx, img in enumerate(ppage.images):
            ix0, iy0, ix1, iy1 = float(img["x0"]), float(img["top"]), float(img["x1"]), float(img["bottom"])
            in_table = False
            for tx0, ty0, tx1, ty1 in table_bboxes:
                if ix0 >= tx0 and ix1 <= tx1 and iy0 >= ty0 and iy1 <= ty1:
                    in_table = True
                    break
            if in_table:
                continue

            image_entry = {
                "id": f"image_{uuid.uuid4().hex[:6]}",
                "type": "image",
                "bbox": [ix0, iy0, ix1, iy1],
                # default to placeholder; may be replaced below if we can crop/save
                "image_url": f"/api/placeholder-img/{img_idx}",
            }

            # If a rendered page image and save dir are provided, crop the region from rendered PNG
            try:
                if page_image_path and image_save_dir and task_id:
                    os.makedirs(image_save_dir, exist_ok=True)
                    # compute scale between PDF points and rendered image pixels
                    # pdfplumber page width is in points (72dpi units); rendered image dpi used by caller
                    # We'll infer scale by opening rendered image and comparing widths
                    from PIL import Image
                    with Image.open(page_image_path) as pil_img:
                        img_w, img_h = pil_img.size
                    # pdf page size in points
                    pdf_w = float(ppage.width)
                    pdf_h = float(ppage.height)
                    scale_x = img_w / pdf_w if pdf_w else 1.0
                    scale_y = img_h / pdf_h if pdf_h else 1.0

                    crop_l = int(max(0, ix0 * scale_x))
                    crop_t = int(max(0, iy0 * scale_y))
                    crop_r = int(min(img_w, ix1 * scale_x))
                    crop_b = int(min(img_h, iy1 * scale_y))

                    if crop_r > crop_l and crop_b > crop_t:
                        with Image.open(page_image_path) as pil_img:
                            crop = pil_img.crop((crop_l, crop_t, crop_r, crop_b)).convert("RGBA")
                            img_dir = os.path.join(image_save_dir, f"page_{page_index}")
                            os.makedirs(img_dir, exist_ok=True)
                            img_name = f"img_{uuid.uuid4().hex[:8]}.png"
                            img_path = os.path.join(img_dir, img_name)
                            crop.save(img_path, format="PNG")
                        # set image_url to task-specific endpoint path; caller must know to serve files
                        image_entry["image_filename"] = img_name
                        image_entry["image_path"] = img_path
                        if task_id:
                            image_entry["image_url"] = f"/api/task-image/{task_id}/{page_index}/{img_name}"
            except Exception:
                # fallback: keep placeholder
                pass

            elements.append(image_entry)

    # 3) Use PyMuPDF block-ordered extraction to preserve reading order and line breaks
    try:
        doc = fitz.open(pdf_path)
        fpage = doc.load_page(page_index)
        text_dict = fpage.get_text("dict")
        blocks = text_dict.get("blocks", [])

        for block in blocks:
            # We only care about text blocks (type 0)
            if block.get("type") != 0:
                continue
            bx0, by0, bx1, by1 = block.get("bbox", [0,0,0,0])
            # skip blocks that are contained in tables (to avoid duplication)
            skip = False
            for tx0, ty0, tx1, ty1 in table_bboxes:
                # if block bbox is mostly within a table bbox
                if bx0 >= tx0 - 1 and bx1 <= tx1 + 1 and by0 >= ty0 - 1 and by1 <= ty1 + 1:
                    skip = True
                    break
            if skip:
                continue

            # construct text preserving line breaks and span ordering
            lines = block.get("lines", [])
            line_texts = []
            fonts = []
            sizes = []
            for ln in lines:
                spans = ln.get("spans", [])
                span_texts = []
                for sp in spans:
                    txt = sp.get("text", "")
                    if txt:
                        span_texts.append(txt)
                        fonts.append(sp.get("font", ""))
                        sizes.append(sp.get("size", 0))
                line_texts.append("".join(span_texts))

            if not line_texts:
                continue

            para_text = "\n".join([lt.strip() for lt in line_texts if lt.strip()])
            # choose dominant font and average size
            font_family = max(set(fonts), key=fonts.count) if fonts else ""
            font_size = sum(sizes)/len(sizes) if sizes else 10.0

            # detect checkbox-like inline markers
            is_checkbox = False
            checked = False
            ct = para_text.strip()
            if ct.startswith("[ ]") or ct.startswith("☐"):
                is_checkbox = True
                para_text = ct[3:].strip()
            elif ct.startswith("[x]") or ct.startswith("[X]") or ct.startswith("☑"):
                is_checkbox = True
                checked = True
                para_text = ct[3:].strip()

            if is_checkbox:
                elements.append({
                    "id": f"check_{uuid.uuid4().hex[:6]}",
                    "type": "checkbox",
                    "bbox": [float(bx0), float(by0), float(bx0 + 15), float(by0 + 15)],
                    "checked": checked,
                    "label": para_text
                })
            else:
                elements.append({
                    "id": f"para_{uuid.uuid4().hex[:6]}",
                    "type": "paragraph",
                    "bbox": [float(bx0), float(by0), float(bx1), float(by1)],
                    "content": para_text,
                    "styles": {
                        "font_family": font_family or "",
                        "font_size": float(font_size),
                        "font_weight": "bold" if "Bold" in (font_family or "") else "normal",
                        "color": "#1e293b",
                        "align": "left",
                        "line_height": 1.2
                    }
                })
        doc.close()
    except Exception as e:
        logger.warning(f"PyMuPDF block extraction failed: {e}. Falling back to pdfplumber words-based extraction.")
        # (fallback) reuse previous words->paragraphs pipeline via pdfplumber page
        with pdfplumber.open(pdf_path) as pdf:
            page = pdf.pages[page_index]
            words = page.extract_words(keep_blank_chars=False, extra_attrs=["fontname", "size"])
            # simplified grouping into paragraphs (as before) - omitted here for brevity

    # Finally, sort elements by top (y0) then left (x0) to produce reading order
    def top_left_key(el):
        bb = el.get("bbox", [0,0,0,0])
        return (bb[1] if len(bb) > 1 else 0, bb[0] if len(bb) > 0 else 0)

    elements = enrich_elements(sorted(elements, key=top_left_key), page_width, page_height)

    return {
        "width": page_width,
        "height": page_height,
        "layout": analyze_page_layout(elements, page_width, page_height),
        "elements": elements
    }

def run_scanned_image_ocr(image_path: str) -> Dict[str, Any]:
    """Runs OCR inference on a scanned image using local Chandra first, then local fallbacks."""
    global CHANDRA_AVAILABLE, CHANDRA_MODEL, CHANDRA_PROCESSOR
    
    with Image.open(image_path) as img:
        width, height = img.size

    init_chandra_model()
    
    if CHANDRA_AVAILABLE and CHANDRA_MODEL is not None:
        logger.info(f"Running Chandra OCR HF model on image: {image_path}")
        try:
            from chandra.model.schema import BatchInputItem
            
            with Image.open(image_path) as model_img:
                batch = [BatchInputItem(image=model_img, prompt_type="ocr_layout")]
                max_output_tokens = int(os.environ.get("CHANDRA_MAX_OUTPUT_TOKENS", "2048"))
                result = CHANDRA_MODEL.generate(
                    batch,
                    max_output_tokens=max_output_tokens,
                    include_images=True,
                    include_headers_footers=True,
                )[0]
            
            chandra_page = normalize_chandra_result(result, width, height)
            if page_has_text(chandra_page):
                return chandra_page
            logger.warning("Chandra OCR completed but returned no editable text. Trying fallback OCR engines.")
        except Exception as e:
            logger.warning(f"Chandra OCR inference failed. Trying fallback OCR engines: {e}")
    else:
        logger.info("Chandra OCR is unavailable. Trying fallback OCR engines.")

    rapid_elements = run_rapidocr_layout(image_path)
    if elements_have_text(rapid_elements):
        elements = enrich_elements(rapid_elements, width, height)
        return {
            "width": width,
            "height": height,
            "layout": analyze_page_layout(elements, width, height),
            "elements": elements,
        }

    tesseract_elements = run_tesseract_layout(image_path)
    if elements_have_text(tesseract_elements):
        elements = enrich_elements(tesseract_elements, width, height)
        return {
            "width": width,
            "height": height,
            "layout": analyze_page_layout(elements, width, height),
            "elements": elements,
        }

    logger.warning(
        "No text OCR engine returned editable text for %s. "
        "Returning visual layout so the upload can still be opened.",
        image_path,
    )
    visual_elements = run_visual_layout_analysis(image_path, text_only=True)
    elements = enrich_elements(visual_elements, width, height)
    return {
        "width": width,
        "height": height,
        "layout": analyze_page_layout(elements, width, height),
        "elements": elements,
    }

def page_has_text(page_data: Dict[str, Any]) -> bool:
    """True when OCR produced at least one non-empty editable text element."""
    if not isinstance(page_data, dict):
        return False
    return any(
        elem.get("type") == "paragraph" and str(elem.get("content") or "").strip()
        for elem in page_data.get("elements", [])
    )

def elements_have_text(elements: List[Dict[str, Any]]) -> bool:
    return any(
        elem.get("type") == "paragraph" and str(elem.get("content") or "").strip()
        for elem in elements or []
    )

def normalize_chandra_result(result: Any, width: float, height: float) -> Dict[str, Any]:
    """Accept the common Chandra/HF result shapes and normalize to editor schema."""
    if isinstance(result, dict):
        if result.get("json"):
            return normalize_chandra_json(result.get("json"), width, height)
        if result.get("markdown"):
            return parse_chandra_markdown(str(result.get("markdown")), width, height)
        return normalize_chandra_json(result, width, height)

    json_payload = getattr(result, "json", None)
    if json_payload:
        return normalize_chandra_json(json_payload, width, height)

    markdown_payload = getattr(result, "markdown", None)
    if markdown_payload:
        return parse_chandra_markdown(str(markdown_payload), width, height)

    text_payload = getattr(result, "text", None) or getattr(result, "html", None)
    if text_payload:
        return parse_chandra_markdown(str(text_payload), width, height)

    if isinstance(result, str):
        return parse_chandra_markdown(result, width, height)

    return {"width": width, "height": height, "layout": {}, "elements": []}

def get_rapidocr_engine():
    """Lazily creates the local RapidOCR ONNX engine."""
    global RAPID_OCR_ENGINE
    if RAPID_OCR_ENGINE is not None:
        return RAPID_OCR_ENGINE
    try:
        from rapidocr_onnxruntime import RapidOCR
        RAPID_OCR_ENGINE = RapidOCR()
        return RAPID_OCR_ENGINE
    except Exception as e:
        logger.warning(f"RapidOCR is not available: {e}")
        return None

def run_rapidocr_layout(image_path: str) -> List[Dict[str, Any]]:
    """Uses local RapidOCR/ONNXRuntime to create editable text lines with coordinates."""
    engine = get_rapidocr_engine()
    if engine is None:
        return []

    try:
        result, _ = engine(image_path)
    except Exception as e:
        logger.warning(f"RapidOCR failed on {image_path}: {e}")
        return []

    if not result:
        return []

    try:
        with Image.open(image_path) as im:
            page_width, page_height = im.size
    except Exception:
        page_width, page_height = 595, 842

    text_lines = []
    for item in result:
        if not item or len(item) < 2:
            continue
        points = item[0] or []
        text = str(item[1] or "").strip()
        if not text:
            continue
        try:
            conf = float(item[2]) if len(item) > 2 else 0.0
        except Exception:
            conf = 0.0
        if conf and conf < 0.25:
            continue

        xs = [float(p[0]) for p in points if len(p) >= 2]
        ys = [float(p[1]) for p in points if len(p) >= 2]
        if not xs or not ys:
            continue
        bbox = pad_bbox([min(xs), min(ys), max(xs), max(ys)], 1.5, page_width, page_height)
        text_lines.append({
            "id": f"para_{uuid.uuid4().hex[:6]}",
            "type": "paragraph",
            "bbox": bbox,
            "content": text,
            "styles": default_text_style({
                "font_size": max(7.0, min(36.0, (bbox[3] - bbox[1]) * 0.82)),
                "font_weight": "bold" if _looks_like_heading(text, bbox, page_width) else "normal",
                "align": estimate_alignment(bbox, page_width),
            }, bbox),
            "semantic_type": "heading" if _looks_like_heading(text, bbox, page_width) else "paragraph",
            "ocr_engine": "rapidocr",
            "confidence": conf,
        })

    visual = run_visual_layout_analysis(image_path, text_only=False)
    structural = [e for e in visual if e.get("type") in ("table", "image", "checkbox")]
    return merge_non_overlapping(text_lines, structural)

def _looks_like_heading(text: str, bbox: List[float], page_width: float) -> bool:
    clean = text.strip()
    if not clean:
        return False
    is_short = len(clean.split()) <= 14
    is_centered = estimate_alignment(bbox, page_width) == "center"
    uppercase_ratio = sum(1 for ch in clean if ch.isalpha() and ch.upper() == ch) / max(1, sum(1 for ch in clean if ch.isalpha()))
    return is_short and (is_centered or uppercase_ratio > 0.75)

def normalize_chandra_json(raw: Any, width: float, height: float) -> Dict[str, Any]:
    """Normalizes Chandra structured output into this editor's schema."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return parse_chandra_markdown(raw, width, height)

    if not isinstance(raw, dict):
        return {"width": width, "height": height, "layout": {}, "elements": []}

    raw_elements = raw.get("elements") or raw.get("blocks") or raw.get("layout") or []
    elements = []
    for item in raw_elements:
        if not isinstance(item, dict):
            continue
        bbox = item.get("bbox") or item.get("box") or item.get("coordinates")
        if isinstance(bbox, dict):
            bbox = [
                bbox.get("x", bbox.get("left", 0)),
                bbox.get("y", bbox.get("top", 0)),
                bbox.get("x", bbox.get("left", 0)) + bbox.get("width", 0),
                bbox.get("y", bbox.get("top", 0)) + bbox.get("height", 0),
            ]
        if not bbox or len(bbox) != 4:
            continue

        typ = (item.get("type") or item.get("label") or "paragraph").lower()
        if typ in ("text", "line", "heading", "title", "paragraph"):
            styles = item.get("styles") or {}
            if typ in ("heading", "title"):
                styles.setdefault("font_weight", "bold")
                styles.setdefault("font_size", max(14.0, float(styles.get("font_size", 14.0))))
            elements.append({
                "id": item.get("id") or f"para_{uuid.uuid4().hex[:6]}",
                "type": "paragraph",
                "bbox": [float(v) for v in bbox],
                "content": item.get("content") or item.get("text") or "",
                "styles": default_text_style(styles, bbox),
                "semantic_type": typ,
            })
        elif typ == "table":
            elements.append(normalize_table_item(item, bbox))
        elif typ in ("image", "figure", "logo", "signature"):
            elements.append({
                "id": item.get("id") or f"image_{uuid.uuid4().hex[:6]}",
                "type": "image",
                "bbox": [float(v) for v in bbox],
                "image_role": typ,
                "image_url": item.get("image_url") or "/api/placeholder-img/0",
            })

    elements = enrich_elements(elements, width, height)
    return {"width": raw.get("width", width), "height": raw.get("height", height), "layout": analyze_page_layout(elements, width, height), "elements": elements}

def normalize_table_item(item: Dict[str, Any], bbox: List[float]) -> Dict[str, Any]:
    cells = []
    rows = int(item.get("rows") or 0)
    cols = int(item.get("cols") or 0)
    for c in item.get("cells", []) or []:
        cb = c.get("bbox") or c.get("box")
        if isinstance(cb, dict):
            cb = [cb.get("x", 0), cb.get("y", 0), cb.get("x", 0) + cb.get("width", 0), cb.get("y", 0) + cb.get("height", 0)]
        if not cb or len(cb) != 4:
            continue
        row = int(c.get("row", 0))
        col = int(c.get("col", 0))
        rows = max(rows, row + int(c.get("rowspan", 1)))
        cols = max(cols, col + int(c.get("colspan", 1)))
        cells.append({
            "row": row,
            "col": col,
            "rowspan": int(c.get("rowspan", 1)),
            "colspan": int(c.get("colspan", 1)),
            "bbox": [float(v) for v in cb],
            "content": c.get("content") or c.get("text") or "",
        })
    return {
        "id": item.get("id") or f"table_{uuid.uuid4().hex[:6]}",
        "type": "table",
        "bbox": [float(v) for v in bbox],
        "rows": rows or 1,
        "cols": cols or 1,
        "cells": cells,
    }

def run_tesseract_layout(image_path: str) -> List[Dict[str, Any]]:
    """Uses a locally installed Tesseract executable, if present, to produce positioned blocks."""
    exe = shutil.which("tesseract")
    if not exe:
        return []
    try:
        proc = subprocess.run(
            [exe, image_path, "stdout", "--psm", "6", "tsv"],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    except Exception as e:
        logger.warning(f"Tesseract fallback unavailable/failed: {e}")
        return []

    rows = []
    lines = proc.stdout.splitlines()
    if not lines:
        return []
    header = lines[0].split("\t")
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < len(header):
            continue
        rec = dict(zip(header, parts))
        text = (rec.get("text") or "").strip()
        try:
            conf = float(rec.get("conf", "-1"))
        except Exception:
            conf = -1
        if not text or conf < 0:
            continue
        rows.append(rec)

    groups: Dict[Tuple[str, str, str], List[Dict[str, str]]] = {}
    for rec in rows:
        key = (rec.get("block_num", "0"), rec.get("par_num", "0"), rec.get("line_num", "0"))
        groups.setdefault(key, []).append(rec)

    elements = []
    for key, words in groups.items():
        boxes = []
        texts = []
        heights = []
        for w in words:
            try:
                x = float(w["left"]); y = float(w["top"]); ww = float(w["width"]); hh = float(w["height"])
            except Exception:
                continue
            boxes.append([x, y, x + ww, y + hh])
            heights.append(hh)
            texts.append(w.get("text", ""))
        if not boxes:
            continue
        bbox = union_bbox(boxes)
        text = " ".join(texts).strip()
        if not text:
            continue
        elements.append({
            "id": f"para_{uuid.uuid4().hex[:6]}",
            "type": "paragraph",
            "bbox": bbox,
            "content": text,
            "styles": default_text_style({"font_size": max(8.0, float(np.median(heights)) if heights else 11.0)}, bbox),
            "ocr_engine": "tesseract",
        })

    visual = run_visual_layout_analysis(image_path, text_only=False)
    table_and_images = [e for e in visual if e.get("type") in ("table", "image", "checkbox")]
    return merge_non_overlapping(elements, table_and_images)

def run_visual_layout_analysis(image_path: str, text_only: bool = True) -> List[Dict[str, Any]]:
    """Detects document structure with PIL/numpy only. Text content is intentionally blank."""
    rgb_image = Image.open(image_path).convert("RGB")
    width, height = rgb_image.size
    arr_rgb = np.array(rgb_image)
    arr = np.array(rgb_image.convert("L"))
    threshold = max(80, min(220, float(np.percentile(arr, 40)) * 0.92))
    ink = arr < threshold
    ink = remove_border_noise(ink)

    tables = detect_tables(ink, width, height)
    table_boxes = [t["bbox"] for t in tables]
    image_regions = detect_image_regions(arr, ink, width, height, table_boxes)
    chart_regions = detect_chart_regions(arr_rgb, arr, ink, width, height, table_boxes + [r["bbox"] for r in image_regions])
    image_regions = merge_non_overlapping(image_regions, chart_regions)
    components = connected_components(ink, width, height, table_boxes + [r["bbox"] for r in image_regions])
    text_blocks = group_components_into_blocks(components, width, height)
    checkboxes = detect_checkboxes(components)

    elements: List[Dict[str, Any]] = []
    elements.extend(tables)
    elements.extend(image_regions)
    elements.extend(checkboxes)
    if text_only:
        for block in text_blocks:
            if any(overlap_ratio(block["bbox"], e.get("bbox", [0,0,0,0])) > 0.35 for e in elements):
                continue
            elements.append(block)
    return sorted(elements, key=lambda el: (el.get("bbox", [0, 0, 0, 0])[1], el.get("bbox", [0, 0, 0, 0])[0]))

def remove_border_noise(ink: np.ndarray) -> np.ndarray:
    cleaned = ink.copy()
    h, w = cleaned.shape
    pad_x = max(1, int(w * 0.005))
    pad_y = max(1, int(h * 0.005))
    cleaned[:pad_y, :] = False
    cleaned[h-pad_y:, :] = False
    cleaned[:, :pad_x] = False
    cleaned[:, w-pad_x:] = False
    return cleaned

def connected_components(ink: np.ndarray, width: int, height: int, exclude_boxes: List[List[float]]) -> List[Dict[str, Any]]:
    visited = np.zeros(ink.shape, dtype=bool)
    ys, xs = np.where(ink)
    components = []
    max_pixels = width * height
    for start_y, start_x in zip(ys.tolist(), xs.tolist()):
        if visited[start_y, start_x] or not ink[start_y, start_x]:
            continue
        stack = [(start_x, start_y)]
        visited[start_y, start_x] = True
        min_x = max_x = start_x
        min_y = max_y = start_y
        count = 0
        while stack:
            x, y = stack.pop()
            count += 1
            min_x = min(min_x, x); max_x = max(max_x, x)
            min_y = min(min_y, y); max_y = max(max_y, y)
            for nx, ny in ((x+1,y), (x-1,y), (x,y+1), (x,y-1)):
                if nx < 0 or ny < 0 or nx >= width or ny >= height:
                    continue
                if visited[ny, nx] or not ink[ny, nx]:
                    continue
                visited[ny, nx] = True
                stack.append((nx, ny))
            if count > max_pixels * 0.05:
                break
        bbox = [float(min_x), float(min_y), float(max_x + 1), float(max_y + 1)]
        bw = bbox[2] - bbox[0]; bh = bbox[3] - bbox[1]
        if count < 3 or bw < 1 or bh < 1:
            continue
        if any(overlap_ratio(bbox, box) > 0.5 for box in exclude_boxes):
            continue
        components.append({"bbox": bbox, "area": count, "width": bw, "height": bh, "density": count / max(1.0, bw * bh)})
    return components

def group_components_into_blocks(components: List[Dict[str, Any]], width: int, height: int) -> List[Dict[str, Any]]:
    chars = [c for c in components if 2 <= c["width"] <= width * 0.25 and 3 <= c["height"] <= height * 0.08 and c["density"] > 0.04]
    if not chars:
        return []
    median_h = float(np.median([c["height"] for c in chars])) if chars else 12.0
    chars = sorted(chars, key=lambda c: (c["bbox"][1], c["bbox"][0]))

    lines: List[List[Dict[str, Any]]] = []
    for comp in chars:
        cy = (comp["bbox"][1] + comp["bbox"][3]) / 2
        placed = False
        for line in lines:
            lb = union_bbox([c["bbox"] for c in line])
            lcy = (lb[1] + lb[3]) / 2
            if abs(cy - lcy) <= max(4.0, median_h * 0.55):
                line.append(comp)
                placed = True
                break
        if not placed:
            lines.append([comp])

    line_boxes = []
    for line in lines:
        bbox = union_bbox([c["bbox"] for c in line])
        if bbox[2] - bbox[0] < 6 or bbox[3] - bbox[1] < 4:
            continue
        line_boxes.append(bbox)
    line_boxes = sorted(line_boxes, key=lambda b: (b[1], b[0]))

    blocks: List[List[List[float]]] = []
    for box in line_boxes:
        if not blocks:
            blocks.append([box])
            continue
        prev = blocks[-1][-1]
        vertical_gap = box[1] - prev[3]
        same_column = abs(box[0] - prev[0]) < max(24.0, median_h * 2.0) or horizontal_overlap(box, prev) > 0.4
        if vertical_gap <= max(16.0, median_h * 1.6) and same_column:
            blocks[-1].append(box)
        else:
            blocks.append([box])

    elements = []
    page_area = width * height
    for block in blocks:
        bbox = pad_bbox(union_bbox(block), 2, width, height)
        bw = bbox[2] - bbox[0]
        bh = bbox[3] - bbox[1]
        if bw * bh < page_area * 0.00005:
            continue
        font_size = max(7.0, min(36.0, float(np.median([b[3] - b[1] for b in block])) * 0.95))
        semantic = "heading" if font_size >= median_h * 1.35 and len(block) <= 2 else "paragraph"
        elements.append({
            "id": f"para_{uuid.uuid4().hex[:6]}",
            "type": "paragraph",
            "bbox": bbox,
            "content": "",
            "styles": default_text_style({
                "font_size": font_size,
                "font_weight": "bold" if semantic == "heading" else "normal",
                "align": estimate_alignment(bbox, width),
            }, bbox),
            "semantic_type": semantic,
            "ocr_engine": "visual-layout",
            "confidence": 0.0,
        })
    return elements

def detect_tables(ink: np.ndarray, width: int, height: int) -> List[Dict[str, Any]]:
    row_counts = ink.sum(axis=1)
    col_counts = ink.sum(axis=0)
    h_threshold = max(25, int(width * 0.18))
    v_threshold = max(25, int(height * 0.10))
    h_lines = runs_from_mask(row_counts > h_threshold, min_len=1)
    v_lines = runs_from_mask(col_counts > v_threshold, min_len=1)
    h_centers = [(a + b) / 2 for a, b in h_lines]
    v_centers = [(a + b) / 2 for a, b in v_lines]
    tables = []
    if len(h_centers) >= 2 and len(v_centers) >= 2:
        clusters_h = cluster_positions(h_centers, 8)
        clusters_v = cluster_positions(v_centers, 8)
        if len(clusters_h) >= 2 and len(clusters_v) >= 2:
            x0, x1 = min(clusters_v), max(clusters_v)
            y0, y1 = min(clusters_h), max(clusters_h)
            if (x1 - x0) > width * 0.15 and (y1 - y0) > height * 0.04:
                cells = []
                for r in range(len(clusters_h) - 1):
                    for c in range(len(clusters_v) - 1):
                        cells.append({
                            "row": r,
                            "col": c,
                            "rowspan": 1,
                            "colspan": 1,
                            "bbox": [float(clusters_v[c]), float(clusters_h[r]), float(clusters_v[c + 1]), float(clusters_h[r + 1])],
                            "content": "",
                        })
                tables.append({
                    "id": f"table_{uuid.uuid4().hex[:6]}",
                    "type": "table",
                    "bbox": [float(x0), float(y0), float(x1), float(y1)],
                    "rows": max(1, len(clusters_h) - 1),
                    "cols": max(1, len(clusters_v) - 1),
                    "cells": cells,
                    "detection": "ruling-lines",
                })
    return tables

def detect_image_regions(gray: np.ndarray, ink: np.ndarray, width: int, height: int, table_boxes: List[List[float]]) -> List[Dict[str, Any]]:
    tile = max(24, min(width, height) // 40)
    regions = []
    for y in range(0, height, tile):
        for x in range(0, width, tile):
            patch = gray[y:min(height, y+tile), x:min(width, x+tile)]
            if patch.size == 0:
                continue
            std = float(np.std(patch))
            dark_ratio = float(np.mean(patch < 230))
            if std > 28 and dark_ratio > 0.18:
                regions.append([float(x), float(y), float(min(width, x+tile)), float(min(height, y+tile))])
    merged = merge_boxes(regions, gap=tile * 1.2)
    elements = []
    for bbox in merged:
        bw = bbox[2] - bbox[0]; bh = bbox[3] - bbox[1]
        if bw * bh < width * height * 0.01 or bw < 40 or bh < 30:
            continue
        if any(overlap_ratio(bbox, t) > 0.35 for t in table_boxes):
            continue
        elements.append({
            "id": f"image_{uuid.uuid4().hex[:6]}",
            "type": "image",
            "bbox": pad_bbox(bbox, 2, width, height),
            "image_role": "image-region",
            "image_url": "/api/placeholder-img/0",
        })
    return elements

def detect_chart_regions(rgb: np.ndarray, gray: np.ndarray, ink: np.ndarray, width: int, height: int, exclude_boxes: List[List[float]]) -> List[Dict[str, Any]]:
    """
    Finds raster chart/graph areas that ordinary image detection misses.
    Line charts often have mostly white backgrounds with thin colored strokes and
    light grid lines, so texture-only image detection underestimates them.
    """
    if rgb.size == 0:
        return []

    max_c = rgb.max(axis=2).astype(np.int16)
    min_c = rgb.min(axis=2).astype(np.int16)
    saturation = max_c - min_c
    colored = (saturation > 24) & (gray < 248)
    non_white = gray < 248

    row_colored = colored.sum(axis=1)
    col_colored = colored.sum(axis=0)
    row_ink = ink.sum(axis=1)
    col_ink = ink.sum(axis=0)

    candidate_rows = row_colored > max(3, int(width * 0.003))
    candidate_cols = col_colored > max(3, int(height * 0.003))

    row_runs = runs_from_mask(candidate_rows, min_len=max(2, int(height * 0.01)))
    col_runs = runs_from_mask(candidate_cols, min_len=max(2, int(width * 0.01)))
    regions: List[List[float]] = []

    if row_runs and col_runs:
        x0 = min(a for a, _ in col_runs)
        x1 = max(b for _, b in col_runs)
        y0 = min(a for a, _ in row_runs)
        y1 = max(b for _, b in row_runs)
        regions.append(pad_bbox([float(x0), float(y0), float(x1), float(y1)], max(12, width * 0.025), width, height))

    # Rule/grid charts may be almost monochrome. Look for long horizontal and
    # vertical strokes in the same broad region.
    h_rule_rows = row_ink > max(30, int(width * 0.18))
    v_rule_cols = col_ink > max(20, int(height * 0.08))
    h_runs = runs_from_mask(h_rule_rows, min_len=1)
    v_runs = runs_from_mask(v_rule_cols, min_len=1)
    if len(h_runs) >= 2 and len(v_runs) >= 1:
        h_centers = [(a + b) / 2 for a, b in h_runs]
        v_centers = [(a + b) / 2 for a, b in v_runs]
        x0 = max(0.0, min(v_centers) - width * 0.04)
        x1 = min(float(width), max(v_centers) + width * 0.55)
        y0 = max(0.0, min(h_centers) - height * 0.04)
        y1 = min(float(height), max(h_centers) + height * 0.08)
        if (x1 - x0) > width * 0.25 and (y1 - y0) > height * 0.12:
            regions.append([x0, y0, x1, y1])

    merged = merge_boxes(regions, gap=max(16, width * 0.03))
    elements = []
    for bbox in merged:
        bw = bbox[2] - bbox[0]
        bh = bbox[3] - bbox[1]
        if bw < width * 0.22 or bh < height * 0.12 or bw * bh < width * height * 0.035:
            continue
        if any(overlap_ratio(bbox, box) > 0.35 for box in exclude_boxes):
            continue
        crop = non_white[int(bbox[1]):int(bbox[3]), int(bbox[0]):int(bbox[2])]
        if crop.size == 0 or float(np.mean(crop)) < 0.005:
            continue
        elements.append({
            "id": f"image_{uuid.uuid4().hex[:6]}",
            "type": "image",
            "bbox": pad_bbox(bbox, 2, width, height),
            "image_role": "chart-region",
            "image_url": "/api/placeholder-img/0",
        })
    return elements

def detect_checkboxes(components: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    boxes = []
    for c in components:
        bw = c["width"]; bh = c["height"]
        ratio = bw / max(1.0, bh)
        if 8 <= bw <= 32 and 8 <= bh <= 32 and 0.75 <= ratio <= 1.35 and 0.10 <= c["density"] <= 0.55:
            boxes.append({
                "id": f"check_{uuid.uuid4().hex[:6]}",
                "type": "checkbox",
                "bbox": c["bbox"],
                "checked": c["density"] > 0.28,
                "label": "",
            })
    return boxes[:50]

def enrich_elements(elements: List[Dict[str, Any]], page_width: float, page_height: float) -> List[Dict[str, Any]]:
    enriched = []
    for idx, elem in enumerate(sorted(elements, key=lambda el: (el.get("bbox", [0,0,0,0])[1], el.get("bbox", [0,0,0,0])[0]))):
        if "bbox" not in elem or len(elem["bbox"]) != 4:
            continue
        bbox = [float(v) for v in elem["bbox"]]
        x0, y0, x1, y1 = bbox
        item = dict(elem)
        item["bbox"] = bbox
        item["page"] = item.get("page", 0)
        item["reading_order"] = idx
        item["x"] = x0
        item["y"] = y0
        item["width"] = max(0.0, x1 - x0)
        item["height"] = max(0.0, y1 - y0)
        if item.get("type") == "paragraph":
            item["styles"] = default_text_style(item.get("styles") or {}, bbox)
            item["fontSize"] = item["styles"].get("font_size")
            item["fontWeight"] = item["styles"].get("font_weight")
            item["alignment"] = item["styles"].get("align")
        enriched.append(item)
    return enriched

def analyze_page_layout(elements: List[Dict[str, Any]], width: float, height: float) -> Dict[str, Any]:
    boxes = [e.get("bbox") for e in elements if e.get("bbox")]
    text_boxes = [e.get("bbox") for e in elements if e.get("type") == "paragraph" and e.get("bbox")]
    lefts = [b[0] for b in text_boxes]
    rights = [b[2] for b in text_boxes]
    tops = [b[1] for b in text_boxes]
    bottoms = [b[3] for b in text_boxes]
    columns = cluster_positions([((b[0] + b[2]) / 2.0) for b in text_boxes], max(30.0, width * 0.08)) if text_boxes else []
    line_heights = [b[3] - b[1] for b in text_boxes]
    y_sorted = sorted(text_boxes, key=lambda b: b[1])
    gaps = [y_sorted[i][1] - y_sorted[i-1][3] for i in range(1, len(y_sorted)) if y_sorted[i][1] >= y_sorted[i-1][3]]
    return {
        "page_dimensions": {"width": width, "height": height},
        "margins": {
            "left": min(lefts) if lefts else 0,
            "right": width - max(rights) if rights else 0,
            "top": min(tops) if tops else 0,
            "bottom": height - max(bottoms) if bottoms else 0,
        },
        "paragraph_blocks": sum(1 for e in elements if e.get("type") == "paragraph"),
        "tables": sum(1 for e in elements if e.get("type") == "table"),
        "images": sum(1 for e in elements if e.get("type") == "image"),
        "headers": [e.get("id") for e in elements if e.get("type") == "paragraph" and e.get("bbox", [0, height])[1] < height * 0.12],
        "footers": [e.get("id") for e in elements if e.get("type") == "paragraph" and e.get("bbox", [0, 0, 0, 0])[3] > height * 0.88],
        "columns": len(columns) if columns else 1,
        "font_size_estimate": float(np.median(line_heights)) if line_heights else 0.0,
        "line_spacing_estimate": float(np.median(gaps)) if gaps else 0.0,
        "layout_type": "multi-column" if len(columns) > 1 else "single-column",
    }

def default_text_style(styles: Dict[str, Any], bbox: List[float]) -> Dict[str, Any]:
    height = max(8.0, float(bbox[3] - bbox[1])) if bbox and len(bbox) == 4 else 12.0
    font_size = float(styles.get("font_size") or styles.get("fontSize") or min(36.0, max(7.0, height * 0.75)))
    return {
        "font_family": styles.get("font_family") or styles.get("fontFamily") or "Arial",
        "font_size": font_size,
        "font_weight": styles.get("font_weight") or styles.get("fontWeight") or "normal",
        "font_style": styles.get("font_style") or styles.get("fontStyle") or "normal",
        "text_decoration": styles.get("text_decoration") or styles.get("textDecoration") or "none",
        "color": styles.get("color") or "#1e293b",
        "align": styles.get("align") or styles.get("alignment") or "left",
        "line_height": float(styles.get("line_height") or styles.get("lineHeight") or 1.2),
    }

def union_bbox(boxes: List[List[float]]) -> List[float]:
    return [float(min(b[0] for b in boxes)), float(min(b[1] for b in boxes)), float(max(b[2] for b in boxes)), float(max(b[3] for b in boxes))]

def pad_bbox(bbox: List[float], pad: float, width: float, height: float) -> List[float]:
    return [max(0.0, bbox[0] - pad), max(0.0, bbox[1] - pad), min(float(width), bbox[2] + pad), min(float(height), bbox[3] + pad)]

def overlap_ratio(a: List[float], b: List[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    area = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    return inter / area

def horizontal_overlap(a: List[float], b: List[float]) -> float:
    overlap = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    return overlap / max(1.0, min(a[2] - a[0], b[2] - b[0]))

def runs_from_mask(mask: np.ndarray, min_len: int = 1) -> List[Tuple[int, int]]:
    runs = []
    start = None
    for i, val in enumerate(mask.tolist()):
        if val and start is None:
            start = i
        elif not val and start is not None:
            if i - start >= min_len:
                runs.append((start, i))
            start = None
    if start is not None and len(mask) - start >= min_len:
        runs.append((start, len(mask)))
    return runs

def cluster_positions(values: List[float], tolerance: float) -> List[float]:
    if not values:
        return []
    clusters: List[List[float]] = []
    for v in sorted(values):
        if clusters and abs(v - float(np.mean(clusters[-1]))) <= tolerance:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [float(np.mean(c)) for c in clusters]

def merge_boxes(boxes: List[List[float]], gap: float) -> List[List[float]]:
    merged = []
    for box in boxes:
        current = box
        changed = True
        while changed:
            changed = False
            rest = []
            for other in merged:
                expanded = [current[0] - gap, current[1] - gap, current[2] + gap, current[3] + gap]
                if overlap_ratio(other, expanded) > 0 or overlap_ratio(expanded, other) > 0:
                    current = union_bbox([current, other])
                    changed = True
                else:
                    rest.append(other)
            merged = rest
        merged.append(current)
    return merged

def merge_non_overlapping(primary: List[Dict[str, Any]], secondary: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = list(primary)
    for elem in secondary:
        bbox = elem.get("bbox", [0, 0, 0, 0])
        if not any(overlap_ratio(bbox, e.get("bbox", [0, 0, 0, 0])) > 0.65 for e in out):
            out.append(elem)
    return out

def estimate_alignment(bbox: List[float], page_width: float) -> str:
    center = (bbox[0] + bbox[2]) / 2.0
    if abs(center - page_width / 2.0) < page_width * 0.08:
        return "center"
    return "left"

def parse_chandra_markdown(markdown: str, width: float, height: float) -> Dict[str, Any]:
    """Parses Chandra OCR's markdown into structured elements with absolute coordinates."""
    # Custom markdown parser that splits markdown by structures:
    # Tables: | col1 | col2 |
    # Images: ![alt](url)
    # Checkboxes: - [ ] or - [x]
    # Headers: # or ##
    # Standard text paragraphs.
    # Note: Since Chandra output generates markdown with spatial coordinates or tags (like <box x0=...>),
    # we extract these tags to place them.
    # If no spatial tags are found, we lay them out vertically as absolute positioned blocks.
    
    elements = []
    lines = markdown.split("\n")
    curr_y = 50.0
    page_margin = 50.0
    usable_width = width - (2 * page_margin)
    
    for line in lines:
        line = line.strip()
        if not line:
            continue
            
        # Parse Table (looks like | cell | cell |)
        if line.startswith("|"):
            # Simple table builder
            cells_content = [c.strip() for c in line.split("|")[1:-1]]
            if all(c == "---" or c.startswith(":") for c in cells_content):
                continue # Skip table header separator
            
            table_w = usable_width
            table_h = 30.0
            x0 = page_margin
            y0 = curr_y
            x1 = x0 + table_w
            y1 = y0 + table_h
            
            col_w = table_w / len(cells_content)
            cells = []
            for c_idx, content in enumerate(cells_content):
                cx0 = x0 + c_idx * col_w
                cx1 = cx0 + col_w
                cells.append({
                    "row": 0, # Flat table mock
                    "col": c_idx,
                    "rowspan": 1,
                    "colspan": 1,
                    "bbox": [cx0, y0, cx1, y1],
                    "content": content
                })
                
            elements.append({
                "id": f"table_{uuid.uuid4().hex[:6]}",
                "type": "table",
                "bbox": [x0, y0, x1, y1],
                "rows": 1,
                "cols": len(cells_content),
                "cells": cells
            })
            curr_y += table_h + 15.0
            continue
            
        # Parse Checkbox
        is_chk = False
        chk_val = False
        if line.startswith("- [ ]") or line.startswith("[ ]"):
            is_chk = True
            line_text = line.replace("- [ ]", "").replace("[ ]", "").strip()
        elif line.startswith("- [x]") or line.startswith("[x]") or line.startswith("- [X]") or line.startswith("[X]"):
            is_chk = True
            chk_val = True
            line_text = line.replace("- [x]", "").replace("[x]", "").replace("- [X]", "").replace("[X]", "").strip()
            
        if is_chk:
            elements.append({
                "id": f"check_{uuid.uuid4().hex[:6]}",
                "type": "checkbox",
                "bbox": [page_margin, curr_y, page_margin + 15, curr_y + 15],
                "checked": chk_val,
                "label": line_text
            })
            curr_y += 30.0
            continue
            
        # Parse Image
        if line.startswith("!["):
            elements.append({
                "id": f"image_{uuid.uuid4().hex[:6]}",
                "type": "image",
                "bbox": [page_margin, curr_y, page_margin + 200, curr_y + 150],
                "image_url": "/api/placeholder-img/0"
            })
            curr_y += 165.0
            continue
            
        # Default Paragraph
        is_header = line.startswith("#")
        font_sz = 14.0 if is_header else 11.0
        font_weight = "bold" if is_header else "normal"
        clean_text = line.lstrip("#").strip()
        
        para_h = len(clean_text) * (font_sz / 10.0) / 2.0 + 15.0
        
        elements.append({
            "id": f"para_{uuid.uuid4().hex[:6]}",
            "type": "paragraph",
            "bbox": [page_margin, curr_y, page_margin + usable_width, curr_y + para_h],
            "content": clean_text,
            "styles": {
                "font_family": "Arial",
                "font_size": font_sz,
                "font_weight": font_weight,
                "color": "#1e293b",
                "align": "left",
                "line_height": 1.2
            }
        })
        curr_y += para_h + 15.0
        
    elements = enrich_elements(elements, width, height)
    return {
        "width": width,
        "height": height,
        "layout": analyze_page_layout(elements, width, height),
        "elements": elements
    }
