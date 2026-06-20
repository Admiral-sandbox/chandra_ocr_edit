import fitz
import json
import os
import sys

TASK_ID = sys.argv[1] if len(sys.argv) > 1 else '43841309-47d3-48c6-90b6-c58650d14767'
WORKSPACE = os.path.join(os.path.dirname(__file__), '..', 'workspace', TASK_ID)
PDF_PATH = os.path.join(WORKSPACE, 'input.pdf')
if not os.path.exists(PDF_PATH):
    print('PDF not found at', PDF_PATH)
    sys.exit(2)

try:
    doc = fitz.open(PDF_PATH)
except Exception as e:
    print('Failed to open PDF:', e)
    sys.exit(3)

for p in range(len(doc)):
    print('\n=== PAGE', p, '===')
    page = doc[p]
    pdf_text = page.get_text('text')
    pdf_text = '\n'.join([l.strip() for l in pdf_text.splitlines() if l.strip()])
    print('\n-- Extracted PDF text (first 800 chars) --\n')
    print(pdf_text[:800])

    cache_path = os.path.join(WORKSPACE, f'orig_data_{p}.json')
    if not os.path.exists(cache_path):
        print('No cached JSON for page', p)
        continue
    with open(cache_path, 'r', encoding='utf-8') as f:
        page_json = json.load(f)

    # concatenate paragraph contents from cached JSON
    elems = page_json.get('elements', [])
    texts = []
    for el in elems:
        if el.get('type') == 'paragraph':
            texts.append(el.get('content',''))
    joined = '\n'.join([t.strip() for t in texts if t and t.strip()])
    print('\n-- Cached JSON concatenated paragraph text (first 800 chars) --\n')
    print(joined[:800])

    # Simple diff report
    if joined.strip() == pdf_text.strip():
        print('\n[OK] Text matches exactly for page', p)
    else:
        print('\n[DIFF] Text differs for page', p)
        # Show small side-by-side snippet
        import difflib
        a = pdf_text.splitlines()
        b = joined.splitlines()
        d = difflib.unified_diff(a[:200], b[:200], lineterm='')
        print('\n'.join(list(d)[:200]))

print('\nDone')
