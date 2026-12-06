import pathlib, textwrap
p = pathlib.Path("c:/Users/rayan/Desktop/trim/frontend/src/api.ts")
t = p.read_text(encoding="utf-8")
if "startUploadAnalysis" not in t:
    t += textwrap.dedent('''
export async function startUploadAnalysis(file: File, overlapThreshold?: number, onProgress?: (pct:number)=>void): Promise<{job_id:string}>{
 return new Promise((resolve,reject)=>{
  const xhr=new XMLHttpRequest();
  const qs=overlapThreshold!=null?`?overlap_threshold=${overlapThreshold}`:"";
  xhr.open("POST","/api/analyze/upload"+qs);
  xhr.upload.onprogress=(e)=>{ if(e.lengthComputable&&onProgress) onProgress(Math.round(e.loaded/e.total*100)); };
  xhr.onload=()=>{ if(xhr.status>=200&&xhr.status<300){ try{ resolve(JSON.parse(xhr.responseText)); }catch(e){reject(e);} } else { let m=`Upload failed (${xhr.status})`; try{const b=JSON.parse(xhr.responseText); if(b?.detail) m=b.detail;}catch{}; reject(new Error(m)); } };
  xhr.onerror=()=>reject(new Error("Upload failed"));
  const f=new FormData(); f.append("file",file); xhr.send(f);
 });
}
''')
    p.write_text(t,encoding="utf-8")
    print("patched api")
else:
    print("already")
