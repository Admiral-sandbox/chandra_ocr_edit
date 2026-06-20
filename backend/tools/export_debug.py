import requests
import json
import os
import sys
# ensure backend package path is importable
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from export_engine import export_to_html, export_to_pdf

TASK_ID = 'b6134b76-1647-4057-9f71-6a6e5555cd13'
BASE = 'http://127.0.0.1:8000'

pages = []
for i in range(0, 20):
    url = f"{BASE}/api/page-data/{TASK_ID}/{i}"
    r = requests.get(url)
    if r.status_code != 200:
        break
    pages.append(r.json())

if not pages:
    print('No pages fetched, aborting')
else:
    outdir = os.path.join(os.path.dirname(__file__), '..', 'exports')
    os.makedirs(outdir, exist_ok=True)
    html_out = os.path.join(outdir, f'export_{TASK_ID}.html')
    pdf_out = os.path.join(outdir, f'export_{TASK_ID}.pdf')
    # pages is list of page dicts; export functions expect list of pages
    export_to_html(pages, html_out)
    print('Wrote', html_out)
    try:
        export_to_pdf(pages, pdf_out)
        print('Wrote', pdf_out)
    except Exception as e:
        import traceback
        print('PDF export failed:', e)
        traceback.print_exc()

print('Done')
