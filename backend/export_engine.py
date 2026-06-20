import os
import logging
import html as _html
import base64
import io
from urllib.parse import urlparse
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Frame
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_JUSTIFY, TA_LEFT
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from docx import Document
from docx.shared import Inches, Pt
from typing import List, Dict, Any
try:
    from PIL import Image
except Exception:
    Image = None

logger = logging.getLogger("ExportEngine")

WORKSPACE_DIR = os.path.join(os.path.dirname(__file__), "workspace")

def _resolve_task_image_path(task_id: str, page_idx: Any, img_name: str):
    candidates = [
        os.path.join(WORKSPACE_DIR, task_id, "extracted_images", f"page_{page_idx}", img_name),
        os.path.join(WORKSPACE_DIR, task_id, "extracted_images", img_name),
        os.path.join(WORKSPACE_DIR, task_id, "images", f"page_{page_idx}", img_name),
        os.path.join(WORKSPACE_DIR, task_id, "images", img_name),
        os.path.join(WORKSPACE_DIR, task_id, img_name),
    ]
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return None

def _task_image_parts_from_url(url: str):
    parsed = urlparse(url)
    path = parsed.path or url
    marker = "/api/task-image/"
    if marker not in path:
        return None

    task_path = path.split(marker, 1)[1]
    parts = [part for part in task_path.split("/") if part]
    if len(parts) < 3:
        return None
    return parts[0], parts[1], parts[2]

def _data_url_bytes(url: str):
    if not isinstance(url, str) or not url.startswith("data:image/") or "," not in url:
        return None
    try:
        return base64.b64decode(url.split(",", 1)[1])
    except Exception:
        return None

def _cropped_image_stream(image_path: str = None, image_bytes: bytes = None, crop: Dict[str, Any] = None):
    if Image is None or not crop:
        return io.BytesIO(image_bytes) if image_bytes else image_path

    try:
        if image_bytes:
            img = Image.open(io.BytesIO(image_bytes))
        elif image_path:
            img = Image.open(image_path)
        else:
            return None

        width, height = img.size
        left_pct = max(0.0, min(80.0, float(crop.get("left", 0) or 0)))
        top_pct = max(0.0, min(80.0, float(crop.get("top", 0) or 0)))
        right_pct = max(0.0, min(80.0, float(crop.get("right", 0) or 0)))
        bottom_pct = max(0.0, min(80.0, float(crop.get("bottom", 0) or 0)))

        left = int(width * left_pct / 100.0)
        top = int(height * top_pct / 100.0)
        right = int(width - (width * right_pct / 100.0))
        bottom = int(height - (height * bottom_pct / 100.0))

        if right <= left or bottom <= top:
            return io.BytesIO(image_bytes) if image_bytes else image_path

        cropped = img.crop((left, top, right, bottom))
        stream = io.BytesIO()
        fmt = (img.format or "PNG").upper()
        if fmt not in {"PNG", "JPEG", "WEBP", "TIFF", "BMP"}:
            fmt = "PNG"
        cropped.save(stream, format=fmt)
        stream.seek(0)
        return stream
    except Exception:
        return io.BytesIO(image_bytes) if image_bytes else image_path

def _is_placeholder_image(elem: Dict[str, Any]):
    url = elem.get("image_url", "")
    return isinstance(url, str) and "/api/placeholder-img/" in url

def _has_text(value: Any):
    return bool(str(value or "").strip())

def _is_empty_auto_checkbox(elem: Dict[str, Any]):
    return elem.get("type") == "checkbox" and not _has_text(elem.get("label"))

def _is_empty_auto_table(elem: Dict[str, Any]):
    if elem.get("type") != "table" or elem.get("detection") != "ruling-lines":
        return False
    return not any(_has_text(cell.get("content")) for cell in elem.get("cells", []) or [])

def _pdf_font_name(font_family: str, font_weight: str = "normal", font_style: str = "normal"):
    family = (font_family or "").strip()
    family_key = family.lower().replace(" ", "_")
    registered_fonts = set(pdfmetrics.getRegisteredFontNames())
    if family_key in registered_fonts:
        return family_key
    if family in registered_fonts:
        return family

    combined = f"{family} {font_weight} {font_style}".lower()
    is_bold = "bold" in combined or "semibold" in combined or "demibold" in combined
    is_italic = "italic" in combined or "oblique" in combined
    is_serif = "times" in combined or "serif" in combined or "georgia" in combined
    is_mono = "courier" in combined or "mono" in combined or "consolas" in combined

    if is_mono:
        if is_bold and is_italic:
            return "Courier-BoldOblique"
        if is_bold:
            return "Courier-Bold"
        if is_italic:
            return "Courier-Oblique"
        return "Courier"

    if is_serif:
        if is_bold and is_italic:
            return "Times-BoldItalic"
        if is_bold:
            return "Times-Bold"
        if is_italic:
            return "Times-Italic"
        return "Times-Roman"

    if is_bold and is_italic:
        return "Helvetica-BoldOblique"
    if is_bold:
        return "Helvetica-Bold"
    if is_italic:
        return "Helvetica-Oblique"
    return "Helvetica"

def _fit_font_size(text: str, font_name: str, start_size: float, max_width: float, max_height: float):
    font_size = max(4.0, float(start_size or 10.0))
    max_width = max(1.0, float(max_width or 1.0))
    max_height = max(1.0, float(max_height or 1.0))
    while font_size > 4.0:
        width = pdfmetrics.stringWidth(text, font_name, font_size)
        if width <= max_width and font_size * 1.15 <= max_height:
            break
        font_size -= 0.25
    return max(4.0, font_size)

def _draw_single_line(pdf_canvas, text: str, x0: float, y0: float, x1: float, y1: float, page_height: float, font_name: str, font_size: float, color):
    elem_w = max(1.0, x1 - x0)
    elem_h = max(1.0, y1 - y0)
    fitted_size = _fit_font_size(text, font_name, font_size, elem_w, elem_h)
    baseline = page_height - y0 - (fitted_size * 0.85)
    min_baseline = page_height - y1 + max(1.0, (elem_h - fitted_size) / 2.0)
    baseline = max(min_baseline, baseline)

    pdf_canvas.setFillColor(color)
    pdf_canvas.setFont(font_name, fitted_size)
    pdf_canvas.drawString(x0, baseline, text)

def _draw_paragraph_frame(pdf_canvas, content: str, style: ParagraphStyle, x0: float, pdf_y0: float, elem_w: float, elem_h: float):
    font_size = float(style.fontSize or 10.0)
    while font_size > 4.0:
        style.fontSize = font_size
        style.leading = max(font_size * 1.05, min(float(style.leading or font_size * 1.2), font_size * 1.25))
        paragraph = Paragraph(content, style)
        _, needed_h = paragraph.wrap(elem_w, 100000)
        if needed_h <= elem_h or font_size <= 4.25:
            frame = Frame(x0, pdf_y0, elem_w, elem_h, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
            frame.addFromList([paragraph], pdf_canvas)
            return True
        font_size -= 0.25
    return False

def _draw_fitted_cell_text(pdf_canvas, content: str, x0: float, pdf_y0: float, elem_w: float, elem_h: float, font_name: str = "Helvetica"):
    clean = str(content or "").strip()
    if not clean or elem_w <= 4 or elem_h <= 4:
        return False
    style = ParagraphStyle(
        name=f"cell_fit_{abs(hash((clean, x0, pdf_y0))) % 1000000}",
        fontName=font_name,
        fontSize=9,
        leading=10.5,
        textColor=HexColor('#1e293b')
    )
    return _draw_paragraph_frame(
        pdf_canvas,
        _html.escape(clean).replace('\n', '<br/>'),
        style,
        x0 + 2,
        pdf_y0 + 2,
        max(1.0, elem_w - 4),
        max(1.0, elem_h - 4),
    )

def _same_text(a: str, b: str):
    return " ".join((a or "").split()) == " ".join((b or "").split())

def _similar_bbox(a: List[float], b: List[float], tolerance: float = 2.0):
    if not a or not b or len(a) != 4 or len(b) != 4:
        return False
    return all(abs(float(x) - float(y)) <= tolerance for x, y in zip(a, b))

def export_to_pdf(pages_data: List[Dict[str, Any]], output_path: str):
    """
    Exports absolute layout pages to a physical PDF file using ReportLab,
    mapping top-left coordinates to PDF's bottom-left origin.
    """
    logger.info(f"Exporting document to PDF: {output_path}")
    
    # Standard page dimensions (letter is 612x792, A4 is 595x842)
    # We will detect the dimensions from the first page, default to Letter
    first_w = pages_data[0].get("width", 595.0) if pages_data else 595.0
    first_h = pages_data[0].get("height", 842.0) if pages_data else 842.0
    
    pdf_canvas = canvas.Canvas(output_path, pagesize=(first_w, first_h))
    styles = getSampleStyleSheet()
    
    # Try to register common system fonts if available to better match input
    font_map = {
        'arial': 'Arial.ttf',
        'times new roman': 'Times New Roman.ttf',
        'calibri': 'Calibri.ttf',
        'courier new': 'Courier New.ttf',
        'helvetica': 'Arial.ttf',
    }
    windows_font_dir = os.path.join(os.environ.get('WINDIR', 'C:\\Windows'), 'Fonts') if os.name == 'nt' else '/usr/share/fonts'
    for name, file in font_map.items():
        try:
            path = os.path.join(windows_font_dir, file)
            if os.path.exists(path):
                pdfmetrics.registerFont(TTFont(name.replace(' ', '_'), path))
        except Exception:
            pass

    for page_idx, page in enumerate(pages_data):
        # Normalize units: if page width looks like inches (small), scale to points (72 dpi)
        raw_w = page.get("width", 595.0)
        raw_h = page.get("height", 842.0)
        scale = 1.0
        if raw_w and raw_w < 50:
            scale = 72.0
        w = raw_w * scale
        h = raw_h * scale
        pdf_canvas.setPageSize((w, h))

        elements = page.get("elements", [])
        # create a scaled copy of elements for export
        scaled_elements = []
        for elem in elements:
            bbox = elem.get('bbox', [0,0,0,0])
            sb = [c * scale for c in bbox]
            new_elem = dict(elem)
            new_elem['bbox'] = sb
            if elem.get("type") == "table" and isinstance(elem.get("cells"), list):
                new_elem["cells"] = [
                    {**cell, "bbox": [c * scale for c in cell.get("bbox", [0, 0, 0, 0])]}
                    for cell in elem.get("cells", [])
                ]
            scaled_elements.append(new_elem)

        paragraph_regions = [
            (elem.get("content", ""), elem.get("bbox", [0, 0, 0, 0]))
            for elem in scaled_elements
            if elem.get("type") == "paragraph" and elem.get("content")
        ]
        
        for elem in scaled_elements:
            type_ = elem.get("type")
            if _is_empty_auto_checkbox(elem) or _is_empty_auto_table(elem):
                continue

            bbox = elem.get("bbox", [0, 0, 0, 0])
            x0, y0, x1, y1 = bbox
            
            # Map editor coordinate (y=0 at top) to PDF coordinate (y=0 at bottom)
            pdf_y0 = h - y1
            pdf_y1 = h - y0
            elem_w = x1 - x0
            elem_h = y1 - y0
            
            if type_ == "paragraph":
                raw_content = elem.get("content", "")
                # Escape HTML-like chars to avoid ReportLab parser errors
                content = _html.escape(raw_content).replace('\n', '<br/>')
                logger.info(f"ExportEngine: paragraph raw='{raw_content[:200]}' escaped='{content[:200]}'")
                styles_dict = elem.get("styles", {})
                # Determine font name and try to use registered TTF when possible
                font_family = styles_dict.get("font_family", "").strip() or "Helvetica"
                font_weight = styles_dict.get("font_weight", "normal")
                font_style = styles_dict.get("font_style", "normal")
                font_size = styles_dict.get("font_size", 10.0)

                # Use ParagraphStyle with HexColor for textColor
                try:
                    color = HexColor(styles_dict.get("color", "#1e293b"))
                except Exception:
                    color = HexColor('#1e293b')

                # adjust style for narrow columns or headings
                is_heading = False
                try:
                    txt = raw_content.strip()
                    if txt and txt.upper() == txt and len(txt.split()) < 12:
                        is_heading = True
                except Exception:
                    is_heading = False

                # if element is in a narrow column, prefer serif small justified text
                try:
                    page_w = w
                    narrow_col = elem_w < (page_w * 0.45)
                except Exception:
                    narrow_col = False

                if narrow_col and not is_heading:
                    chosen_font = _pdf_font_name("Times New Roman", font_weight, font_style)
                    fs = styles_dict.get('font_size', 9.0)
                    leading = fs * 1.05
                    alignment = TA_JUSTIFY
                elif is_heading:
                    chosen_font = _pdf_font_name(font_family, "bold", font_style)
                    fs = styles_dict.get('font_size', 16.0)
                    leading = fs * 1.2
                    alignment = None
                else:
                    chosen_font = _pdf_font_name(font_family, font_weight, font_style)
                    fs = styles_dict.get('font_size', 10.0)
                    leading = fs * 1.2
                    alignment = None

                p_style = ParagraphStyle(
                    name=f"style_{elem.get('id')}",
                    fontName=chosen_font,
                    fontSize=fs,
                    leading=leading,
                    textColor=color,
                    alignment=(alignment if alignment is not None else TA_LEFT)
                )
                
                if "\n" not in raw_content and "<br" not in raw_content.lower():
                    _draw_single_line(
                        pdf_canvas,
                        raw_content,
                        x0,
                        y0,
                        x1,
                        y1,
                        h,
                        chosen_font,
                        fs,
                        color,
                    )
                else:
                    _draw_paragraph_frame(pdf_canvas, content, p_style, x0, pdf_y0, elem_w, elem_h)
                
            elif type_ == "image":
                # Resolve candidate image paths from element metadata and workspace
                image_path = None
                image_bytes = _data_url_bytes(elem.get("image_url", ""))
                # 1) absolute path present on element
                cand = elem.get("image_path") or elem.get("image_path_abs")
                if cand and os.path.exists(cand):
                    image_path = cand

                # 2) image_url referencing task-image endpoint: /api/task-image/{task_id}/{page}/{img}
                if not image_path and elem.get("image_url") and isinstance(elem.get("image_url"), str):
                    url = elem.get("image_url")
                    parts = _task_image_parts_from_url(url)
                    if parts:
                        task_id, page_idx, img_name = parts
                        image_path = _resolve_task_image_path(task_id, page_idx, img_name)

                # 3) image_filename with optional page/task in element
                if not image_path and elem.get("image_filename"):
                    img_name = elem.get("image_filename")
                    task_id = elem.get("task_id") or elem.get("task")
                    page_idx = elem.get("page_index") or elem.get("page")
                    if task_id and page_idx is not None:
                        image_path = _resolve_task_image_path(str(task_id), page_idx, img_name)

                if (image_path and os.path.exists(image_path)) or image_bytes:
                    try:
                        logger.info(f"ExportEngine: drawing image for elem {elem.get('id')}")
                        img_source = _cropped_image_stream(image_path=image_path, image_bytes=image_bytes, crop=elem.get("crop"))
                        img_reader = ImageReader(img_source)
                        pdf_canvas.drawImage(img_reader, x0, pdf_y0, width=elem_w, height=elem_h)
                    except Exception:
                        logger.exception(f"ExportEngine: failed to draw image {image_path} for elem {elem.get('id')}")
                elif not _is_placeholder_image(elem):
                    logger.info(f"ExportEngine: skipping unresolved image elem {elem.get('id')}")
                
            elif type_ == "checkbox":
                checked = elem.get("checked", False)
                label = elem.get("label", "")
                box_size = min(14.0, max(7.0, elem_h))
                label_x = x0 + box_size + 5
                label_w = max(1.0, x1 - label_x)
                label_size = _fit_font_size(label, "Helvetica", 10, label_w, elem_h)
                if not label.strip() or label_size <= 4.0:
                    continue

                # Draw square box
                pdf_canvas.setStrokeColorRGB(0.2, 0.2, 0.2)
                pdf_canvas.rect(x0, pdf_y0 + max(0.0, (elem_h - box_size) / 2.0), box_size, box_size, stroke=True)
                if checked:
                    # Draw a checkmark X
                    box_y = pdf_y0 + max(0.0, (elem_h - box_size) / 2.0)
                    pdf_canvas.line(x0, box_y, x0 + box_size, box_y + box_size)
                    pdf_canvas.line(x0, box_y + box_size, x0 + box_size, box_y)
                # Draw label
                pdf_canvas.setFont("Helvetica", label_size)
                pdf_canvas.setFillColorRGB(0.1, 0.1, 0.1)
                pdf_canvas.drawString(label_x, pdf_y0 + max(1.0, (elem_h - label_size) / 2.0), label)
                
            elif type_ == "table":
                cells = elem.get("cells", [])
                # Draw outer border
                pdf_canvas.setStrokeColorRGB(0.4, 0.4, 0.4)
                pdf_canvas.rect(x0, pdf_y0, elem_w, elem_h, stroke=True)
                
                # Draw cells and text
                for cell in cells:
                    cx0, cy0, cx1, cy1 = cell.get("bbox", [0, 0, 0, 0])
                    c_pdf_y0 = h - cy1
                    cw = cx1 - cx0
                    ch = cy1 - cy0
                    
                    # Cell border
                    pdf_canvas.rect(cx0, c_pdf_y0, cw, ch, stroke=True)
                    
                    # Cell text using Frame
                    c_text = cell.get("content", "")
                    if any(_same_text(c_text, p_text) and _similar_bbox(cell.get("bbox", []), p_bbox) for p_text, p_bbox in paragraph_regions):
                        continue
                    logger.info(f"ExportEngine: cell raw='{cell.get('content','')[:120]}'")
                    _draw_fitted_cell_text(pdf_canvas, c_text, cx0, c_pdf_y0, cw, ch)
                    
        # Go to next page
        pdf_canvas.showPage()
        
    pdf_canvas.save()
    logger.info("PDF generated successfully.")

def export_to_docx(pages_data: List[Dict[str, Any]], output_path: str):
    """
    Exports reconstructed elements to DOCX format in reading order.
    Word uses flowable layouts, so elements are sorted top-to-bottom.
    """
    logger.info(f"Exporting document to DOCX: {output_path}")
    doc = Document()
    
    for page_idx, page in enumerate(pages_data):
        if page_idx > 0:
            doc.add_page_break()
            
        elements = page.get("elements", [])
        
        # Sort elements by top, then left
        sorted_elements = sorted(elements, key=lambda el: (el["bbox"][1], el["bbox"][0]))
        
        for elem in sorted_elements:
            type_ = elem.get("type")
            
            if type_ == "paragraph":
                content = elem.get("content", "")
                styles_dict = elem.get("styles", {})

                # Detect heading or normal
                font_sz = styles_dict.get("font_size", 11.0)

                if font_sz > 14:
                    p = doc.add_heading(level=1)
                    p.paragraph_format.space_before = Pt(12)
                    p.paragraph_format.space_after = Pt(6)
                else:
                    p = doc.add_paragraph()
                    p.paragraph_format.space_after = Pt(4)

                run = p.add_run(content)
                font_family = styles_dict.get("font_family") or 'Calibri'
                try:
                    run.font.name = font_family
                except Exception:
                    run.font.name = 'Calibri'
                run.font.size = Pt(font_sz)
                if "bold" in (styles_dict.get("font_family", "") or "").lower() or styles_dict.get("font_weight") == "bold":
                    run.bold = True
                if "italic" in (styles_dict.get("font_family", "") or "").lower() or styles_dict.get("font_style") == "italic":
                    run.italic = True
                    
            elif type_ == "table":
                rows_count = elem.get("rows", 1)
                cols_count = elem.get("cols", 1)
                cells = elem.get("cells", [])
                
                table = doc.add_table(rows=rows_count, cols=cols_count)
                table.style = 'Table Grid'
                
                for cell_data in cells:
                    r = cell_data.get("row", 0)
                    c = cell_data.get("col", 0)
                    if r < len(table.rows) and c < len(table.columns):
                        cell = table.cell(r, c)
                        cell.text = cell_data.get("content", "")
                        
            elif type_ == "checkbox":
                label = elem.get("label", "")
                checked = elem.get("checked", False)
                box_symbol = "[X] " if checked else "[ ] "
                
                p = doc.add_paragraph()
                p.paragraph_format.space_after = Pt(2)
                run_box = p.add_run(box_symbol)
                run_box.bold = True
                run_text = p.add_run(label)
                run_text.font.size = Pt(10)
                
            elif type_ == "image":
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(6)
                p.paragraph_format.space_after = Pt(6)
                run = p.add_run()
                image_bytes = _data_url_bytes(elem.get("image_url", ""))
                image_path = elem.get("image_path") if elem.get("image_path") and os.path.exists(elem.get("image_path")) else None
                if not image_path and elem.get("image_url"):
                    parts = _task_image_parts_from_url(elem.get("image_url"))
                    if parts:
                        image_path = _resolve_task_image_path(*parts)
                try:
                    bbox = elem.get("bbox", [0, 0, 144, 72])
                    width_in = max(0.25, min(7.0, (bbox[2] - bbox[0]) / 96.0))
                    img_source = _cropped_image_stream(image_path=image_path, image_bytes=image_bytes, crop=elem.get("crop"))
                    if img_source:
                        run.add_picture(img_source, width=Inches(width_in))
                    elif image_path:
                        run.add_picture(image_path, width=Inches(width_in))
                    else:
                        fallback = p.add_run("[Image Block]")
                        fallback.italic = True
                except Exception:
                    fallback = p.add_run("[Image Block]")
                    fallback.italic = True
                
    doc.save(output_path)
    logger.info("DOCX generated successfully.")

def export_to_html(pages_data: List[Dict[str, Any]], output_path: str):
    """
    Exports to absolute HTML layout matching canvas dimensions and element placements.
    """
    logger.info(f"Exporting document to HTML: {output_path}")
    
    html = []
    html.append("<!DOCTYPE html>")
    html.append("<html>")
    html.append("<head>")
    html.append("<meta charset='utf-8'>")
    html.append("<title>Reconstructed Document</title>")
    html.append("<style>")
    html.append("  body { background: #0f172a; color: #f8fafc; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; padding: 20px; margin: 0; }")
    html.append("  .page { position: relative; background: #ffffff; border-radius: 8px; box-shadow: 0 10px 25px -5px rgba(0,0,0,0.5); margin: 30px auto; overflow: hidden; }")
    html.append("  .text-block { position: absolute; box-sizing: border-box; line-height: 1.2; word-wrap: break-word; color: #1e293b; }")
    html.append("  .image-block { position: absolute; box-sizing: border-box; border: 2px dashed #94a3b8; background: #f1f5f9; display: flex; align-items: center; justify-content: center; color: #64748b; font-size: 11px; font-weight: 500; text-align: center; }")
    html.append("  .checkbox-block { position: absolute; display: flex; align-items: center; font-size: 13px; color: #1e293b; }")
    html.append("  .checkbox-box { width: 14px; height: 14px; border: 1.5px solid #475569; border-radius: 3px; margin-right: 8px; display: inline-flex; align-items: center; justify-content: center; font-weight: bold; font-size: 10px; color: #1e293b; }")
    html.append("  .table-block { position: absolute; border-collapse: collapse; border: 1px solid #94a3b8; font-size: 12px; }")
    html.append("  .table-cell { border: 1px solid #cbd5e1; padding: 4px 6px; color: #1e293b; vertical-align: top; }")
    html.append("</style>")
    html.append("</head>")
    html.append("<body>")
    
    for page_idx, page in enumerate(pages_data):
        w = page.get("width", 595.0)
        h = page.get("height", 842.0)
        elements = page.get("elements", [])
        
        # Detect simple two-column layouts by clustering element x-centers
        col_html_fragments = []
        centers = []
        for el in elements:
            bb = el.get('bbox', [0,0,0,0])
            # if small page units, normalize centers by scaling factor
            cx = (bb[0] + bb[2]) / 2.0
            centers.append(cx)

        use_two_col = False
        left_bound = right_bound = None
        if len(centers) >= 3:
            mid = sorted(centers)[len(centers)//2]
            left_cluster = [c for c in centers if c <= mid]
            right_cluster = [c for c in centers if c > mid]
            if left_cluster and right_cluster:
                # compute bounding boxes to check separation
                left_max = max([el.get('bbox',[0,0,0,0])[2] for el in elements if ((el.get('bbox',[0,0,0,0])[0]+el.get('bbox',[0,0,0,0])[2])/2.0) <= mid])
                right_min = min([el.get('bbox',[0,0,0,0])[0] for el in elements if ((el.get('bbox',[0,0,0,0])[0]+el.get('bbox',[0,0,0,0])[2])/2.0) > mid])
                if (right_min - left_max) > 40:  # substantial gap in pixels
                    use_two_col = True
                    left_bound = left_max
                    right_bound = right_min

        # open page wrapper
        html.append(f"  <div class='page' style='width: {w}px; height: {h}px;'>")

        if use_two_col:
            # create two absolute column containers
            left_w = left_bound - 0
            right_w = w - right_bound
            html.append(f"    <div class='col-left' style='position:absolute; left:0px; top:0px; width:{left_w}px; height:{h}px;'>")
            for elem in [e for e in elements if ((e.get('bbox',[0,0,0,0])[0]+e.get('bbox',[0,0,0,0])[2])/2.0) <= mid]:
                x0,y0,x1,y1 = elem.get('bbox',[0,0,0,0])
                ew = x1-x0; eh = y1-y0
                rel_left = x0 - 0
                rel_top = y0 - 0
                if elem.get('type') == 'paragraph':
                    content_raw = elem.get('content','')
                    content = _html.escape(content_raw).replace('\n','<br>')
                    styles = elem.get('styles',{})
                    font_fam = styles.get('font_family','Arial')
                    font_sz = styles.get('font_size',None)

                    # heading detection: short all-caps lines or explicit large font
                    is_heading = False
                    try:
                        txt = content_raw.strip()
                        if txt and txt.upper() == txt and len(txt.split()) < 12:
                            is_heading = True
                        if font_sz and font_sz > 14:
                            is_heading = True
                    except Exception:
                        pass

                    # narrow column detection
                    try:
                        narrow_col = ew < (w * 0.45)
                    except Exception:
                        narrow_col = False

                    if narrow_col and not is_heading:
                        # serif, small, justified
                        css_font = font_fam if 'Times' in font_fam or 'Serif' in font_fam else 'Times New Roman'
                        css_size = font_sz or 9
                        style_str = f"left: {rel_left}px; top: {rel_top}px; width: {ew}px; height: {eh}px; font-family: {css_font}, serif; font-size: {css_size}px; line-height: 1.05; text-align: justify; color: {styles.get('color','#1e293b')};"
                    elif is_heading:
                        css_size = font_sz or 16
                        style_str = f"left: {rel_left}px; top: {rel_top}px; width: {ew}px; height: {eh}px; font-family: {font_fam}, sans-serif; font-size: {css_size}px; font-weight: 700; margin-bottom: 8px; color: {styles.get('color','#1e293b')};"
                    else:
                        css_size = font_sz or 11
                        style_str = f"left: {rel_left}px; top: {rel_top}px; width: {ew}px; height: {eh}px; font-family: {font_fam}, sans-serif; font-size: {css_size}px; line-height: 1.2; text-align: left; color: {styles.get('color','#1e293b')};"

                    html.append(f"      <div class='text-block' style='{style_str}'>{content}</div>")
                else:
                    # fallback to standard rendering below
                    col_html_fragments.append(elem)
            html.append("    </div>")
            html.append(f"    <div class='col-right' style='position:absolute; left:{right_bound}px; top:0px; width:{right_w}px; height:{h}px;'>")
            for elem in [e for e in elements if ((e.get('bbox',[0,0,0,0])[0]+e.get('bbox',[0,0,0,0])[2])/2.0) > mid]:
                x0,y0,x1,y1 = elem.get('bbox',[0,0,0,0])
                ew = x1-x0; eh = y1-y0
                rel_left = x0 - right_bound
                rel_top = y0 - 0
                if elem.get('type') == 'paragraph':
                    content = _html.escape(elem.get('content','')).replace('\n','<br>')
                    styles = elem.get('styles',{})
                    font_fam = styles.get('font_family','Arial')
                    font_sz = styles.get('font_size',9.0)
                    font_wt = styles.get('font_weight','normal')
                    color = styles.get('color','#1e293b')
                    align = styles.get('align','left')
                    style_str = f"left: {rel_left}px; top: {rel_top}px; width: {ew}px; height: {eh}px; font-family: {font_fam}, serif; font-size: {font_sz}px; font-weight: {font_wt}; color: {color}; text-align: {align};"
                    html.append(f"      <div class='text-block' style='{style_str}'>{content}</div>")
                else:
                    col_html_fragments.append(elem)
            html.append("    </div>")

            # Render any remaining elements that weren't paragraphs into the main page flow
            for elem in col_html_fragments:
                elements_to_render = [elem]
                for _elem in elements_to_render:
                    type_ = _elem.get('type')
                    bbox = _elem.get('bbox', [0,0,0,0])
                    x0, y0, x1, y1 = bbox
                    ew = x1 - x0
                    eh = y1 - y0
                    if type_ == 'image':
                        style_str = f"left: {x0}px; top: {y0}px; width: {ew}px; height: {eh}px;"
                        html.append(f"    <div class='image-block' style='{style_str}'>Image Block</div>")
                    elif type_ == 'checkbox':
                        checked = _elem.get('checked', False)
                        label = _elem.get('label', '')
                        style_str = f"left: {x0}px; top: {y0}px; height: {eh}px;"
                        box_char = '✓' if checked else ''
                        html.append(f"    <div class='checkbox-block' style='{style_str}'>")
                        html.append(f"      <span class='checkbox-box'>{box_char}</span>")
                        html.append(f"      <span>{label}</span>")
                        html.append("    </div")
            html.append("  </div>")
            continue

        # default single-page absolute rendering
        for elem in elements:
            type_ = elem.get("type")
            bbox = elem.get("bbox", [0,0,0,0])
            x0, y0, x1, y1 = bbox
            ew = x1 - x0
            eh = y1 - y0
            
            if type_ == "paragraph":
                content = elem.get("content", "")
                content = _html.escape(content).replace("\n", "<br>")
                styles = elem.get("styles", {})
                font_fam = styles.get("font_family", "Arial")
                font_sz = styles.get("font_size", 11.0)
                font_wt = styles.get("font_weight", "normal")
                color = styles.get("color", "#1e293b")
                align = styles.get("align", "left")
                
                style_str = (
                    f"left: {x0}px; top: {y0}px; width: {ew}px; height: {eh}px; "
                    f"font-family: {font_fam}, sans-serif; font-size: {font_sz}px; "
                    f"font-weight: {font_wt}; color: {color}; text-align: {align};"
                )
                html.append(f"    <div class='text-block' style='{style_str}'>{content}</div>")
                
            elif type_ == "image":
                style_str = f"left: {x0}px; top: {y0}px; width: {ew}px; height: {eh}px;"
                img_tag = ""
                if elem.get("image_url"):
                    img_tag = f"<img src=\"{elem.get('image_url')}\" style=\"width:100%;height:100%;object-fit:contain;\" />"
                elif elem.get("image_path"):
                    # convert to relative path under workspace if possible (best-effort)
                    img_tag = f"<img src=\"{elem.get('image_path')}\" style=\"width:100%;height:100%;object-fit:contain;\" />"
                else:
                    img_tag = "Image Block"
                html.append(f"    <div class='image-block' style='{style_str}'>{img_tag}</div>")
                
            elif type_ == "checkbox":
                checked = elem.get("checked", False)
                label = elem.get("label", "")
                style_str = f"left: {x0}px; top: {y0}px; height: {eh}px;"
                box_char = "✓" if checked else ""
                html.append(f"    <div class='checkbox-block' style='{style_str}'>")
                html.append(f"      <span class='checkbox-box'>{box_char}</span>")
                html.append(f"      <span>{label}</span>")
                html.append("    </div>")
                
            elif type_ == "table":
                cells = elem.get("cells", [])
                # render table as absolutely positioned container with per-cell divs to preserve exact bbox
                container_style = f"position: absolute; left: {x0}px; top: {y0}px; width: {ew}px; height: {eh}px;"
                html.append(f"    <div class='table-block' style='{container_style}'>")

                for cell in cells:
                    cb = cell.get("bbox", [0,0,0,0])
                    cx0, cy0, cx1, cy1 = cb
                    cw = cx1 - cx0
                    ch = cy1 - cy0
                    rel_left = cx0 - x0
                    rel_top = cy0 - y0
                    cell_content = _html.escape(cell.get("content", "")).replace("\n", "<br>")
                    cell_style = (
                        f"position: absolute; left: {rel_left}px; top: {rel_top}px; "
                        f"width: {cw}px; height: {ch}px; box-sizing: border-box; padding: 4px;"
                    )
                    html.append(f"      <div class='table-cell' style='{cell_style}'>{cell_content}</div>")

                html.append("    </div>")
                
        html.append("  </div>")
        
    html.append("</body>")
    html.append("</html>")
    
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
        
    logger.info("HTML generated successfully.")
