import os
import sys
import json
import glob
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from ocr_service import extract_from_digital_pdf

TASK_ID = sys.argv[1] if len(sys.argv) > 1 else '43841309-47d3-48c6-90b6-c58650d14767'
WORKSPACE = os.path.join(os.path.dirname(__file__), '..', 'workspace', TASK_ID)
PDF_PATH = os.path.join(WORKSPACE, 'input.pdf')

if not os.path.exists(PDF_PATH):
    print('PDF not found at', PDF_PATH)
    sys.exit(1)

# Determine page count via PyMuPDF
import fitz
doc = fitz.open(PDF_PATH)
page_count = len(doc)
for p in range(page_count):
    print('Regenerating cache for page', p)
    # render page image to allow image cropping during extraction
    page = doc[p]
    pix = page.get_pixmap(dpi=150)
    img_data = pix.tobytes('png')
    png_path = os.path.join(WORKSPACE, f'_cache_page_{p}.png')
    with open(png_path, 'wb') as pf:
        pf.write(img_data)

    images_dir = os.path.join(WORKSPACE, 'images')
    page_data = extract_from_digital_pdf(PDF_PATH, p, png_path, images_dir, TASK_ID)
    outpath = os.path.join(WORKSPACE, f'orig_data_{p}.json')
    with open(outpath, 'w', encoding='utf-8') as f:
        json.dump(page_data, f, indent=2)
    print('Wrote', outpath)

print('Done')
