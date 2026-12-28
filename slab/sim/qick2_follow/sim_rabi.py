"""Stabilised Rabi oscillation. Weakly measured qubit (z) driven at Omega; the record times a reference cos(Omega0 t), low-passed,
steers the drive amplitude: Omega = Omega0 (1 + F e). Stochastic master equation in the x = 0 plane. How long does the phase hold, against loop delay?"""
import numpy as np
rng=np.random.default_rng(2)
def run(Om=2*np.pi*1., Gm=.4, eta=.4, Gphi=.02, F=0., tau=.3, delay=.3, T=40., n=300, dt=.004):
    # Gm: measurement dephasing rate (1/us); record dr = sqrt(eta*2*Gm)... unit: dy = z dt + dW/sqrt(4 k), k = eta*Gm/2
    k=eta*Gm/2; y=np.zeros(n); z=np.ones(n); f=np.zeros(n); nd=max(int(round(delay/dt)),1); q=[np.zeros(n)]*nd
    c=s=0.; m=0; N=int(T/dt)
    for i in range(N):
        t=i*dt; u=q.pop(0); O=Om*(1+u)
        dW=np.sqrt(dt)*rng.normal(size=n)
        r=z+dW/dt/np.sqrt(4*k)                                    # record
        # measurement back action, efficiency through total dephasing Gm+Gphi
        g=np.sqrt(4*k); dz=(1-z*z)*g*dW; dy=-z*y*g*dW-(Gm+Gphi)*y*dt
        y,z=y+dy,z+dz
        a=O*dt; y,z=y*np.cos(a)+z*np.sin(a), z*np.cos(a)-y*np.sin(a)
        R=np.maximum(np.hypot(y,z),1.); y/=R; z/=R
        e=r*np.sin(Om*t)*2; f+=dt/tau*(e-f)                      # phase error by mixing with the reference (quadrature)
        q.append(np.clip(F*f,-.5,.5))
        if t>T/2: c+=(z*np.cos(Om*(t+dt))).mean(); s+=(z*np.sin(Om*(t+dt))).mean(); m+=1
    return 2*np.hypot(c,s)/m
for eta in (.4,.8):
    for d in (.05,.2,.3,.5,1.):
        b=max(((run(F=F,tau=ta,delay=d,eta=eta),F,ta) for F in (0,.02,-.02,.05,-.05,.1,-.1,.2,-.2) for ta in (.3,1.)))
        print('eta %.1f delay %.2f us: contrast kept in 20-40 us %.3f at F %+.2f, tau %.1f us | no feedback %.3f'%(eta,d,b[0],b[1],b[2],run(F=0,delay=d,eta=eta)),flush=True)
