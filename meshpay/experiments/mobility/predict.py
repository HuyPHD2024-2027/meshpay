"""Generate frozen Monte Carlo draws. Only warm-up positions enter from the test fold."""
import json
import random
import subprocess
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path

import numpy as np

from .layer_data import NAMES, OUT, SEEDS, positions

COUNTS = (0,1,2,4,8)


def targets(seed, k, placement=0):
    return random.Random(seed+1000*placement).sample(range(16),16)[:k]


def fit(seed):
    train = [np.load(OUT/f"train{i}.npz") for i in SEEDS if i != seed]
    def pool(key):
        return np.concatenate([d[key] for d in train])
    hit, link_hit, exposure = [sum(d[k] for d in train) for k in ("hits","link_hits","exposure")]
    link_rate = np.divide(link_hit, exposure, out=np.zeros_like(exposure, dtype=float), where=exposure>0)
    service = pool("service")
    beta, setup = np.polyfit(*service.T, 1)
    sizes = [np.median(pool(k)) for k in ("transfer_order","signed_transfer_order","confirmation_order")]
    _, x, v = positions(seed, 6)
    return (beta, setup, link_rate, [sizes[0]]+[sizes[1]]*8+[sizes[2]],
            np.column_stack((x[0], v)), pool("error"), pool("connect"), pool("proc"),
            service[:,1]-setup-beta*service[:,0])


def recorded_positions(seed):
    ctrl = OUT/"campaign"/f"p0_k0_seed{seed}"/"phase1_positions.jsonl"
    if ctrl.exists():
        with ctrl.open() as f:
            samples = list(map(json.loads, islice(f, 186)))
        arr = np.array([[s["positions"][k][:2] for k in NAMES] for s in samples])[5:]
        if len(arr) < 181:
            arr = np.vstack([arr, np.repeat(arr[-1:], 181 - len(arr), axis=0)])
        return arr[:181]
    _, x, _ = positions(seed)
    return x


def main():
    exe = OUT/"forward"
    subprocess.run(["g++","-O3","-std=c++17",str(Path(__file__).with_name("forward.cpp")),"-o",exe],check=True)
    params = {s:fit(s) for s in SEEDS}
    traj = {s:recorded_positions(s) for s in SEEDS}
    def simulate(seed, mode=0, k=0):
        beta, setup, link_rate, sizes, initial, *samples = params[seed]
        mask = sum(1<<i for i in targets(seed,k))
        geom = traj[seed] if mode else initial
        data = np.concatenate([np.ravel(a) for a in ([seed,start,end,mask,mode,*map(len,samples),setup,beta],
                               link_rate,sizes,np.ones(8),geom,*samples)])
        raw = subprocess.check_output([exe],input=" ".join(map(str,data[:9].astype(int)))+" "+" ".join(map(str,data[9:])),text=True)
        return np.fromstring(raw,sep=" ").reshape(end-start,240)
    def run_sweep(mode, k, out_name):
        nonlocal start, end
        draws, history = [], []
        start = 0
        with ThreadPoolExecutor(5) as pool:
            for end in (200,400,800,1600):
                draws.append(np.stack(list(pool.map(lambda s: simulate(s, mode, k), SEEDS))))
                values = np.concatenate(draws,axis=1)
                rate = float((values>=0).sum()/(5*end*180))
                print(f"mode={mode}",k,end,rate,flush=True)
                history.append((end,rate))
                if start and abs(rate-history[-2][1]) <= .01*history[-2][1]:
                    break
                start = end
        np.savez_compressed(OUT/out_name, latency=values, history=history,
                            targets=[targets(s,k) for s in SEEDS])

    start, end = 0, 200
    run_sweep(1, 0, "frozen0_recorded.npz")
    for k in COUNTS:
        run_sweep(0, k, f"frozen{k}.npz")


if __name__ == "__main__":
    main()
