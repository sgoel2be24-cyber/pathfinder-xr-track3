"""Tilt / heading error of an estimate vs GT over time (diagnostic)."""
import sys, warnings
import numpy as np
warnings.filterwarnings("ignore")
sys.path.insert(0, "tools")
from evaluate import load_est, load_gt, qmat
est, gt = sys.argv[1], sys.argv[2]
te, pe, qe = load_est(est); tg, pg, qg = load_gt(gt)
j = np.searchsorted(tg, te).clip(0, len(tg)-1); ok = np.abs(tg[j]-te) < 3_000_000
te, qe, qg = te[ok], qe[ok], qg[j[ok]]
Re, Rg = qmat(qe), qmat(qg)
z = np.array([0, 0, 1.0])
tilt_e = Re.transpose(0, 2, 1) @ z; tilt_g = Rg.transpose(0, 2, 1) @ z   # gravity dir in body
tilt_err = np.degrees(np.arccos(np.clip((tilt_e*tilt_g).sum(1), -1, 1)))
# heading: relative yaw change since start, using body x projected (robust enough for diagnosis)
dR = np.einsum('nij,njk->nik', Rg, Re.transpose(0,2,1))  # Rg Re^T  (world_gt <- world_est)
yaw = np.degrees(np.unwrap(np.arctan2(dR[:,1,0], dR[:,0,0])))
t = (te-te[0])*1e-9
for s in np.arange(0, t[-1], max(5, t[-1]//16)):
    i = np.searchsorted(t, s)
    print(f"t={s:6.1f}s tilt_err={tilt_err[i]:6.2f} deg  yaw_offset={yaw[i]-yaw[0]:8.2f} deg")
