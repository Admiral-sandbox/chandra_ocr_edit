import sys, time, requests, os
if len(sys.argv) < 2:
    print('Usage: upload_and_poll.py <path-to-pdf>')
    sys.exit(1)

file_path = sys.argv[1]
base = 'http://127.0.0.1:8000'
print('Uploading', file_path)
with open(file_path, 'rb') as f:
    files = {'file': (os.path.basename(file_path), f, 'application/pdf')}
    r = requests.post(f'{base}/api/upload', files=files)
    print('Upload response:', r.status_code, r.text)
    if r.status_code != 200:
        sys.exit(2)
    tid = r.json().get('task_id')

print('Task id:', tid)
for i in range(600):
    try:
        s = requests.get(f'{base}/api/status/{tid}').json()
    except Exception as e:
        print('Status fetch error', e)
        time.sleep(1)
        continue
    print(f"{i}: status={s.get('status')} progress={s.get('progress')} pages={s.get('pages')}")
    if s.get('status') in ('completed','failed'):
        break
    time.sleep(1)

if s.get('status') != 'completed':
    print('Task did not complete successfully')
    sys.exit(3)

out_dir = os.path.join(os.path.dirname(__file__), '..', 'frontend')
os.makedirs(out_dir, exist_ok=True)

# fetch orig page data(s)
pages = s.get('pages', 1)
for p in range(pages):
    pp = requests.get(f'{base}/api/orig-page-data/{tid}/{p}')
    if pp.status_code == 200:
        open(os.path.join(out_dir, f'orig_page_{p}.json'),'w',encoding='utf-8').write(pp.text)
        print('Saved orig_page_%d.json' % p)
    else:
        print('No orig page data for', p)

# fetch image cache
ic = requests.get(f'{base}/api/image-cache/{tid}')
if ic.status_code == 200:
    open(os.path.join(out_dir, 'image_cache.json'),'w',encoding='utf-8').write(ic.text)
    print('Saved image_cache.json')
else:
    print('No image cache')

# list and download images
img_dir = os.path.join(os.path.dirname(__file__), 'workspace', tid, 'images')
if os.path.exists(img_dir):
    files = [os.path.join(img_dir,f) for f in os.listdir(img_dir)][:50]
    open(os.path.join(out_dir, 'image_list.txt'),'w',encoding='utf-8').write('\n'.join(files))
    print('Wrote image_list.txt with', len(files))
    if files:
        # try to download each via API
        for f in files[:5]:
            fname = os.path.basename(f)
            # try page index 0..9
            success = False
            for pidx in range(0,10):
                rimg = requests.get(f'{base}/api/task-image/{tid}/{pidx}/{fname}')
                if rimg.status_code == 200:
                    outp = os.path.join(out_dir, f'downloaded_task_image_p{pidx}_{fname}')
                    open(outp,'wb').write(rimg.content)
                    print('Downloaded', outp)
                    success = True
                    break
            if not success:
                print('Failed to download', fname, 'via API')
else:
    print('No images directory present for task')

print('Done')
