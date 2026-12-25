"""Correction « pluie » de v4 : l'erreur de v4 (D+1 à D+3) expliquée par la pluie prévue à Montréal (mm par jour) pour le jour D
et les jours suivants jusqu'au jour visé. Ajustée sur les prévisions réellement émises à l'époque (Open-Meteo, archive des
passages précédents, depuis 2024 : analyse/data/pluie_prevue.json, telecharger.pluie_prevue) et non sur la pluie mesurée.
Jugée par blocs de 30 jours laissés de côté. Environ 5 cm de plus par 10 mm de pluie.
Modes : eval · export (coefs_pluie.json) · parite."""
import json, sys, functools
import numpy as np
import fit_v4 as Fv
from donnees import *
d = Fv.d
J = json.load(open(os.path.join(D, "pluie_prevue.json")))["hourly"]
def somme(col):
    acc = {}
    for t, v in zip(J["time"], J[col]):
        if v is not None: acc.setdefault(t[:10], []).append(v)
    a = np.full(ND, np.nan)
    for day, v in acc.items():
        i = (dt.date.fromisoformat(day) - D0).days
        if 0 <= i < ND and len(v) >= 20: a[i] = sum(v)
    return a
# Précipitations séparées en pluie (liquide) et neige (équivalent en eau = cm de neige × 10/7) : la neige ne fait pas monter le fleuve
# comme la pluie, et une tempête de 60 mm de neige ne doit pas être prise pour 60 mm de pluie. Indexés par D : jour D, D+1, D+2, D+3.
SUF = ["", "_previous_day1", "_previous_day2", "_previous_day3"]
PS = [sh(somme("snowfall" + x) * 10 / 7, -j) for j, x in enumerate(SUF)]
PLAFOND = 40.0      # mm par jour : au-delà (une douzaine de jours en trois ans), on n'extrapole pas
PL = [np.minimum(np.maximum(sh(somme("precipitation" + x), -j) - PS[j], 0), PLAFOND) for j, x in enumerate(SUF)]
V = json.load(open(os.path.join(ROOT, "coefs_v4.json"), encoding="utf-8"))
@functools.lru_cache(None)
def resid_v4(h, tgt):
    c = V["h"][str(h)].get(str(tgt)); y = sh(d["fr"], -tgt)
    if c is None: return np.full(ND, np.nan)
    if "coef_frais" in c: return y - Fv.pred_frais(h, tgt, np.array(c["coef_frais"]))
    return y - Fv.pred(h, tgt, np.array(c["coef"]))
def XP(tgt): n = min(tgt, 3) + 1; return np.column_stack(PL[:n])      # pluie seulement : la neige prévue n'apporte rien de stable (19 jours de neige en trois ans)      # au-delà de D+3 : pluie prévue de D à D+3 seulement
BLK = np.arange(ND) // 30
def data(h, tgt, pool=1):
    E = []; X = []; B = []; Hh = []
    for hh in range(max(1, h - pool), min(24, h + pool) + 1):
        e = resid_v4(hh, tgt); x = XP(tgt); ok = ~np.isnan(e) & ~np.isnan(x).any(axis=1); E.append(e[ok]); X.append(x[ok]); B.append(BLK[ok]); Hh.append(np.full(ok.sum(), hh))
    return np.concatenate(E), np.vstack(X), np.concatenate(B), np.concatenate(Hh)
def cv(h, tgt):
    e, X, b, hh = data(h, tgt); out = np.full(len(e), np.nan)
    for k in np.unique(b):
        tr = b != k; co = np.linalg.lstsq(np.column_stack([np.ones(tr.sum()), X[tr]]), e[tr], rcond=None)[0]; out[~tr] = e[~tr] - co[0] - X[~tr] @ co[1:]
    m = hh == h; p5 = lambda v: 100 * np.mean(np.abs(v[m]) <= 0.05)
    return 100 * rmse(e[m]), 100 * rmse(out[m]), int(m.sum()), p5(e), p5(out)
def fit(h, tgt):
    e, X, b, hh = data(h, tgt); return np.linalg.lstsq(np.column_stack([np.ones(len(e)), X]), e, rcond=None)[0]
def corr(h, tgt, C):
    """correction exportée, indexée par D (NaN si la pluie prévue manque ou s'il n'y a pas d'entrée)."""
    c = C["h"].get(str(h), {}).get(str(tgt))
    if c is None: return np.full(ND, np.nan)
    return c["coef"][0] + XP(tgt) @ np.array(c["coef"][1:])
if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "eval"
    if mode == "eval":
        for tgt in (1, 2, 3, 4, 5, 6):
            print(f"D+{tgt} : " + "  ".join("h=%d %.2f→%.2f (±5 cm : %.0f→%.0f %%)" % ((h,) + tuple(cv(h, tgt)[i] for i in (0, 1, 3, 4))) for h in (3, 8, 13, 18, 23)), flush=True)
    if mode == "export":
        out = {"note": "Correction pluie de v4 (m, à ajouter au niveau prévu) : coef[0] + coefs × pluie prévue (mm, liquide) du jour D, D+1, ... jusqu'au jour visé (D+3 au plus), plafonnée à 40 mm par jour ; la neige prévue est exclue. "
                       "Sommes journalières (jour civil UTC−5) prévues par Open-Meteo à 45,47 N 73,74 O ; neige = snowfall_sum (cm) × 10/7, pluie = precipitation_sum − neige. Ajustée sur les résidus de v4 avec les prévisions émises à l'époque (depuis 2024) ; "
                       "rmse = cm, blocs de 30 jours laissés de côté. Une entrée n'existe que si la correction réduit l'erreur hors échantillon.", "lat": 45.47, "lon": -73.74, "plafond": PLAFOND, "h": {}}
        for h in range(1, 25):
            out["h"][str(h)] = {}
            for tgt in (1, 2, 3, 4, 5, 6):
                if str(tgt) not in V["h"][str(h)]: continue
                a, b, n, p0, p1 = cv(h, tgt)
                if b < a: out["h"][str(h)][str(tgt)] = {"coef": [round(float(x), 6) for x in fit(h, tgt)], "rmse_avant": round(a, 2), "rmse_apres": round(b, 2), "n": n}
            print(h, {t: (v["rmse_avant"], v["rmse_apres"]) for t, v in out["h"][str(h)].items()}, flush=True)
        json.dump(out, open(os.path.join(ROOT, "coefs_pluie.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    if mode == "parite":
        sys.path.insert(0, ROOT); import prevision_frontenac as pf, random
        C = json.load(open(os.path.join(ROOT, "coefs_pluie.json"), encoding="utf-8")); random.seed(5); worst = 0; n = 0
        for _ in range(400):
            i = random.randrange(ND - 900, ND - 4); h = random.randrange(1, 25)
            mm = {DATES[i + k]: [float(PL[k][i]), float(PS[k][i])] for k in range(4) if not np.isnan(PL[k][i]) and not np.isnan(PS[k][i])}
            got = pf.correction_pluie(mm, DATES[i], h)
            for tg in C["h"][str(h)]:
                ref = corr(h, int(tg), C)[i]
                if np.isnan(ref): assert int(tg) not in got; continue
                worst = max(worst, abs(ref - got[int(tg)])); n += 1
        print(f"parité pluie : {n} corrections comparées, écart maximal {1000 * worst:.4f} mm")
