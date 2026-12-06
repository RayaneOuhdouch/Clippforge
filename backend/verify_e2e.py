import urllib.request
import urllib.error
import json
import zipfile
import io
from app.ffmpeg_tools import probe

base = 'http://127.0.0.1:8000'

# 1. Attach source path
req_data = json.dumps({'path': 'c:/Users/rayan/Desktop/trim/backend/uploads/sample_3min.mp4'}).encode()
req = urllib.request.Request(f'{base}/api/source/path', data=req_data, headers={'Content-Type': 'application/json'})
res = urllib.request.urlopen(req)
meta = json.loads(res.read().decode())
print('[1] Attached metadata:', meta)
file_id = meta['file_id']
assert meta['duration'] == 180.0
assert meta['width'] == 1920 and meta['height'] == 1080
assert meta['fps'] == 30.0
assert meta['video_codec'] == 'h264'

# 2. Test Range request on source stream
req = urllib.request.Request(f'{base}/api/source/{file_id}', headers={'Range': 'bytes=0-1023'})
res = urllib.request.urlopen(req)
assert res.status == 206, f'Expected 206, got {res.status}'
assert 'bytes 0-1023/' in res.headers.get('Content-Range', '')
print('[2] Range stream: 206 Partial Content verified! Content-Range:', res.headers.get('Content-Range'))

# 3. Export fast (original aspect ratio)
req_data = json.dumps({'file_id': file_id, 'start': 10.0, 'end': 25.0, 'vertical': False, 'exact_frames': False}).encode()
req = urllib.request.Request(f'{base}/api/export', data=req_data, headers={'Content-Type': 'application/json'})
res = urllib.request.urlopen(req)
clip1 = json.loads(res.read().decode())
print('[3] Fast export result:', clip1)
assert clip1['mode'] == 'copy'
# Verify probe on clip1
p1 = probe(f"exports/{clip1['clip_id']}.mp4")
print('    Clip 1 probe:', p1)
assert p1['width'] == 1920 and p1['height'] == 1080
assert 14.0 <= p1['duration_seconds'] <= 17.0

# 4. Export vertical precise (9:16 crop, no upscale)
req_data = json.dumps({'file_id': file_id, 'start': 30.0, 'end': 45.0, 'vertical': True, 'exact_frames': True}).encode()
req = urllib.request.Request(f'{base}/api/export', data=req_data, headers={'Content-Type': 'application/json'})
res = urllib.request.urlopen(req)
clip2 = json.loads(res.read().decode())
print('[4] Vertical precise export result:', clip2)
assert clip2['mode'] == 'reencode'
# Verify probe on clip2
p2 = probe(f"exports/{clip2['clip_id']}.mp4")
print('    Clip 2 probe:', p2)
assert p2['height'] == 1080
# 9/16 aspect ratio:
aspect = p2['width'] / p2['height']
print('    Clip 2 aspect ratio:', aspect, 'target 9/16:', 9/16)
assert abs(aspect - (9 / 16)) < 0.05
assert p2['width'] <= 1080  # Never upscaled
assert 14.5 <= p2['duration_seconds'] <= 15.5

# 5. Download clips verification
req = urllib.request.Request(f"{base}{clip1['download_url']}")
res = urllib.request.urlopen(req)
assert res.status == 200
assert 'clip_' in res.headers.get('Content-Disposition', '')
bytes1 = res.read()
assert len(bytes1) > 100000
print('[5] Download clip 1 verified, size:', len(bytes1))

# 6. ZIP export verification
zip_data = json.dumps({'clip_ids': [clip1['clip_id'], clip2['clip_id']]}).encode()
req = urllib.request.Request(f'{base}/api/export/zip', data=zip_data, headers={'Content-Type': 'application/json'})
res = urllib.request.urlopen(req)
assert res.status == 200
assert 'clips.zip' in res.headers.get('Content-Disposition', '')
zip_bytes = res.read()
zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
names = zf.namelist()
print('[6] ZIP verified! Files in zip:', names)
assert len(names) == 2

# 7. Corrupt/invalid path test
try:
    bad_data = json.dumps({'path': 'c:/nonexistent_file_xyz.mp4'}).encode()
    bad_req = urllib.request.Request(f'{base}/api/source/path', data=bad_data, headers={'Content-Type': 'application/json'})
    urllib.request.urlopen(bad_req)
    assert False, 'Should have failed'
except urllib.error.HTTPError as err:
    print('[7] Corrupt/missing file correctly caught with HTTP', err.code)
    assert err.code == 400

print('\nALL END-TO-END VERIFICATION CHECKS PASSED!')
