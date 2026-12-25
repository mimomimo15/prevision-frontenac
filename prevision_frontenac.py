#!/usr/bin/env python3
"""
Mise à jour automatique du classeur « Prevision_niveau_Frontenac_Montreal.xlsx »
=================================================================================
1. Télécharge les moyennes journalières manquantes (API IWLS de Pêches et Océans Canada) :
   Frontenac 15540, Pointe-Claire 15330, Sainte-Anne-de-Bellevue 16005, et le débit à LaSalle
   (ECCC, temps réel) quand il est disponible.
2. Écrit les observations du jour J dans les feuilles « Prévision précise » et « Prévision ».
3. Allonge l'historique de la feuille « Données » et des graphiques (30 / 60 derniers jours).
4. Récupère la prévision officielle SPINE du SHC (7 jours) pour la section 3.
5. Recrée les graphiques et enregistre. Les formules du classeur ne sont pas touchées :
   Excel recalcule tout à l'ouverture.

Usage :
    python prevision_frontenac.py                       # met à jour le classeur du même dossier
    python prevision_frontenac.py --jour 2026-11-08     # choisir le jour J (défaut : hier)
    python prevision_frontenac.py --ms 6600 --carillon 1300   # débits annoncés (facultatif)
    python prevision_frontenac.py --sans-excel          # affiche seulement la prévision
Dépendances :  pip install requests openpyxl
"""
import argparse, datetime as dt, json, math, os, sys
from collections import defaultdict

try:
    import requests
except ImportError:
    sys.exit("Installez d'abord :  pip install requests openpyxl")

API = "https://api-iwls.dfo-mpo.gc.ca/api/v1/stations"
ST = {"fr": "5cebf1e03d0f4a073c4bbdee", "pc": "5cebf1e43d0f4a073c4bc480", "sa": "5cebf1e43d0f4a073c4bc478"}
DATUM = {"fr": 0.0, "pc": 20.35, "sa": 21.34}      # zéro des cartes -> IGLD85 (Frontenac reste en ZC)
IGLD_FR = 5.35
ECCC_RT = "https://api.weather.gc.ca/collections/hydrometric-realtime/items"
_ECCC_PANNE = False


def _eccc_get(timeout, params):
    """requests.get sur ECCC_RT. Si le serveur ne répond pas une fois (délai dépassé, connexion refusée), les appels suivants du même
    passage échouent tout de suite : sans cela, une panne d'ECCC allonge chaque mise à jour de plusieurs minutes."""
    global _ECCC_PANNE
    if _ECCC_PANNE: raise RuntimeError("ECCC ne répondait pas plus tôt dans ce passage")
    try:
        return requests.get(ECCC_RT, timeout=timeout, params=params)
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
        _ECCC_PANNE = True
        raise

XLSX_DEFAULT = "Prevision_niveau_Frontenac_Montreal.xlsx"
TZ = dt.timedelta(hours=-5)                        # heure normale de l'Est (moyennes journalières)

COEF = json.loads("""{"A": [-34.02140498166089, 1.1815640362370494, 0.43540867670912087, 0.9223549813909637, -0.1092165356844234, 0.065354810141431], "phi": 0.8431782283432117, "pc_from_q": [18.35442751323613, 0.3368457274878213, 0.3744826181272054, -0.03534126920885989], "sa_from_pr": [20.608248761605104, 1.2491763410360277, 0.6174140455714654, -0.39183778459233015], "horizon": {"1": [0.048975884777334666, 0.07722882244614851, 0.08164554084848069, 0.13660157061598413, 0.07693877356845748, 0.1001094274870779, 0.08473321853267053, 0.1331624556247117], "2": [0.06769291562832261, 0.10229389381152428, 0.10965015504049867, 0.1694679597193094, 0.13449246345535168, 0.18380012343476382, 0.1403797742704948, 0.2220346911545987], "3": [0.0794910770403157, 0.12448395255414095, 0.12312637738272503, 0.1862243913799995, 0.17861025847572876, 0.24358583104040704, 0.1829308695392494, 0.2701464151316428], "4": [0.0881828770216413, 0.14011827558604656, 0.1304721301111604, 0.19986536705873248, 0.213574365870948, 0.2961143710308839, 0.21734301185164337, 0.33404494492742687], "5": [0.09402102352941243, 0.14541924020205232, 0.1360264293103305, 0.20662118955095743, 0.24078325633951103, 0.35008836880069927, 0.24423054451318027, 0.3708479526961515], "6": [0.09697592245614263, 0.1547942515472174, 0.1397500188958708, 0.21223311176677193, 0.26136427208770385, 0.3994327354441048, 0.26664769939059857, 0.376079087618911], "7": [0.09795647931744374, 0.16087795286765127, 0.1425673522384602, 0.22485759704775168, 0.27700020504330086, 0.4292162418930707, 0.28579273249487686, 0.3942810041828834], "0": [0.048975884777334666, 0.07722882244614851, 0.08164554084848069, 0.13660157061598413, 0.048975884777334666, 0.07722882244614851, 0.08164554084848069, 0.13660157061598413]}}""")
A = COEF["A"]; PHI = COEF["phi"]; ALPHA = 0.5
PC_Q = COEF["pc_from_q"]; SA_P = COEF["sa_from_pr"]
C_LAS = [-199.4202535284995, 1.0055565291686344, 0.7176847844537333]
C_PR = [396.0550290106018, 0.38389662563345395]
P90 = COEF["horizon"]


# --------------------------------------------------------------------------- modèle
def model_amont(pc, sa, ice):
    return A[0] + A[1] * pc + A[2] * sa + ice * (A[3] + A[4] * pc + A[5] * sa)


def is_ice(d):
    return 1 if d.month in (12, 1, 2, 3) else 0


V2 = json.loads("""{"coef": {"1": [-2.5741886499510334, 0.10684850565881936, 0.01592268384398289, 0.13652690213604513, -0.02507579714516953, 0.01869542873352553, 0.9115576167379293, 0.5064756138871689, 0.334150681437647, 0.008273550137026284, 0.21978601646844426, -0.05024105417413796], "2": [-6.112283534419538, 0.24788884558254648, 0.04368479051185433, 1.0999938892143872, -0.05655364080550159, 0.006636419378556108, 0.7879086441703365, 0.5826700088878415, 0.39572428364568213, 0.017267413045118685, 0.4187256700013768, -0.024003661981870917], "3": [-9.732396642640678, 0.3706118633070311, 0.09363436131565775, 2.250677313305111, -0.08605043567488528, -0.015810698131927554, 0.6719612061547761, 0.5621775936332221, 0.2575132986584383, 0.009690831635580233, 0.5683937172268101, 0.03088486916727403], "4": [-13.457072048841429, 0.46879135220646484, 0.1729044959612496, 3.8372490313629544, -0.10086840175268565, -0.07230777242171875, 0.5679169746468254, 0.4522042349248795, 0.08941231485683279, -0.017969878668004344, 0.6736641188295304, 0.07376362227755362], "5": [-16.807284262206558, 0.5388877705916763, 0.2623316387250834, 5.4742344636976235, -0.10848154618937937, -0.13817217269683305, 0.48458801570727517, 0.2872160238696369, -0.006709766745867176, -0.05734850908462311, 0.6448749464478474, 0.14961415136328965], "6": [-19.703310282100414, 0.5964709947961327, 0.34268370231206025, 7.081577445457341, -0.11204239020224271, -0.20665765057035945, 0.41672352348779407, 0.09029372268129231, -0.03524242074804867, -0.09678976227615317, 0.6122479544140523, 0.21853762359436815], "7": [-22.52150034911521, 0.6519998632538697, 0.421402930616854, 8.431032507026632, -0.11608971417299711, -0.26305653657416117, 0.3540650013761913, -0.029775124420185994, -0.10945936130108294, -0.13829608814020808, 0.6313646077761231, 0.26347195088291514]}, "p90": {"1": {"free": 0.07893046696089916, "ice": 0.11743923359306752, "rmse_free": 0.0557079540212765, "rmse_ice": 0.07645625714641972}, "2": {"free": 0.14728074268099384, "ice": 0.22259403699333122, "rmse_free": 0.10756957324897364, "rmse_ice": 0.14185956979997838}, "3": {"free": 0.2219738971052213, "ice": 0.3013341708041353, "rmse_free": 0.14911056699684297, "rmse_ice": 0.19462154756748068}, "4": {"free": 0.2638905383268367, "ice": 0.36638001772426787, "rmse_free": 0.18159559698950523, "rmse_ice": 0.236535975856557}, "5": {"free": 0.3029467768857439, "ice": 0.4117229754255831, "rmse_free": 0.2068368213333743, "rmse_ice": 0.2683136246097991}, "6": {"free": 0.335653911883449, "ice": 0.4542172561874952, "rmse_free": 0.22616544154376425, "rmse_ice": 0.29057590620532875}, "7": {"free": 0.3631355123807876, "ice": 0.4747121130284025, "rmse_free": 0.24166080848705887, "rmse_ice": 0.3062418405563432}}}""")
# Modèle v2 (site web) : régression directe par horizon avec la rivière des Outaouais à Ottawa (Britannia, ECCC 02KF005)
# variables : PC, SA, glace, PC·glace, SA·glace, Frontenac(J), ΔPC, ΔSA, Q_Britannia/1000, ΔQ(1 j)/1000, ΔQ(2 j)/1000


def forecast_v2(J, fr_J, pc_J, pc_J1, sa_J, sa_J1, br_J, br_J1, br_J2):
    ice = is_ice(J)
    x = [pc_J, sa_J, ice, pc_J * ice, sa_J * ice, fr_J, pc_J - pc_J1, sa_J - sa_J1, br_J / 1000, (br_J - br_J1) / 1000, (br_J - br_J2) / 1000]
    out = []
    for k in range(1, 8):
        b = V2["coef"][str(k)]; d = J + dt.timedelta(days=k)
        lvl = b[0] + sum(bi * xi for bi, xi in zip(b[1:], x))
        p = V2["p90"][str(k)]; marge = p["ice"] if is_ice(d) else p["free"]
        out.append((d, lvl, marge))
    return out


# Modèle v3 : v2 + variables sélectionnées pas à pas (coefs_v3.json) : variation du niveau de l'Outaouais à Hull (02LA015),
# variation du débit sortant du lac Ontario (CMI), variation du niveau à Lanoraie (02OB011), débit du Richelieu (02OJ007),
# niveau Frontenac J-2, Pointe-Claire J-3, variation Varennes, et les heures 12-18 h du jour J (Frontenac, Pointe-Claire).
_V3_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "coefs_v3.json")
V3 = json.load(open(_V3_PATH)) if os.path.exists(_V3_PATH) else None


def v3_features(J, fr_J, pc_J, pc_J1, sa_J, sa_J1, br_J, br_J1, br_J2, extra):
    """Dictionnaire de variables pour v3. `extra` : dhull, dms_, dlan, fr_l2, fr_aft, fr_slope, pc_slope, dfr, ri_Q_k, pc_l3, dvar (celles disponibles)."""
    ice = is_ice(J)
    f = {"pc_L": pc_J, "sa_L": sa_J, "ice": ice, "pcice": pc_J * ice, "saice": sa_J * ice, "fr_iwls": fr_J, "dpc": pc_J - pc_J1, "dsa": sa_J - sa_J1,
         "br": br_J / 1000, "dbr": (br_J - br_J1) / 1000, "dbr2": (br_J - br_J2) / 1000, "s2": math.sin(4 * math.pi * J.timetuple().tm_yday / 365.25),
         "c2": math.cos(4 * math.pi * J.timetuple().tm_yday / 365.25), "s1": math.sin(2 * math.pi * J.timetuple().tm_yday / 365.25), "c1": math.cos(2 * math.pi * J.timetuple().tm_yday / 365.25)}
    f.update({k: v for k, v in extra.items() if v is not None})
    return f


def forecast_v3(J, feats, fallback):
    """Prévision v3 par horizon ; retombe sur `fallback` (liste v2) pour un horizon dont une variable manque. Renvoie (liste, horizons_v3)."""
    out, used = [], []
    for k in range(1, 8):
        h = V3["horizons"][str(k)]; d = J + dt.timedelta(days=k)
        if all(n in feats for n in h["features"]):
            lvl = h["coef"][0] + sum(b * feats[n] for b, n in zip(h["coef"][1:], h["features"]))
            marge = (h["p90_ice"] if (is_ice(d) and h["p90_ice"]) else h["p90_free"])
            out.append((d, lvl, marge)); used.append(k)
        else:
            out.append(fallback[k - 1])
    return out, used


# Modèle v4 : la prévision v3 du dernier jour complet (D−1) est recalée sur les dernières heures mesurées (coefs_v4.json).
# Un jeu de coefficients par nombre d'heures du jour D déjà mesurées (h = 1..24) et par jour visé (D, D+1, D+2, D+3).
# Variables : moyennes des 3 et 24 dernières heures et pente sur 6 h à Frontenac, Pointe-Claire, Sainte-Anne et Varennes,
# moyenne partielle du jour à Frontenac. Ajusté sur 2020-2026 (analyse/fit_v4.py), validé sur 2026 jamais vue.
_V4_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "coefs_v4.json")
V4 = json.load(open(_V4_PATH)) if os.path.exists(_V4_PATH) else None
V4_DATUM = {"fr": 0.0, "pc": DATUM["pc"], "sa": DATUM["sa"], "var": 0.0}


def despike(series, seuil=0.10, k=3):
    """Retire les pics de capteur d'une série horaire {datetime: niveau} : une heure qui s'écarte de plus de `seuil` m de la
    médiane des heures voisines (±k h, elle comprise, au moins 3 valeurs) est écartée. Même règle que analyse/donnees.nettoyer."""
    out = {}
    for t, v in series.items():
        w = sorted(series[t + dt.timedelta(hours=i)] for i in range(-k, k + 1) if (t + dt.timedelta(hours=i)) in series)
        if len(w) >= 3:
            med = w[len(w) // 2] if len(w) % 2 else (w[len(w) // 2 - 1] + w[len(w) // 2]) / 2
            if abs(v - med) > seuil: continue
        out[t] = v
    return out


def v4_features(hr, D, h, pbase, p_today):
    """Variables v4. hr = {"fr"|"pc"|"sa"|"var": {datetime locale (heure ronde): niveau au zéro des cartes}} ;
    D = jour (heure locale) de la dernière mesure, h = nombre d'heures de D mesurées (1..24) ;
    pbase = prévision v3 émise avec le jour D−1 pour le jour visé, p_today = celle pour le jour D. None si une variable manque."""
    t = dt.datetime.combine(D, dt.time()) + dt.timedelta(hours=h)      # première heure pas encore mesurée

    def win(c, a, b):
        v = [hr[c][t - dt.timedelta(hours=i)] for i in range(b + 1, a + 1) if (t - dt.timedelta(hours=i)) in hr[c]]
        return (sum(v) / len(v) + V4_DATUM[c]) if len(v) >= max(1, int(0.66 * (a - b))) else None

    f = {"pbase": pbase, "p_today": p_today, "ice": is_ice(D)}
    for c in ("fr", "pc", "sa", "var"):
        r3, r24, old = win(c, 3, 0), win(c, 24, 0), win(c, 9, 6)
        if r3 is None or r24 is None or old is None: return None
        f[c + "_r3"] = r3; f[c + "_r24"] = r24; f[c + "_sl6"] = r3 - old
    if h >= 2:
        v = [hr["fr"][dt.datetime.combine(D, dt.time()) + dt.timedelta(hours=i)] for i in range(h) if (dt.datetime.combine(D, dt.time()) + dt.timedelta(hours=i)) in hr["fr"]]
        if len(v) < h - 1: return None
        f["fr_part"] = sum(v) / len(v)
    else:
        f["fr_part"] = f["fr_r3"]
    return f


def forecast_v4(hr, D, h, base, frais=None):
    """base = niveaux v3 émis avec le jour D−1 pour D, D+1, ... (liste). frais = {décalage: niveau v3 émis avec le jour D lui-même}
    (le soir seulement) : quand il est fourni et que le jeu de coefficients « coef_frais » existe, il sert de variable de plus.
    Renvoie {décalage du jour visé: (niveau, marge p90)}."""
    out = {}
    if not V4 or str(h) not in V4["h"] or not base: return out
    for tg, c in V4["h"][str(h)].items():
        k = int(tg)
        if k >= len(base): continue
        f = v4_features(hr, D, h, base[k], base[0])
        if f is None: continue
        cf = c.get("coef_frais"); fk = (frais or {}).get(k)
        if cf and fk is not None:
            lvl = cf[0] + sum(b * f[n] for b, n in zip(cf[1:-1], V4["features"])) + cf[-1] * fk
            out[k] = (lvl, c["p90_ice_frais"] if is_ice(D + dt.timedelta(days=k)) else c["p90_free_frais"])
            continue
        if c.get("frais_seulement"): continue
        lvl = c["coef"][0] + sum(b * f[n] for b, n in zip(c["coef"][1:], V4["features"]))
        out[k] = (lvl, c["p90_ice"] if is_ice(D + dt.timedelta(days=k)) else c["p90_free"])
    return out


# Correction amont de v4 (coefs_amont.json, analyse/fit_amont.py) : variations horaires récentes de l'Outaouais à Hull et du
# Richelieu, que v4 ne voit qu'à travers le v3 de la veille.
_VA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "coefs_amont.json")
VA = json.load(open(_VA_PATH, encoding="utf-8")) if os.path.exists(_VA_PATH) else None


def correction_amont(up, D, h):
    """up = {"hull": {datetime locale (heure ronde): niveau m}, "ri": {...: débit m³/s}} ; D, h comme forecast_v4.
    Renvoie {décalage du jour visé: correction en m à ajouter}. Vide si une variable manque."""
    if not VA or str(h) not in VA["h"]: return {}
    x = amont_variables(up, D, h, VA["lag"])
    if x is None: return {}
    return {int(k): c["coef"][0] + sum(b * x[n] for b, n in zip(c["coef"][1:], VA["features"])) for k, c in VA["h"][str(h)].items()}


def amont_variables(up, D, h, lag=1):
    """Variables de la correction amont ({nom: valeur}) ou None si une fenêtre manque."""
    t = dt.datetime.combine(D, dt.time()) + dt.timedelta(hours=h); x = {}

    def win(s, a, b, sc):
        v = [s[t - dt.timedelta(hours=i)] for i in range(b + 1, a + 1) if (t - dt.timedelta(hours=i)) in s]
        return (sum(v) / len(v) / sc) if len(v) >= max(1, int(0.66 * (a - b))) else None
    for n, sc in (("hull", 1.0), ("ri", 1000.0)):
        s = up.get(n) or {}
        r3, p24, r24, p48 = win(s, lag + 3, lag, sc), win(s, lag + 27, lag + 3, sc), win(s, lag + 24, lag, sc), win(s, lag + 48, lag + 24, sc)
        if None in (r3, p24, r24, p48): return None
        x[n + "_3m24"] = r3 - p24; x[n + "_24m48"] = r24 - p48
    return x


# Correction pluie de v4 (coefs_pluie.json, analyse/fit_pluie.py) : pluie prévue à Montréal pour le jour D et les suivants.
_VP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "coefs_pluie.json")
VP = json.load(open(_VP_PATH, encoding="utf-8")) if os.path.exists(_VP_PATH) else None


def correction_pluie(mm, D, h):
    """mm = {date: [pluie prévue (mm, liquide), neige prévue (mm d'équivalent en eau)]} ; D, h comme forecast_v4. Renvoie {décalage du jour visé: correction en m}.
    Une échéance est omise si la pluie d'un des jours D..D+k manque."""
    out = {}
    if not VP or str(h) not in VP["h"]: return out
    for k, c in VP["h"][str(h)].items():
        x = [mm.get(D + dt.timedelta(days=i)) for i in range(min(int(k), 3) + 1)]
        if any(v is None for v in x): continue
        out[int(k)] = c["coef"][0] + sum(b * min(v[0], VP.get("plafond", 40.0)) for b, v in zip(c["coef"][1:], x))
    return out


def fetch_pluie_prevue():
    """Pluie et neige journalières prévues ({date: [pluie mm, neige en mm d'eau]}, jours civils UTC−5, aujourd'hui et 3 jours) par Open-Meteo au point de coefs_pluie.json. {} si indisponible."""
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=30, params={"latitude": VP["lat"], "longitude": VP["lon"], "daily": "precipitation_sum,snowfall_sum", "forecast_days": 4, "timezone": "Etc/GMT+5"})
        j = r.json()
        if "daily" not in j: raise RuntimeError(f"HTTP {r.status_code} : {str(j.get('reason', j))[:160]}")
        out = {}
        for t, p, sn in zip(j["daily"]["time"], j["daily"]["precipitation_sum"], j["daily"]["snowfall_sum"]):
            if p is None or sn is None: continue
            neige = float(sn) * 10 / 7; out[dt.date.fromisoformat(t)] = [round(max(float(p) - neige, 0.0), 2), round(neige, 2)]      # [pluie, neige en mm d'eau]
        return out
    except Exception as e:
        print("pluie prévue indisponible :", e)
        return {}


def fetch_eccc_hourly(station, prop="LEVEL", hours=80):
    """Moyennes horaires (heure locale, au moins 6 lectures sur 12) des dernières `hours` heures d'une station ECCC temps réel. {} si indisponible."""
    acc = defaultdict(list)
    try:
        r = _eccc_get(15, {"STATION_NUMBER": station, "f": "json", "limit": hours * 12, "sortby": "-DATETIME", "properties": "DATETIME," + prop})
        r.raise_for_status()
        for f in r.json()["features"]:
            p = f["properties"]
            if p.get(prop) is None: continue
            acc[(dt.datetime.fromisoformat(p["DATETIME"].replace("Z", "+00:00")).replace(tzinfo=None) + TZ).replace(minute=0, second=0, microsecond=0)].append(p[prop])
    except Exception as e:
        print(f"ECCC horaire {station} {prop} indisponible :", e)
    return {t: sum(v) / len(v) for t, v in acc.items() if len(v) >= 6}


# Prévision horaire (48 h) : une régression par échéance L = heures après la dernière mesure (coefs_horaire.json,
# analyse/fit_horaire.py). Mêmes variables que v4, plus la dernière heure mesurée, le niveau 24 h avant l'heure visée
# et l'heure de la journée. Chaque échéance porte les quantiles de ses erreurs passées (hors échantillon) : le site
# en tire le pourcentage de chances que le niveau soit dans une plage donnée.
_VH_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "coefs_horaire.json")
VH = json.load(open(_VH_PATH, encoding="utf-8")) if os.path.exists(_VH_PATH) else None


def forecast_hourly(hr, D, h, base, frais=None, mm=None, up=None):
    """hr, D, h, base, frais : comme forecast_v4. Renvoie [(heure locale visée, niveau, quantiles de l'erreur mesuré − prévu)] pour L = 1..48
    (liste tronquée à la première échéance incalculable ; vide si une variable de départ manque)."""
    out = []
    if not VH or not base or len(base) < 3: return out
    f0 = v4_features(hr, D, h, base[0], base[0])
    t0 = dt.datetime.combine(D, dt.time()) + dt.timedelta(hours=h)
    g = lambda i: hr["fr"].get(t0 - dt.timedelta(hours=i))
    if f0 is None or g(1) is None or g(3) is None: return out
    f0["fr_r1"] = g(1); f0["fr_sl2"] = g(1) - g(3)
    xa = amont_variables(up, D, h, VH.get("amont_lag", 1)) if (up and "amont_features" in VH) else None
    for L in range(1, 49):
        c = VH["leads"].get(str(L)); tt = t0 + dt.timedelta(hours=L - 1); k = (tt.date() - D).days
        lag = hr["fr"].get(tt - dt.timedelta(hours=24 if L <= 24 else 48))
        if c is None or k >= len(base) or lag is None: break
        a = tt.hour * 2 * math.pi / 24
        fk = (frais or {}).get(k) if (h >= 19 and k in (1, 2)) else None
        f = dict(f0, dfrais=(fk - base[k]) if fk is not None else 0.0, pday=base[k], p_today=base[0], lag24=lag, c24=math.cos(a), s24=math.sin(a), c12=math.cos(2 * a), s12=math.sin(2 * a))
        lvl = c["coef"][0] + sum(b * f[n] for b, n in zip(c["coef"][1:], VH["features"]))
        # corrections par échéance (robot seulement) : pluie prévue des jours D, D+1, D+2 (jusqu'au jour visé), puis amont
        if mm and "pluie" in c:
            x = [mm.get(D + dt.timedelta(days=i)) for i in range(3)]
            if all(v is not None for v in x):
                x = [min(v, 40.0) for v in x]      # pluie du jour D à venir, déjà tombée (au prorata des heures), puis D+1 et D+2 jusqu'au jour visé
                cp = c["pluie"]; lvl += cp[0] + cp[1] * x[0] * (24 - h) / 24 + cp[2] * x[0] * h / 24 + (cp[3] * x[1] if k >= 1 else 0.0) + (cp[4] * x[2] if k >= 2 else 0.0)
        if xa is not None and "amont" in c: lvl += c["amont"][0] + sum(b * xa[n] for b, n in zip(c["amont"][1:], VH["amont_features"]))
        out.append((tt, lvl, c["q_ice"] if is_ice(tt.date()) else c["q_free"]))
    return out


def fetch_eccc_daily(station, prop="LEVEL"):
    """Moyennes journalières (heure de l'Est) d'une variable ECCC temps réel (~30 jours). {} si indisponible."""
    acc = defaultdict(list)
    try:
        offset = 0
        while True:
            r = _eccc_get(20, {"STATION_NUMBER": station, "f": "json", "limit": 10000, "offset": offset, "properties": "DATETIME," + prop})
            r.raise_for_status(); j = r.json()
            for f in j["features"]:
                p = f["properties"]
                if p.get(prop) is None: continue
                d = (dt.datetime.fromisoformat(p["DATETIME"].replace("Z", "+00:00")).replace(tzinfo=None) + TZ).date()
                acc[d].append(p[prop])
            if len(j["features"]) < 10000: break
            offset += 10000
    except Exception as e:
        print(f"ECCC {station} {prop} indisponible :", e)
    return {d: sum(v) / len(v) for d, v in acc.items() if len(v) >= 24}


def fetch_eccc_discharge_daily_station(station):
    """Débit journalier moyen (m³/s) des ~30 derniers jours pour une station ECCC temps réel."""
    return fetch_eccc_discharge_daily(station)


# --------------------------------------------------------------------------- téléchargements
def fetch_iwls_daily(code, d0, d1, series="wlo"):
    """Moyennes journalières (jours civils heure de l'Est) entre les dates d0 et d1 incluses."""
    acc = defaultdict(list); raw = {}
    t = dt.datetime.combine(d0, dt.time()) - TZ
    end = dt.datetime.combine(d1 + dt.timedelta(days=1), dt.time()) - TZ
    while t < end:
        t2 = min(t + dt.timedelta(days=7), end)
        r = requests.get(f"{API}/{ST[code]}/data", timeout=40, params={
            "time-series-code": series, "from": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": t2.strftime("%Y-%m-%dT%H:%M:%SZ"), "resolution": "SIXTY_MINUTES"})
        r.raise_for_status()
        for p in r.json():
            raw[(dt.datetime.fromisoformat(p["eventDate"].replace("Z", "+00:00")).replace(tzinfo=None) + TZ).replace(minute=0, second=0, microsecond=0)] = p["value"]
        t = t2
    if series == "wlo": raw = despike(raw)      # pics de capteur écartés avant de faire la moyenne (comme dans l'analyse)
    for tl, v in raw.items(): acc[tl.date()].append(v)
    return {d: sum(v) / len(v) for d, v in acc.items() if len(v) >= 12}


def fetch_eccc_discharge_daily(station="02OA016"):
    """Débit journalier moyen (m³/s) des ~30 derniers jours, ECCC temps réel. {} si indisponible."""
    acc = defaultdict(list)
    try:
        offset = 0
        while True:
            r = _eccc_get(20, {"STATION_NUMBER": station, "f": "json", "limit": 10000,
                                                         "offset": offset, "properties": "DATETIME,DISCHARGE"})
            r.raise_for_status(); j = r.json()
            for f in j["features"]:
                p = f["properties"]
                if p.get("DISCHARGE") is None: continue
                d = (dt.datetime.fromisoformat(p["DATETIME"].replace("Z", "+00:00")).replace(tzinfo=None) + TZ).date()
                acc[d].append(p["DISCHARGE"])
            if len(j["features"]) < 10000: break
            offset += 10000
    except Exception as e:
        print("  (débit LaSalle ECCC indisponible :", e, ")")
    return {d: sum(v) / len(v) for d, v in acc.items() if len(v) >= 12}


# --------------------------------------------------------------------------- prévision
def forecast(J, fr_J, pc_J, pc_J1, sa_J, sa_J1, ms=None, carillon=None):
    ice = is_ice(J)
    res = fr_J - model_amont(pc_J, sa_J, ice)
    pc_k = pc_J + ALPHA * (pc_J - pc_J1); sa_k = sa_J + ALPHA * (sa_J - sa_J1)
    known = ms is not None and carillon is not None
    if known:
        q_las = (C_LAS[0] + C_LAS[1] * ms + C_LAS[2] * carillon) / 1000
        q_pr = (C_PR[0] + C_PR[1] * carillon) / 1000
    out = []
    for k in range(1, 8):
        d = J + dt.timedelta(days=k); ice_k = is_ice(d)
        if known:
            pc_use = PC_Q[0] + PC_Q[1] * q_las + ice_k * (PC_Q[2] + PC_Q[3] * q_las)
            sa_use = SA_P[0] + SA_P[1] * q_pr + ice_k * (SA_P[2] + SA_P[3] * q_pr)
        else:
            pc_use, sa_use = pc_k, sa_k
        lvl = model_amont(pc_use, sa_use, ice_k) + PHI ** k * res
        h = P90[str(k)]
        marge = (h[3] if ice_k else h[1]) if known else (h[7] if ice_k else h[5])
        out.append((d, lvl, marge))
    return res, out


# --------------------------------------------------------------------------- Excel
def _charts(wb):
    """Recrée les 4 graphiques (openpyxl ne conserve pas les graphiques existants)."""
    from openpyxl.chart import LineChart, ScatterChart, Reference, Series
    from openpyxl.chart.series import SeriesLabel
    from openpyxl.chart.marker import Marker

    def style_line(ch, cols, dash_from=None, marker_idx=None):
        for i, (s, col) in enumerate(zip(ch.series, cols)):
            s.graphicalProperties.line.solidFill = col; s.graphicalProperties.line.width = 20000; s.smooth = False
            if dash_from is not None and i >= dash_from:
                s.graphicalProperties.line.dashStyle = "dash"; s.graphicalProperties.line.width = 12000
            if marker_idx is not None and i == marker_idx:
                s.marker = Marker(symbol="circle", size=6); s.marker.graphicalProperties.solidFill = col
        ch.display_blanks = "gap"; ch.legend.position = "b"; ch.x_axis.delete = False; ch.y_axis.delete = False
        ch.x_axis.number_format = "d mmm"; ch.x_axis.tickLblPos = "low"; ch.y_axis.title = "m (zéro des cartes)"

    # Prévision précise : lignes 41 (en-tête) .. 78
    ws = wb["Prévision précise"]; ws._charts = []
    ch = LineChart(); ch.title = "Frontenac : 30 jours observés et prévision précise à 7 jours (m, zéro des cartes)"
    ch.height = 10; ch.width = 30
    ch.add_data(Reference(ws, min_col=3, max_col=6, min_row=41, max_row=78), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=2, min_row=42, max_row=78))
    style_line(ch, ["1F3864", "C00000", "A6A6A6", "A6A6A6"], dash_from=2, marker_idx=1)
    ch.x_axis.title = "Date (jour et mois) — à gauche : observations ; points rouges : prévision"
    ch.x_axis.tickLblSkip = 4; ch.x_axis.tickMarkSkip = 4
    ws.add_chart(ch, "P4")

    # Prévision : lignes 45 (en-tête) .. 112
    ws = wb["Prévision"]; ws._charts = []
    ch = LineChart(); ch.title = "Niveau à Frontenac (m, zéro des cartes) : observé, modèle A et prévision 7 jours"
    ch.height = 11; ch.width = 30
    ch.add_data(Reference(ws, min_col=3, max_col=7, min_row=45, max_row=112), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=2, min_row=46, max_row=112))
    style_line(ch, ["1F3864", "2E75B6", "C00000", "A6A6A6", "A6A6A6"], dash_from=3, marker_idx=2)
    ch.series[1].graphicalProperties.line.dashStyle = "sysDash"
    ch.x_axis.title = "Date (jour mois)"; ch.x_axis.tickLblSkip = 7; ch.x_axis.tickMarkSkip = 7
    ws.add_chart(ch, "K4")

    # Validation
    wv = wb["Validation"]; wv._charts = []
    start, last = 9, wv.max_row
    sub0 = next((r for r in range(start + 1, last + 1) if isinstance(wv.cell(r, 1).value, dt.datetime) and wv.cell(r, 1).value.year >= 2024), start + 1)
    ch2 = LineChart(); ch2.title = "Frontenac 2024–2025 : observé vs Modèle A (m, zéro des cartes)"; ch2.height = 9; ch2.width = 28
    ch2.add_data(Reference(wv, min_col=7, max_col=8, min_row=sub0, max_row=last), titles_from_data=False)
    ch2.series[0].tx = SeriesLabel(v="Observé"); ch2.series[1].tx = SeriesLabel(v="Modèle A")
    ch2.set_categories(Reference(wv, min_col=1, min_row=sub0, max_row=last))
    ch2.x_axis.number_format = "yyyy-mm"; ch2.x_axis.tickLblSkip = 60; ch2.x_axis.tickMarkSkip = 60
    for s in ch2.series: s.smooth = False; s.graphicalProperties.line.width = 12000
    ch2.series[1].graphicalProperties.line.dashStyle = "dash"; ch2.y_axis.title = "m"; ch2.legend.position = "b"
    ch2.x_axis.delete = False; ch2.y_axis.delete = False
    wv.add_chart(ch2, "O3")
    sc = ScatterChart(); sc.title = "Validation 2019–2025 : niveau observé vs modèle A (m, zéro des cartes)"
    sc.style = 13; sc.height = 12; sc.width = 14; sc.x_axis.title = "Observé (m)"; sc.y_axis.title = "Modèle A (m)"
    s = Series(Reference(wv, min_col=8, min_row=start + 1, max_row=last), Reference(wv, min_col=7, min_row=start + 1, max_row=last), title="Jours 2019–2025")
    s.marker = Marker(symbol="circle", size=3); s.marker.graphicalProperties.solidFill = "2E75B6"; s.marker.graphicalProperties.line.noFill = True
    s.graphicalProperties.line.noFill = True; sc.series.append(s)
    s2 = Series(Reference(wv, min_col=14, min_row=41, max_row=42), Reference(wv, min_col=13, min_row=41, max_row=42), title="Parfait (1:1)")
    s2.marker = Marker(symbol="none"); s2.graphicalProperties.line.solidFill = "C00000"; s2.graphicalProperties.line.width = 15000; sc.series.append(s2)
    for ax in (sc.x_axis, sc.y_axis): ax.scaling.min = -1; ax.scaling.max = 3.5; ax.delete = False
    sc.legend.position = "b"; wv.add_chart(sc, "O24")


def update_workbook(path, J, series, q_las, spine, ms=None, carillon=None):
    from openpyxl import load_workbook
    wb = load_workbook(path)
    f_in = None
    # ---- Données : ajouter les jours manquants
    wd = wb["Données"]
    existing = {}
    for r in range(3, wd.max_row + 1):
        v = wd.cell(r, 1).value
        if isinstance(v, dt.datetime): existing[v.date()] = r
    last_row = max(existing.values()) if existing else 2
    days = sorted(set(series["fr"]) | set(series["pc"]) | set(series["sa"]))
    added = 0
    for d in days:
        if d > J: continue
        r = existing.get(d)
        if r is None:
            last_row += 1; r = last_row; added += 1
            wd.cell(r, 1, dt.datetime.combine(d, dt.time())).number_format = "yyyy-mm-dd"
        for col, key in ((2, "fr"), (3, "pc"), (4, "sa")):
            if d in series[key] and wd.cell(r, col).value is None:
                wd.cell(r, col, round(series[key][d] + DATUM[key], 3)).number_format = "0.000"
        if d in q_las and wd.cell(r, 5).value is None:
            wd.cell(r, 5, round(q_las[d], 1)).number_format = "#,##0"
    # séries complètes (classeur + nouvelles) pour les graphiques
    hist = {}
    for r in range(3, wd.max_row + 1):
        v = wd.cell(r, 1).value
        if isinstance(v, dt.datetime) and wd.cell(r, 2).value is not None:
            hist[v.date()] = (wd.cell(r, 2).value, wd.cell(r, 3).value, wd.cell(r, 4).value)
    obs_days = sorted(d for d in hist if d <= J)

    # ---- Prévision précise : entrées + SPINE + historique 30 jours
    ws = wb["Prévision précise"]
    J1 = J - dt.timedelta(days=1)
    ws["C6"] = dt.datetime.combine(J, dt.time())
    ws["C7"] = round(hist[J][0], 3)
    ws["C8"] = round(hist[J][1], 3); ws["D8"] = round(hist[J1][1], 3)
    ws["C9"] = round(hist[J][2], 3); ws["D9"] = round(hist[J1][2], 3)
    for k in range(1, 8):
        rr = 31 + k
        for cc in (5, 6): ws.cell(18 + k, cc).value = None
        if ms is not None and carillon is not None:
            ws.cell(18 + k, 5, ms); ws.cell(18 + k, 6, carillon)
        d = J + dt.timedelta(days=k)
        ws.cell(rr, 3).value = round(spine[d], 3) if d in spine else None
    ws["F31"] = f"Prévision SPINE du SHC téléchargée le {dt.date.today().isoformat()} (moyennes journalières)."
    last30 = obs_days[-30:]
    for i in range(30):
        rr = 42 + i
        if i < len(last30):
            d = last30[i]; ws.cell(rr, 2, dt.datetime.combine(d, dt.time())).number_format = "yyyy-mm-dd"; ws.cell(rr, 3, round(hist[d][0], 3)).number_format = "0.00"
        else:
            ws.cell(rr, 2).value = None; ws.cell(rr, 3).value = None
    ws["D71"] = "=C71"

    # ---- Prévision : entrées + historique 60 jours (colonnes B,C et H,I)
    wp = wb["Prévision"]
    wp["C5"] = dt.datetime.combine(J, dt.time()); wp["C9"] = round(hist[J][1], 3); wp["C10"] = round(hist[J][2], 3)
    if J in q_las: wp["C19"] = round(q_las[J])
    last60 = [d for d in obs_days if hist[d][1] is not None and hist[d][2] is not None][-60:]
    for i in range(60):
        rr = 46 + i
        if i < len(last60):
            d = last60[i]
            wp.cell(rr, 2, dt.datetime.combine(d, dt.time())).number_format = "yyyy-mm-dd"
            wp.cell(rr, 3, round(hist[d][0], 3)).number_format = "0.00"
            wp.cell(rr, 8, round(hist[d][1], 3)).number_format = "0.000"; wp.cell(rr, 9, round(hist[d][2], 3)).number_format = "0.000"
        else:
            for cc in (2, 3, 8, 9): wp.cell(rr, cc).value = None

    _charts(wb)
    wb.calculation.fullCalcOnLoad = True
    wb.save(path)
    return added


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Mise à jour du classeur de prévision Frontenac")
    ap.add_argument("--jour", help="jour J (AAAA-MM-JJ) ; défaut : hier")
    ap.add_argument("--ms", type=float, help="débit Moses-Saunders annoncé (m³/s)")
    ap.add_argument("--carillon", type=float, help="débit Carillon annoncé (m³/s)")
    ap.add_argument("--excel", default=None, help="chemin du classeur (défaut : même dossier que le script)")
    ap.add_argument("--sans-excel", action="store_true", help="ne pas modifier le classeur")
    args = ap.parse_args()

    J = dt.date.fromisoformat(args.jour) if args.jour else ((dt.datetime.utcnow() + TZ).date() - dt.timedelta(days=1))
    path = args.excel or os.path.join(os.path.dirname(os.path.abspath(__file__)), XLSX_DEFAULT)

    # période à télécharger : depuis la dernière date du classeur (ou 70 jours)
    d0 = J - dt.timedelta(days=70)
    if not args.sans_excel and os.path.exists(path):
        from openpyxl import load_workbook
        wd = load_workbook(path, read_only=True)["Données"]
        dates = [r[0] for r in wd.iter_rows(min_row=3, max_col=1, values_only=True) if isinstance(r[0], dt.datetime)]
        if dates: d0 = max(d0, max(dates).date() - dt.timedelta(days=2))
    print(f"Téléchargement des observations du {d0} au {J} ...")
    series = {k: fetch_iwls_daily(k, d0, J) for k in ST}
    q_las = fetch_eccc_discharge_daily()
    spine = {}
    try:
        spine = fetch_iwls_daily("fr", J + dt.timedelta(days=1), J + dt.timedelta(days=7), series="wlf-spine")
    except Exception as e:
        print("  (prévision SPINE indisponible :", e, ")")

    J1 = J - dt.timedelta(days=1)
    try:
        fr_J = series["fr"][J]
        pc_J, pc_J1 = series["pc"][J] + DATUM["pc"], series["pc"][J1] + DATUM["pc"]
        sa_J, sa_J1 = series["sa"][J] + DATUM["sa"], series["sa"][J1] + DATUM["sa"]
    except KeyError as e:
        sys.exit(f"Observations incomplètes pour {e} (journée pas encore terminée ?). Réessayez plus tard ou utilisez --jour.")

    res, fc = forecast(J, fr_J, pc_J, pc_J1, sa_J, sa_J1, args.ms, args.carillon)
    print(f"\nJour J = {J} : Frontenac {fr_J:+.3f} m ZC | Pointe-Claire {pc_J:.3f} | Sainte-Anne {sa_J:.3f} m IGLD85 | résidu aval {res:+.3f} m"
          + ("  ⚠ inhabituel" if abs(res) > 0.4 else ""))
    print(f"\n{'Jour':<12}{'Prévu (ZC)':>12}{'± 90 %':>9}{'IGLD85':>9}{'SPINE SHC':>11}")
    for d, lvl, marge in fc:
        sp = spine.get(d)
        print(f"{d.isoformat():<12}{lvl:>+12.2f}{marge:>9.2f}{lvl + IGLD_FR:>9.2f}{(f'{sp:+.2f}' if sp is not None else '-'):>11}")

    if not args.sans_excel:
        if not os.path.exists(path):
            sys.exit(f"\nClasseur introuvable : {path}")
        n = update_workbook(path, J, series, q_las, spine, args.ms, args.carillon)
        print(f"\nClasseur mis à jour : {path}  ({n} jour(s) ajouté(s) à la feuille Données). Ouvrez-le dans Excel : les formules se recalculent automatiquement.")


if __name__ == "__main__":
    main()
