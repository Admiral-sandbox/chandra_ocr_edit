import requests
import os
import sys
import json
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from export_engine import export_to_html, export_to_pdf

BASE = 'http://127.0.0.1:8000'
TASK_ID = sys.argv[1] if len(sys.argv) > 1 else '43841309-47d3-48c6-90b6-c58650d14767'

pages = []
for i in range(0, 100):
    url = f"{BASE}/api/orig-page-data/{TASK_ID}/{i}"
    r = requests.get(url)
    if r.status_code != 200:
        break
    pages.append(r.json())

if not pages:
    print('No pages fetched, aborting')
    sys.exit(1)

outdir = os.path.join(os.path.dirname(__file__), '..', 'exports')
os.makedirs(outdir, exist_ok=True)
html_out = os.path.join(outdir, f'export_{TASK_ID}_cache.html')
pdf_out = os.path.join(outdir, f'export_{TASK_ID}_cache.pdf')

export_to_html(pages, html_out)
print('Wrote', html_out)
try:
    export_to_pdf(pages, pdf_out)
    print('Wrote', pdf_out)
except Exception as e:
    print('PDF export failed:', e)

print('Done')
