import sys, numpy as np, soundfile as sf, onnxruntime as rt, itertools, os, random
from kokoro_onnx import Kokoro
from scipy.signal import resample_poly
K='/home/aashir/.local/share/io/kokoro/'
so=rt.SessionOptions(); so.intra_op_num_threads=3
k=Kokoro.from_session(rt.InferenceSession(K+'model_fp16.onnx',sess_options=so,providers=['CPUExecutionProvider']),K+'voices.npz')
voices=list(np.load(K+'voices.npz').keys())
out=sys.argv[1]
def synth(text,v,sp):
    lang='en-gb' if v.startswith('b') else 'en-us'
    x,r=k.create(text,voice=v,speed=sp,lang=lang)
    x=resample_poly(x,16000,r)
    return (np.clip(x,-1,1)*32767).astype('int16')
which=sys.argv[2]
if which=='pos':
    phr=["Hey, I. O.","Hey, eye oh.","Hey, I-O.","Hey I O!","hey, I O","Hey, I.O."]   # the letters I and O, said as letters
    for v in voices:
        for sp in (0.85,0.95,1.05,1.2):
            for i,p in enumerate(phr):
                f=f'{out}/pos/{v}_{sp}_{i}.wav'
                if os.path.exists(f): continue
                sf.write(f,synth(p,v,sp),16000,subtype='PCM_16')
else:
    near=["Hey Joe.","Hey you.","Hey Leo.","Hey, hello.","Hi, Ohio.","I owe you.","Ohio.","Hey, I know.","Hey, I'll do it.","Hey, I'm online.","Hey Siri.","Okay Google.","Hey, ideas.","Hey, Zoe.","Hey, yo!","Hey, Rio.","I. O. U.","Hey, I. O. U.","Hey, oh no.","Hey, I owe.","Hey, Moe.","Hey, bro.","Hey, what's up?","Hey, I.","Hey, I. O. is great.","Hey Mom.","Hey, Aiden.","Hello.","Hey, hold on.","Hey, hi oh.","Hi, I. O.","Hey, I'm open.","Hey, I own it.","Hey, eye drops.","Hey, oh.","Hey, Io.","Hey, Ioana.","Hey, I oh my."]
    random.seed(0)
    for v in voices[::2]:
        for i,p in enumerate(near):
            f=f'{out}/neg/{v}_{i}.wav'
            if os.path.exists(f): continue
            sf.write(f,synth(p,v,random.choice((0.9,1.0,1.1))),16000,subtype='PCM_16')
