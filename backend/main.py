import os
import json
import uuid
import shutil
import logging
from fastapi.applications import FastAPI
from fastapi import UploadFile, File, Form, BackgroundTasks, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from PIL import Image, ImageDraw
import io
import fitz # PyMuPDF
from typing import Dict, List, Any

# Import local engines
from ocr_service import extract_from_digital_pdf, run_scanned_image_ocr, detect_hardware, page_has_text
from reconstruction_engine import repair_layout
from export_engine import export_to_pdf, export_to_docx, export_to_html

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("MainBackend")

app = FastAPI(title="Chandra OCR Offline Reconstruction Backend")

# Dev reload trigger: harmless comment to force the uvicorn reloader to pick up
# edits in other modules during development.

# Enable CORS for React dev server
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Workspace base directory within the scratch space
WORKSPACE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "workspace")
os.makedirs(WORKSPACE_DIR, exist_ok=True)

# Task storage status
# Tasks metadata schema: { task_id: { "status": "pending"|"processing"|"completed"|"failed", "pages": 0, "progress": 0, "filename": "" } }
TASKS_DB: Dict[str, Dict[str, Any]] = {}

def process_document_task(task_id: str, file_path: str, original_filename: str):
    """
    Background worker that converts PDF pages into images and processes layout OCR.
    """
    TASKS_DB[task_id]["status"] = "processing"
    TASKS_DB[task_id]["progress"] = 10
    
    task_dir = os.path.join(WORKSPACE_DIR, task_id)
    os.makedirs(task_dir, exist_ok=True)
    
    is_pdf = original_filename.lower().endswith(".pdf")
    
    try:
        pages_processed = 0
        page_count = 0
        
        if is_pdf:
            # 1. Open PDF using PyMuPDF to extract page count and render page images
            doc = fitz.open(file_path)
            page_count = len(doc)
            TASKS_DB[task_id]["pages"] = page_count
            
            logger.info(f"Processing PDF '{original_filename}' with {page_count} pages.")
            
            for page_idx in range(page_count):
                # Update progress
                progress_val = int(10 + (page_idx / page_count) * 80)
                TASKS_DB[task_id]["progress"] = progress_val
                
                # Render page image to file
                page = doc[page_idx]
                pix = page.get_pixmap(dpi=150) # 150 DPI is standard for clear web canvas view
                img_data = pix.tobytes("png")
                
                img_filename = f"page_{page_idx}.png"
                img_path = os.path.join(task_dir, img_filename)
                with open(img_path, "wb") as f:
                    f.write(img_data)
                
                # Run OCR / Layout extraction on page
                # First try direct extraction (retains coordinates/tables for digital PDFs)
                # Pass rendered page image and image save dir so image blocks can be cropped and saved
                images_dir = os.path.join(task_dir, "images")
                page_image_path = os.path.join(task_dir, img_filename)
                page_data = extract_from_digital_pdf(file_path, page_idx, page_image_path, images_dir, task_id)
                
                # If digital extraction yielded little or no text elements (scanned PDF), run OCR on the rendered image
                text_elements = [el for el in page_data.get("elements", []) if el["type"] == "paragraph"]
                if not text_elements:
                    logger.info(f"Page {page_idx} appears scanned. Executing image-based OCR...")
                    page_data = run_scanned_image_ocr(img_path)
                
                # Save page data to JSON
                json_filename = f"data_{page_idx}.json"
                json_path = os.path.join(task_dir, json_filename)
                # Save initial page data
                with open(json_path, "w", encoding="utf-8") as f:
                    json.dump(page_data, f, indent=2)

                # Crop and save any detected image blocks as separate files, and update page_data
                try:
                    images_dir = os.path.join(task_dir, "images")
                    os.makedirs(images_dir, exist_ok=True)

                    # Load the rendered page image we produced earlier (page_{page_idx}.png)
                    pil_img = None
                    try:
                        pil_img = Image.open(os.path.join(task_dir, f"page_{page_idx}.png"))
                    except Exception:
                        pil_img = None

                    # Compute scale from layout coordinates to rendered pixels.
                    # Digital PDF extraction uses PDF points; scanned OCR fallback uses image pixels.
                    try:
                        pix = page.get_pixmap(dpi=150)
                        layout_w = float(page_data.get("width") or page.rect.width)
                        layout_h = float(page_data.get("height") or page.rect.height)
                        scale_x = pix.width / layout_w if layout_w else (150.0/72.0)
                        scale_y = pix.height / layout_h if layout_h else (150.0/72.0)
                    except Exception:
                        scale_x = scale_y = 150.0/72.0

                    image_cache = {}
                    image_cache.setdefault(str(page_idx), [])

                    changed = False
                    for img_idx, elem in enumerate(list(page_data.get("elements", []))):
                        if elem.get("type") != "image":
                            continue
                        bbox = elem.get("bbox") or [0,0,0,0]
                        # bbox assumed to be in PDF points with origin at top-left (pdfplumber/fitz)
                        x0_pt, y0_pt, x1_pt, y1_pt = [float(x) for x in bbox]

                        # Convert to pixels on the rendered page image
                        px0 = int(round(x0_pt * scale_x))
                        py0 = int(round(y0_pt * scale_y))
                        px1 = int(round(x1_pt * scale_x))
                        py1 = int(round(y1_pt * scale_y))

                        # Ensure bounds are within image
                        if pil_img is not None:
                            W, H = pil_img.size
                            px0 = max(0, min(W-1, px0))
                            px1 = max(0, min(W, px1))
                            py0 = max(0, min(H-1, py0))
                            py1 = max(0, min(H, py1))

                        # Skip invalid boxes
                        if px1 <= px0 or py1 <= py0:
                            continue

                        # Crop and save
                        try:
                            crop = pil_img.crop((px0, py0, px1, py1)) if pil_img is not None else None
                            img_name = f"page{page_idx}_img{img_idx}_{uuid.uuid4().hex[:6]}.png"
                            img_path = os.path.join(images_dir, img_name)
                            if crop is not None:
                                crop.save(img_path, format="PNG")
                            else:
                                # If we couldn't crop, attempt to extract image stream via fitz
                                try:
                                    xrefs = [i[0] for i in page.get_images(full=True)]
                                    if xrefs:
                                        xref = xrefs[0]
                                        img_info = doc.extract_image(xref)
                                        with open(img_path, "wb") as _f:
                                            _f.write(img_info["image"])
                                except Exception:
                                    pass

                            # Update element metadata with saved image path and URL
                            elem["image_path"] = img_path
                            elem["image_filename"] = img_name
                            elem["image_url"] = f"/api/task-image/{task_id}/{page_idx}/{img_name}"

                            image_cache[str(page_idx)].append({
                                "id": elem.get("id"),
                                "file": img_name,
                                "bbox_pts": [x0_pt, y0_pt, x1_pt, y1_pt],
                                "bbox_px": [px0, py0, px1, py1]
                            })
                            changed = True
                        except Exception as ie:
                            logger.warning(f"Failed to crop/save image for task {task_id} page {page_idx}: {ie}")

                    # Persist updated page JSON if modified
                    if changed:
                        with open(json_path, "w", encoding="utf-8") as f:
                            json.dump(page_data, f, indent=2)

                    # Save image cache file at task level
                    if image_cache:
                        cache_path = os.path.join(task_dir, "image_cache.json")
                        try:
                            # merge existing cache
                            if os.path.exists(cache_path):
                                with open(cache_path, "r", encoding="utf-8") as cf:
                                    existing = json.load(cf)
                            else:
                                existing = {}
                            existing.update(image_cache)
                            with open(cache_path, "w", encoding="utf-8") as cf:
                                json.dump(existing, cf, indent=2)
                        except Exception as ce:
                            logger.warning(f"Failed to write image cache for task {task_id}: {ce}")
                except Exception as e:
                    logger.warning(f"Failed image crop/save pass for task {task_id} page {page_idx}: {e}")
                
                pages_processed += 1
                
            doc.close()
        else:
            # Single image upload (PNG, JPG, TIFF, etc.)
            page_count = 1
            TASKS_DB[task_id]["pages"] = 1
            
            # Copy original image to task dir
            img_extension = os.path.splitext(original_filename)[1] or ".png"
            img_filename = f"page_0{img_extension}"
            img_path = os.path.join(task_dir, img_filename)
            shutil.copy2(file_path, img_path)
            
            # Standardize image to PNG for UI serving
            if img_extension.lower() != ".png":
                img_png_path = os.path.join(task_dir, "page_0.png")
                with Image.open(img_path) as im:
                    im.save(img_png_path, "PNG")
                img_path = img_png_path
            else:
                # If it's already a PNG we may have written it as page_0.png above.
                # Avoid copying the file onto itself which raises WinError 32 on Windows.
                dest_png = os.path.join(task_dir, "page_0.png")
                if os.path.abspath(img_path) != os.path.abspath(dest_png):
                    shutil.copy2(img_path, dest_png)
                
            # Run image-based OCR
            TASKS_DB[task_id]["progress"] = 50
            page_data = run_scanned_image_ocr(img_path)
            
            # Save page data
            try:
                images_dir = os.path.join(task_dir, "images", "page_0")
                os.makedirs(images_dir, exist_ok=True)
                image_cache = {"0": []}
                with Image.open(img_path) as pil_img:
                    W, H = pil_img.size
                    changed = False
                    for img_idx, elem in enumerate(page_data.get("elements", [])):
                        if elem.get("type") != "image":
                            continue
                        bbox = elem.get("bbox") or [0, 0, 0, 0]
                        x0, y0, x1, y1 = [float(v) for v in bbox]
                        px0 = max(0, min(W - 1, int(round(x0))))
                        py0 = max(0, min(H - 1, int(round(y0))))
                        px1 = max(0, min(W, int(round(x1))))
                        py1 = max(0, min(H, int(round(y1))))
                        if px1 <= px0 or py1 <= py0:
                            continue
                        crop = pil_img.crop((px0, py0, px1, py1))
                        img_name = f"img_{uuid.uuid4().hex[:8]}.png"
                        crop_path = os.path.join(images_dir, img_name)
                        crop.save(crop_path, "PNG")
                        elem["image_path"] = crop_path
                        elem["image_filename"] = img_name
                        elem["image_url"] = f"/api/task-image/{task_id}/0/{img_name}"
                        image_cache["0"].append({
                            "id": elem.get("id"),
                            "file": img_name,
                            "bbox_pts": [x0, y0, x1, y1],
                            "bbox_px": [px0, py0, px1, py1]
                        })
                        changed = True
                if changed:
                    with open(os.path.join(task_dir, "image_cache.json"), "w", encoding="utf-8") as cf:
                        json.dump(image_cache, cf, indent=2)
            except Exception as e:
                logger.warning(f"Failed to crop/save scanned image regions for task {task_id}: {e}")

            json_path = os.path.join(task_dir, "data_0.json")
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(page_data, f, indent=2)
                
            TASKS_DB[task_id]["progress"] = 90
            
        TASKS_DB[task_id]["status"] = "completed"
        TASKS_DB[task_id]["progress"] = 100
        logger.info(f"Finished processing task {task_id}.")
        
        # Create project-style storage layout for easier integration and metadata
        try:
            uploads_dir = os.path.join(task_dir, "uploads")
            extracted_dir = os.path.join(task_dir, "extracted_images")
            metadata_dir = os.path.join(task_dir, "metadata")
            output_dir = os.path.join(task_dir, "output")
            os.makedirs(uploads_dir, exist_ok=True)
            os.makedirs(extracted_dir, exist_ok=True)
            os.makedirs(metadata_dir, exist_ok=True)
            os.makedirs(output_dir, exist_ok=True)

            # copy original upload into uploads/
            try:
                saved_input = os.path.join(task_dir, f"input{os.path.splitext(original_filename)[1]}")
                if os.path.exists(saved_input):
                    shutil.copy2(saved_input, os.path.join(uploads_dir, os.path.basename(saved_input)))
            except Exception:
                pass

            # Consolidate per-page JSON into a single layout.json and copy images
            layout = {"task_id": task_id, "pages": []}
            for p in range(TASKS_DB[task_id].get("pages", 0)):
                page_json = os.path.join(task_dir, f"data_{p}.json")
                if not os.path.exists(page_json):
                    # fallback to cache
                    page_json = os.path.join(task_dir, f"orig_data_{p}.json")
                try:
                    with open(page_json, "r", encoding="utf-8") as pf:
                        pdata = json.load(pf)
                except Exception:
                    pdata = {"width": 595.0, "height": 842.0, "elements": []}

                # Ensure elements include standardized image metadata and copy images into extracted_images/page_N/
                elems = []
                for el in pdata.get("elements", []):
                    nel = dict(el)
                    if nel.get("type") == "image":
                        img_file = nel.get("image_filename") or (nel.get("image_path") and os.path.basename(nel.get("image_path")))
                        page_img_dir = os.path.join(extracted_dir, f"page_{p}")
                        os.makedirs(page_img_dir, exist_ok=True)
                        if nel.get("image_path") and os.path.exists(nel.get("image_path")):
                            try:
                                dst = os.path.join(page_img_dir, os.path.basename(nel.get("image_path")))
                                shutil.copy2(nel.get("image_path"), dst)
                                nel["image_path"] = dst
                                img_file = os.path.basename(dst)
                            except Exception:
                                pass
                        elif nel.get("image_filename"):
                            # try existing images folder
                            cand1 = os.path.join(task_dir, "images", f"page_{p}", nel.get("image_filename"))
                            cand2 = os.path.join(task_dir, "images", nel.get("image_filename"))
                            for cand in (cand1, cand2):
                                if os.path.exists(cand):
                                    try:
                                        dst = os.path.join(page_img_dir, os.path.basename(cand))
                                        shutil.copy2(cand, dst)
                                        nel["image_path"] = dst
                                        img_file = os.path.basename(dst)
                                        break
                                    except Exception:
                                        pass

                        # Provide normalized numeric fields x,y,width,height (from bbox)
                        bb = nel.get("bbox") or [0,0,0,0]
                        try:
                            x0, y0, x1, y1 = [float(v) for v in bb]
                            nel["page"] = p
                            nel["x"] = x0
                            nel["y"] = y0
                            nel["width"] = x1 - x0
                            nel["height"] = y1 - y0
                            nel["file"] = img_file
                            nel["image_type"] = nel.get("image_type") or "raster"
                        except Exception:
                            pass
                    elems.append(nel)

                layout["pages"].append({
                    "page": p,
                    "width": pdata.get("width", 595.0),
                    "height": pdata.get("height", 842.0),
                    "elements": elems
                })

            # write layout.json
            layout_path = os.path.join(metadata_dir, "layout.json")
            try:
                with open(layout_path, "w", encoding="utf-8") as lf:
                    json.dump(layout, lf, indent=2)
            except Exception:
                logger.warning(f"Failed to write consolidated layout.json for task {task_id}")
        except Exception as e:
            logger.warning(f"Failed to create project-style storage for task {task_id}: {e}")
    except Exception as e:
        TASKS_DB[task_id]["status"] = "failed"
        logger.error(f"Failed to process task {task_id}: {e}", exc_info=True)


def generate_initial_cache(task_id: str, file_path: str, original_filename: str):
    """
    Generate initial cached JSON files from the uploaded document so the editor
    can display the original reconstruction immediately from cache.
    """
    task_dir = os.path.join(WORKSPACE_DIR, task_id)
    os.makedirs(task_dir, exist_ok=True)

    is_pdf = original_filename.lower().endswith('.pdf')
    try:
        if is_pdf:
            doc = fitz.open(file_path)
            page_count = len(doc)
            for page_idx in range(page_count):
                # Render a page PNG to allow image cropping during extraction
                page = doc[page_idx]
                pix = page.get_pixmap(dpi=150)
                img_data = pix.tobytes("png")
                png_path = os.path.join(task_dir, f"_cache_page_{page_idx}.png")
                with open(png_path, 'wb') as pf:
                    pf.write(img_data)

                images_dir = os.path.join(task_dir, "images")
                page_data = extract_from_digital_pdf(file_path, page_idx, png_path, images_dir, task_id)
                # if nothing found, try OCR on rendered page
                text_elements = [el for el in page_data.get('elements', []) if el.get('type') == 'paragraph']
                if not text_elements:
                    pix = doc[page_idx].get_pixmap(dpi=150)
                    img_data = pix.tobytes('png')
                    img_path = os.path.join(task_dir, f'_cache_page_{page_idx}.png')
                    with open(img_path, 'wb') as f:
                        f.write(img_data)
                    page_data = run_scanned_image_ocr(img_path)

                cache_path = os.path.join(task_dir, f'orig_data_{page_idx}.json')
                with open(cache_path, 'w', encoding='utf-8') as f:
                    json.dump(page_data, f, indent=2)
            doc.close()
        else:
            # single image
            img_extension = os.path.splitext(original_filename)[1] or '.png'
            img_filename = f'input{img_extension}'
            img_path = os.path.join(task_dir, img_filename)
            # Ensure PNG for OCR
            png_path = os.path.join(task_dir, 'page_0_cache.png')
            try:
                with Image.open(img_path) as im:
                    im.save(png_path, 'PNG')
            except Exception:
                png_path = img_path

            page_data = run_scanned_image_ocr(png_path)
            cache_path = os.path.join(task_dir, 'orig_data_0.json')
            with open(cache_path, 'w', encoding='utf-8') as f:
                json.dump(page_data, f, indent=2)
    except Exception as e:
        logger.warning(f"Failed to generate initial cache for {task_id}: {e}")

@app.post("/api/upload")
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...)
):
    """
    Uploads a document (PDF or Image), generates a task, and runs background processing.
    """
    task_id = str(uuid.uuid4())
    logger.info(f"Received file upload: '{file.filename}'. Generated task ID: {task_id}")
    
    # Save uploaded file in workspace
    task_dir = os.path.join(WORKSPACE_DIR, task_id)
    os.makedirs(task_dir, exist_ok=True)
    
    file_ext = os.path.splitext(file.filename)[1]
    saved_file_path = os.path.join(task_dir, f"input{file_ext}")
    
    with open(saved_file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
        
    TASKS_DB[task_id] = {
        "status": "pending",
        "pages": 0,
        "progress": 0,
        "filename": file.filename
    }
    
    # Generate an initial cache (synchronously) so the UI can display the original JSON immediately
    try:
        generate_initial_cache(task_id, saved_file_path, file.filename)
    except Exception:
        # fall back silently; background processing will still run
        logger.exception("Error while generating initial cache")

    # Delegate full processing to background task
    background_tasks.add_task(
        process_document_task,
        task_id=task_id,
        file_path=saved_file_path,
        original_filename=file.filename
    )
    
    return {"task_id": task_id, "status": "pending"}

@app.get("/api/status/{task_id}")
async def get_task_status(task_id: str):
    """Returns task metadata and processing progress."""
    if task_id not in TASKS_DB:
        raise HTTPException(status_code=404, detail="Task not found")
    return TASKS_DB[task_id]

@app.get("/api/page-image/{task_id}/{page_num}")
async def get_page_image(task_id: str, page_num: int):
    """Serves the original rendered image for a given page."""
    task_dir = os.path.join(WORKSPACE_DIR, task_id)
    candidates = [
        os.path.join(task_dir, f"page_{page_num}.png"),
        os.path.join(task_dir, f"_cache_page_{page_num}.png"),
        os.path.join(task_dir, f"page_{page_num}_cache.png"),
    ]
    if page_num == 0:
        for ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"):
            candidates.append(os.path.join(task_dir, f"input{ext}"))
            candidates.append(os.path.join(task_dir, f"page_0{ext}"))

    for img_path in candidates:
        if os.path.exists(img_path):
            return FileResponse(img_path, media_type="image/png")
    raise HTTPException(status_code=404, detail="Page image not found")

@app.get("/api/page-data/{task_id}/{page_num}")
async def get_page_data(task_id: str, page_num: int):
    """Serves layout JSON details for a given page."""
    json_path = os.path.join(WORKSPACE_DIR, task_id, f"data_{page_num}.json")
    if not os.path.exists(json_path):
        raise HTTPException(status_code=404, detail="Page data not found")
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data


@app.get("/api/orig-page-data/{task_id}/{page_num}")
async def get_orig_page_data(task_id: str, page_num: int):
    """Serves the cached original JSON for a given page if available, otherwise falls back to processed data."""
    cache_path = os.path.join(WORKSPACE_DIR, task_id, f"orig_data_{page_num}.json")
    json_path = os.path.join(WORKSPACE_DIR, task_id, f"data_{page_num}.json")
    page_image_path = os.path.join(WORKSPACE_DIR, task_id, f"page_{page_num}.png")

    def rerun_image_ocr_if_possible():
        if not os.path.exists(page_image_path):
            return None
        try:
            repaired = run_scanned_image_ocr(page_image_path)
            if page_has_text(repaired):
                for out_path in (json_path, cache_path):
                    try:
                        with open(out_path, "w", encoding="utf-8") as f:
                            json.dump(repaired, f, indent=2)
                    except Exception:
                        logger.warning(f"Failed to refresh OCR cache at {out_path}")
                return repaired
        except Exception as exc:
            logger.warning(f"On-demand OCR refresh failed for task {task_id} page {page_num}: {exc}")
        return None

    if os.path.exists(cache_path):
        with open(cache_path, 'r', encoding='utf-8') as f:
            cached = json.load(f)
        if page_has_text(cached) or not os.path.exists(json_path):
            if page_has_text(cached):
                return cached
            refreshed = rerun_image_ocr_if_possible()
            return refreshed or cached

        with open(json_path, 'r', encoding='utf-8') as f:
            processed = json.load(f)
        if page_has_text(processed):
            return processed
        refreshed = rerun_image_ocr_if_possible()
        return refreshed or cached
    if os.path.exists(json_path):
        with open(json_path, 'r', encoding='utf-8') as f:
            processed = json.load(f)
        if page_has_text(processed):
            return processed
        refreshed = rerun_image_ocr_if_possible()
        return refreshed or processed
    raise HTTPException(status_code=404, detail="Page data not found")

@app.post("/api/repair")
async def repair_layout_endpoint(payload: Dict[str, Any]):
    """
    Accepts page elements and runs the layout repair algorithm.
    """
    elements = payload.get("elements", [])
    width = float(payload.get("width", 595.0))
    height = float(payload.get("height", 842.0))
    
    repaired_elements = repair_layout(elements, width, height)
    return {"elements": repaired_elements}

@app.post("/api/export")
async def export_document_endpoint(payload: Dict[str, Any]):
    """
    Exports editor document state into PDF, DOCX, HTML, or JSON.
    """
    export_format = payload.get("format", "pdf").lower()
    pages_data = payload.get("pages", [])
    task_id = payload.get("task_id")
    
    if not pages_data:
        raise HTTPException(status_code=400, detail="No pages data supplied")
        
    export_id = uuid.uuid4().hex[:8]
    temp_dir = os.path.join(WORKSPACE_DIR, "exports")
    os.makedirs(temp_dir, exist_ok=True)
    
    if export_format == "pdf":
        out_filename = f"export_{export_id}.pdf"
        out_path = os.path.join(temp_dir, out_filename)

        # If a task_id is provided, merge image cache info into pages_data so exporter can embed images
        if task_id:
            cache_path = os.path.join(WORKSPACE_DIR, task_id, "image_cache.json")
            if os.path.exists(cache_path):
                try:
                    with open(cache_path, "r", encoding="utf-8") as cf:
                        cache = json.load(cf)
                    # cache keys are page indices as strings
                    for p_idx, page in enumerate(pages_data):
                        page_key = str(p_idx)
                        if page_key in cache:
                            for img_entry in cache.get(page_key, []):
                                # find matching element by id
                                el_id = img_entry.get("id")
                                for el in page.get("elements", []):
                                    if el.get("id") == el_id and el.get("type") == "image":
                                        img_name = img_entry.get("file")
                                        candidates = [
                                            os.path.join(WORKSPACE_DIR, task_id, "extracted_images", f"page_{p_idx}", img_name),
                                            os.path.join(WORKSPACE_DIR, task_id, "extracted_images", img_name),
                                            os.path.join(WORKSPACE_DIR, task_id, "images", f"page_{p_idx}", img_name),
                                            os.path.join(WORKSPACE_DIR, task_id, "images", img_name),
                                            os.path.join(WORKSPACE_DIR, task_id, img_name),
                                        ]
                                        for candidate in candidates:
                                            if os.path.exists(candidate):
                                                el["image_path"] = candidate
                                                break
                                        el["image_filename"] = img_name
                                        el["image_url"] = f"/api/task-image/{task_id}/{p_idx}/{img_name}"
                except Exception:
                    logger.warning(f"Failed to merge image cache for export task {task_id}")
        export_to_pdf(pages_data, out_path)
        return FileResponse(out_path, filename="reconstructed.pdf", media_type="application/pdf")
        
    elif export_format == "docx":
        out_filename = f"export_{export_id}.docx"
        out_path = os.path.join(temp_dir, out_filename)
        export_to_docx(pages_data, out_path)
        return FileResponse(out_path, filename="reconstructed.docx", media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        
    elif export_format == "html":
        out_filename = f"export_{export_id}.html"
        out_path = os.path.join(temp_dir, out_filename)
        export_to_html(pages_data, out_path)
        return FileResponse(out_path, filename="reconstructed.html", media_type="text/html")
        
    elif export_format == "json":
        # Stream JSON payload directly
        buffer = io.BytesIO(json.dumps(pages_data, indent=2).encode("utf-8"))
        return StreamingResponse(buffer, media_type="application/json", headers={"Content-Disposition": "attachment; filename=reconstructed.json"})
        
    else:
        raise HTTPException(status_code=400, detail="Invalid export format")

@app.get("/api/hardware")
async def get_hardware_status():
    """Endpoint to check local CUDA availability and device stats."""
    return detect_hardware()

@app.get("/api/placeholder-img/{idx}")
async def get_placeholder_image(idx: int):
    """
    Generates a mock image/signature bytes-stream locally.
    Used to show signature block images without throwing errors.
    """
    img = Image.new("RGBA", (200, 100), color=(241, 245, 249, 255))
    draw = ImageDraw.Draw(img)
    # Draw simple signatures lines representation
    draw.line([(20, 80), (60, 20), (100, 75), (140, 30), (180, 70)], fill=(71, 85, 105, 255), width=2)
    draw.text((10, 10), "Captured Image/Signature", fill=(100, 116, 139, 255))
    
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)
    return StreamingResponse(buffer, media_type="image/png")


@app.get("/api/task-image/{task_id}/{page_idx}/{img_name}")
async def get_task_image(task_id: str, page_idx: str, img_name: str):
    """
    Serves cropped image files saved during OCR layout extraction for a specific task/page.
    """
    # Support both storage layouts: images/{page}/{img} and images/{img}
    candidates = [
        os.path.join(WORKSPACE_DIR, task_id, "images", f"page_{page_idx}", img_name),
        os.path.join(WORKSPACE_DIR, task_id, "images", img_name),
    ]
    # also check new extracted_images layout
    candidates.insert(0, os.path.join(WORKSPACE_DIR, task_id, "extracted_images", f"page_{page_idx}", img_name))
    candidates.insert(1, os.path.join(WORKSPACE_DIR, task_id, "extracted_images", img_name))
    for img_path in candidates:
        if os.path.exists(img_path):
            return FileResponse(img_path, media_type="image/png")

    # Finally, try task root (legacy) or absolute paths if any
    fallback = os.path.join(WORKSPACE_DIR, task_id, img_name)
    if os.path.exists(fallback):
        return FileResponse(fallback, media_type="image/png")

    raise HTTPException(status_code=404, detail="Image not found")


@app.get("/api/image-cache/{task_id}")
async def get_image_cache(task_id: str):
    """Return the image_cache.json for a task if present."""
    cache_path = os.path.join(WORKSPACE_DIR, task_id, "image_cache.json")
    if not os.path.exists(cache_path):
        raise HTTPException(status_code=404, detail="Image cache not found")
    with open(cache_path, "r", encoding="utf-8") as f:
        return json.load(f)


@app.get("/api/layout/{task_id}")
async def get_layout_metadata(task_id: str):
    """Return consolidated layout.json metadata for a task if present."""
    metadata_path = os.path.join(WORKSPACE_DIR, task_id, "metadata", "layout.json")
    if not os.path.exists(metadata_path):
        raise HTTPException(status_code=404, detail="Layout metadata not found")
    with open(metadata_path, "r", encoding="utf-8") as f:
        return json.load(f)
