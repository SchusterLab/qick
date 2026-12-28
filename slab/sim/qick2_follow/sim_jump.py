"""Jump detector: qubit with T1, record I = +-1 + noise at a given SNR rate, one-pole filter, two thresholds with
hysteresis, holdoff. Kept in e (every fall answered by a pi pulse): fraction of time in e, false pulses, against delay and filter."""
import numpy as np
rng=np.random.default_rng(1)
DT=1/268.8                                    # us, one R clock
def run(d2_per_us, T1=221., heat=0., k=6, hyst=.3, delay=.35, hold=1.0, T=20000., n=400):
    # n parallel qubits; step = one update every D clocks
    D=16; dt=D*DT; steps=int(T/dt/ n)+1
    s=np.ones(n); y=np.ones(n); st=np.ones(n); hb=np.zeros(n); nd=int(round(delay/dt)); q=[np.zeros(n,bool)]*nd
    sig=2/np.sqrt(d2_per_us*dt)              # separation 2 (+-1) in units: d'^2 per us = (2/sigma)^2/dt
    a=1-(1-2.**-k)**D; tot=e=fp=tp=0
    for i in range(steps):
        fall=(s>0)&(rng.random(n)<dt/T1); s=np.where(fall,-1,s)
        x=s+sig*rng.normal(size=n); y+=a*(x-y); hb=np.maximum(hb-dt,0)
        fire=(y<-hyst)&(hb<=0); y=np.where(fire,1.,y); hb=np.where(fire,hold,hb)
        q.append(fire); f=q.pop(0); fp+=(f&(s>0)).sum(); tp+=(f&(s<0)).sum(); s=np.where(f,-s,s)
        if i*dt>5: e+=(s>0).sum(); tot+=n
    return e/tot, fp/(tot*dt), tp/(tot*dt)
for snr in (3.,10.,30.):
    best=None
    for k in (5,6,7,8,9,10):
        for h in (0,.3,.6):
            r=run(snr,k=k,hyst=h,hold=max(1.,2.5*2**k*DT))
            if best is None or r[0]>best[0][0]: best=(r,k,h)
    (e,fp,tp),k,h=best; print("d'^2/us %4.0f: best filter k=%d (tau %.2f us), threshold %.1f: in e %.4f, false pulses %.4f/us, right ones %.4f/us (T1 alone: falls 0.0045/us)"%(snr,k,2**k*DT,-h,e,fp,tp))
