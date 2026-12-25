"""Correction « amont » de v4 : l'erreur de v4 (D+1 à D+3) expliquée par les variations récentes, heure par heure, du niveau
de l'Outaouais à Hull (02LA015) et du débit du Richelieu (02OJ007). v4 ne voit ces stations qu'à travers le v3 de la veille.
Données horaires : 18 mois seulement (analyse/data/eccc_horaire.csv, telecharger.eccc_horaire), d'où une correction ajustée
à part, sur les résidus, et jugée par blocs de 15 jours laissés de côté.
Modes : eval · export (coefs_amont.json) · parite."""
import csv, json, sys
import numpy as np
import fit_v4 as Fv
from donnees import *
T = Fv.T; d = Fv.d
LAG = 1; NT = ND * 24
ST = {"hull": ("02LA015", "46", 1.0), "ri": ("02OJ007", "47", 1000.0)}
NAMES = ["hull_3m24", "hull_24m48", "ri_3m24", "ri_24m48"]
U = {n: np.full(NT, np.nan) for n in ST}
for r in csv.DictReader(open(os.path.join(D, "eccc_horaire.csv"))):
    if int(r["n"]) < 6: continue
    t = dt.datetime.strptime(r["time_utc"], "%Y-%m-%dT%H") - dt.timedelta(hours=5); i = (t.date() - D0).days * 24 + t.hour
    for n, (st, p, sc) in ST.items():
        if r["station"] == st and r["param"] == p and 0 <= i < NT: U[n][i] = float(r["value"]) / sc
def uroll(x, h, a, b):
    out = np.full(ND, np.nan)
    for i in range(3, ND):
        t = i * 24 + h; w = x[t - a:t - b]; n = np.sum(~np.isnan(w))
        if n >= max(1, int(0.66 * (a - b))): out[i] = np.nanmean(w)
    return out
import functools
@functools.lru_cache(None)
def XU(h):
    c = []
    for n in ("hull", "ri"):
        c.append(uroll(U[n], h, LAG + 3, LAG) - uroll(U[n], h, LAG + 27, LAG + 3)); c.append(uroll(U[n], h, LAG + 24, LAG) - uroll(U[n], h, LAG + 48, LAG + 24))
    return np.column_stack(c)
V = json.load(open(os.path.join(ROOT, "coefs_v4.json"), encoding="utf-8"))
CP = json.load(open(os.path.join(ROOT, "coefs_pluie.json"), encoding="utf-8")) if os.path.exists(os.path.join(ROOT, "coefs_pluie.json")) else None
@functools.lru_cache(None)
def resid(h, tgt):
    """erreur (mesuré − prévu) du modèle en ligne émis à h pour D+tgt (variante « frais » le soir)."""
    c = V["h"][str(h)].get(str(tgt)); y = sh(d["fr"], -tgt)
    if c is None: return np.full(ND, np.nan)
    e = y - (Fv.pred_frais(h, tgt, np.array(c["coef_frais"])) if "coef_frais" in c else Fv.pred(h, tgt, np.array(c["coef"])))
    if CP:      # la correction pluie passe avant : la correction amont s'ajuste sur ce qui reste (le Richelieu réagit aussi à la pluie)
        import fit_pluie as FP
        cp = FP.corr(h, tgt, CP); e = e - np.where(np.isnan(cp), 0.0, cp)
    return e
BLK = np.arange(ND) // 15
def data(h, tgt, pool=1):
    E = []; X = []; B = []; Hh = []
    for hh in range(max(1, h - pool), min(24, h + pool) + 1):
        e = resid(hh, tgt); x = XU(hh); ok = ~np.isnan(e) & ~np.isnan(x).any(axis=1); E.append(e[ok]); X.append(x[ok]); B.append(BLK[ok]); Hh.append(np.full(ok.sum(), hh))
    return np.concatenate(E), np.vstack(X), np.concatenate(B), np.concatenate(Hh)
def cv(h, tgt):
    """RMSE (cm) à l'heure h, avant et après correction, blocs de 15 jours laissés de côté ; nombre de jours."""
    e, X, b, hh = data(h, tgt); out = np.full(len(e), np.nan)
    for k in np.unique(b):
        tr = b != k; co = np.linalg.lstsq(np.column_stack([np.ones(tr.sum()), X[tr]]), e[tr], rcond=None)[0]; out[~tr] = e[~tr] - co[0] - X[~tr] @ co[1:]
    m = hh == h; return 100 * rmse(e[m]), 100 * rmse(out[m]), int(m.sum())
def fit(h, tgt):
    e, X, b, hh = data(h, tgt); return np.linalg.lstsq(np.column_stack([np.ones(len(e)), X]), e, rcond=None)[0]
if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "eval"
    if mode == "eval":
        for tgt in (1, 2, 3):
            print(f"D+{tgt} : " + "  ".join("h=%d %.2f→%.2f" % ((h,) + cv(h, tgt)[:2]) for h in (2, 5, 8, 11, 14, 17, 20, 23)), flush=True)
    if mode == "export":
        out = {"note": "Correction amont de v4 (à ajouter au niveau prévu) : variations horaires récentes de l'Outaouais à Hull (niveau, m) et du Richelieu (débit, /1000 m³/s). "
                       "x_3m24 = moyenne des 3 dernières heures connues − moyenne des 24 h précédentes ; x_24m48 = moyenne des 24 dernières heures − moyenne des 24 h d'avant. "
                       "Les fenêtres finissent `lag` heure(s) avant la première heure non mesurée. Ajusté sur les résidus de v4 (18 mois) ; rmse = cm, blocs de 15 jours laissés de côté. "
                       "Une entrée n'existe que si la correction réduit l'erreur hors échantillon.", "lag": LAG, "features": NAMES, "h": {}}
        for h in range(1, 25):
            out["h"][str(h)] = {}
            for tgt in (1, 2, 3):
                if str(tgt) not in V["h"][str(h)]: continue
                a, b, n = cv(h, tgt)
                if b < a: out["h"][str(h)][str(tgt)] = {"coef": [round(float(x), 6) for x in fit(h, tgt)], "rmse_avant": round(a, 2), "rmse_apres": round(b, 2), "n": n}
            print(h, {t: (v["rmse_avant"], v["rmse_apres"]) for t, v in out["h"][str(h)].items()}, flush=True)
        json.dump(out, open(os.path.join(ROOT, "coefs_amont.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    if mode == "parite":
        sys.path.insert(0, ROOT); import prevision_frontenac as pf, random
        A = json.load(open(os.path.join(ROOT, "coefs_amont.json"), encoding="utf-8")); random.seed(4); worst = 0; n = 0
        for _ in range(400):
            i = random.randrange(ND - 400, ND - 3); h = random.randrange(1, 25)
            up = {k: {dt.datetime.combine(DATES[i - 3], dt.time()) + dt.timedelta(hours=j): float(v) * ST[k][2] for j, v in enumerate(U[k][(i - 3) * 24:i * 24 + h]) if not np.isnan(v)} for k in U}
            got = pf.correction_amont(up, DATES[i], h)
            for tg, c in A["h"][str(h)].items():
                x = XU(h)[i]
                if np.isnan(x).any(): assert int(tg) not in got; continue
                ref = c["coef"][0] + float(x @ np.array(c["coef"][1:])); worst = max(worst, abs(ref - got[int(tg)])); n += 1
        print(f"parité amont : {n} corrections comparées, écart maximal {1000 * worst:.4f} mm")
