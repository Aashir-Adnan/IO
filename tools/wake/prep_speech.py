# decode librispeech parquet -> int16 16k numpy arrays saved as npy (concatenated per split)
import sys, io, numpy as np, pyarrow.parquet as pq, soundfile as sf
src,dst,maxsec=sys.argv[1],sys.argv[2],float(sys.argv[3])
pf=pq.ParquetFile(src); out=[]; tot=0
for b in pf.iter_batches(batch_size=64,columns=['audio']):
    for a in b.column('audio').to_pylist():
        x,sr=sf.read(io.BytesIO(a['bytes']),dtype='int16'); assert sr==16000
        out.append(x); tot+=len(x)/16000
        if tot>=maxsec: break
    if tot>=maxsec: break
np.save(dst,np.concatenate(out)); print(dst,tot/3600,'h')
